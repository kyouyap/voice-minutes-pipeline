from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import sqlite3
import stat
import tempfile
import time
import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


class Retryable(Exception):
    def __init__(self, code: str, delay: float = 0):
        super().__init__(code)
        self.code, self.delay = code, delay


class Uncertain(Retryable):
    """A remote write may have committed. Only reconciliation is safe."""


class Permanent(Retryable):
    pass


@dataclass
class Config:
    inbox: Path
    data: Path
    logs: Path
    settle_seconds: float = 30
    poll_seconds: float = 15
    cloud_enabled: bool = False
    data_source_id: str = ""
    database_id: str = ""
    minutes_bin: str = "minutes"
    codex_bin: str = "codex"
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    codex_model: str = "gpt-6.1-sol"
    max_attempts: int = 12
    resource_guard_enabled: bool = True
    resource_start_free_percent: float = 20.0
    resource_running_free_percent: float = 15.0
    resource_check_seconds: float = 5.0
    input_mode: str = "marker"
    jpr_since: str = ""
    memory_enabled: bool = False
    memory_collect_enabled: bool = False
    memory_poll_seconds: float = 300
    memory_parent_page_id: str = "5b9ab2f4-281a-4cc7-a25a-29b20994fa7b"
    minutes_bridge_bin: str = ""
    minutes_diarization_model: str = "community-1"
    memory_voice_policy_path: str = ""

    @classmethod
    def load(cls, path: Path):
        d = tomllib.loads(path.read_text())
        p, q, n = d["paths"], d.get("processing", {}), d.get("notion", {})
        memory = d.get("memory", {})
        return cls(
            **{k: Path(p[k]).expanduser().resolve() for k in ["inbox", "data", "logs"]},
            **q,
            cloud_enabled=d.get("privacy", {}).get("cloud_enabled", False),
            data_source_id=n.get("data_source_id", ""),
            database_id=n.get("database_id", ""),
            memory_enabled=memory.get("enabled", False),
            memory_collect_enabled=memory.get("collect_enabled", False),
            memory_poll_seconds=memory.get("poll_seconds", 300),
            memory_parent_page_id=memory.get(
                "parent_page_id", "5b9ab2f4-281a-4cc7-a25a-29b20994fa7b"
            ),
            minutes_bridge_bin=memory.get("bridge_bin", ""),
            minutes_diarization_model=memory.get("diarization_model", "community-1"),
            memory_voice_policy_path=memory.get("voice_policy_path", ""),
        )


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".partial-")
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(value, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_marker(path):
    marker = path.with_suffix(path.suffix + ".ready.json")
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 8192:
        raise ValueError("missing_or_invalid_marker")
    meta = json.loads(marker.read_text())
    if not isinstance(meta, dict):
        raise ValueError("marker_must_be_object")
    expected, captured = meta.get("sha256"), meta.get("recorded_at")
    if not isinstance(expected, str) or not isinstance(captured, str):
        raise ValueError("invalid_marker_fields")
    expected = expected.lower().strip()
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise ValueError("invalid_hash")
    date = datetime.fromisoformat(captured.replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise ValueError("timezone_required")
    return expected, date


class State:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        PRAGMA busy_timeout=5000;
        CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY, audio TEXT NOT NULL, recorded_at TEXT NOT NULL,
          visibility TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'queued',
          attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0,
          error_code TEXT, notion_id TEXT, notion_url TEXT,
          blocked INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS sources (
          path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, changed REAL, hash TEXT
        );
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS private_intents (id TEXT PRIMARY KEY);
        """)
        from .memory_store import migrate

        migrate(self.db)
        os.chmod(path, 0o600)

    def rows(self):
        return [
            dict(r)
            for r in self.db.execute("SELECT * FROM jobs ORDER BY recorded_at,id")
        ]

    def update(self, job_id, **values):
        allowed = {
            "stage",
            "attempts",
            "next_attempt",
            "error_code",
            "notion_id",
            "notion_url",
            "blocked",
            "visibility",
            "updated_at",
        }
        if not set(values) <= allowed:
            raise ValueError("invalid_state_field")
        values["updated_at"] = time.time()
        with self.db:
            self.db.execute(
                "UPDATE jobs SET " + ",".join(k + "=?" for k in values) + " WHERE id=?",
                [*values.values(), job_id],
            )

    def close(self):
        self.db.close()


class Pipeline:
    def __init__(self, cfg: Config, asr, llm, notion, *, memory=None):
        self.cfg, self.asr, self.llm, self.notion = cfg, asr, llm, notion
        for name in ["audio", "transcripts", "summaries"]:
            (cfg.data / name).mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state = State(cfg.data / "state.sqlite3")
        self.memory = memory
        if memory is None:
            from .memory_store import MemoryStore

            store = MemoryStore(self.state.db, scope="normal")
            if (
                cfg.memory_enabled
                or cfg.memory_collect_enabled
                or store.mapping("bootstrap", "pending")
            ):
                from .memory_worker import MemoryWorker
                from .minutes_bridge import MinutesBridge
                from .notion_memory import NotionMemory

                self.memory = MemoryWorker(
                    cfg,
                    self.state,
                    MinutesBridge(cfg),
                    llm,
                    NotionMemory(notion, store),
                )

    def refresh_private_intents(self):
        private_hashes = set()
        private_folder = self.cfg.inbox / "local-only"
        if private_folder.is_dir() and not private_folder.is_symlink():
            for marker in private_folder.glob("*.ready.json"):
                # iCloud may deliver the marker before its audio. Its presence
                # alone is sufficient to prohibit egress for the named hash.
                path = marker.with_name(marker.name.removesuffix(".ready.json"))
                try:
                    private_hashes.add(read_marker(path)[0])
                except (OSError, ValueError):
                    pass
        # A private completion marker expresses intent even while its audio is
        # settling. Never publish a normal copy of that hash in the meantime.
        with self.state.db:
            for job_id in private_hashes:
                self.state.db.execute(
                    "INSERT OR IGNORE INTO private_intents VALUES(?)", (job_id,)
                )
            private_hashes = {
                r[0] for r in self.state.db.execute("SELECT id FROM private_intents")
            }
            for job_id in private_hashes:
                self.state.db.execute(
                    "UPDATE jobs SET visibility='local' WHERE id=? AND stage NOT IN ('done','publishing')",
                    (job_id,),
                )
        return private_hashes

    def private(self, job_id):
        self.refresh_private_intents()
        return (
            self.state.db.execute(
                "SELECT visibility FROM jobs WHERE id=?", (job_id,)
            ).fetchone()[0]
            == "local"
        )

    def scan(self, now=None):
        now = time.time() if now is None else now
        if self.cfg.input_mode == "jpr":
            from .jpr import recording_date, recordings

            since = datetime.fromisoformat(self.cfg.jpr_since)
            if since.tzinfo is None:
                raise ValueError("jpr_timezone_required")
            for path in recordings(self.cfg.inbox):
                try:
                    if recording_date(path) >= since:
                        self._admit(path, False, now, set())
                except (OSError, ValueError, Retryable) as e:
                    logging.warning(
                        "jpr_pending type=%s errno=%s",
                        type(e).__name__,
                        getattr(e, "errno", None),
                    )
            return
        if self.cfg.input_mode != "marker":
            raise ValueError("unknown_input_mode")
        private_hashes = self.refresh_private_intents()
        # Private first, including when identical bytes arrive in both folders.
        for folder, private in [
            (self.cfg.inbox / "local-only", True),
            (self.cfg.inbox, False),
        ]:
            if not folder.is_dir() or folder.is_symlink():
                continue
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() not in {
                    ".wav",
                    ".m4a",
                    ".mp3",
                    ".ogg",
                    ".webm",
                    ".flac",
                    ".mp4",
                }:
                    continue
                try:
                    self._admit(path, private, now, private_hashes)
                except (OSError, ValueError, json.JSONDecodeError) as e:
                    # Keep rescanning; never log filenames, marker contents, or exceptions.
                    logging.warning(
                        "ingest_pending type=%s errno=%s",
                        type(e).__name__,
                        getattr(e, "errno", None),
                    )

    def _admit(self, path: Path, private: bool, now, private_hashes):
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size == 0:
            return
        previous = self.state.db.execute(
            "SELECT * FROM sources WHERE path=?", (str(path),)
        ).fetchone()
        signature = (st.st_size, st.st_mtime_ns)
        if self.cfg.input_mode == "jpr" and previous and previous["hash"]:
            return  # Metadata edits of an admitted recording are not new meetings.
        if previous and (previous["size"], previous["mtime"]) == signature:
            if previous["hash"]:
                return
            settle = (
                max(60, self.cfg.settle_seconds)
                if self.cfg.input_mode == "jpr"
                else self.cfg.settle_seconds
            )
            if now - previous["changed"] < settle:
                return
        else:
            with self.state.db:
                self.state.db.execute(
                    "INSERT OR REPLACE INTO sources VALUES (?,?,?,?,NULL)",
                    (str(path), *signature, now),
                )
            return
        if self.cfg.input_mode == "jpr":
            from .jpr import recording_date

            expected, date = None, recording_date(path)
        else:
            expected, date = read_marker(path)
        private = private or expected in private_hashes
        # Snapshot and hash the exact local bytes, never pass a mutable cloud file to ASR.
        fd, tmp = tempfile.mkstemp(dir=self.cfg.data / "audio", prefix=".partial-")
        try:
            digest = hashlib.sha256()
            with (
                os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as src,
                os.fdopen(fd, "wb") as dst,
            ):
                while block := src.read(1024 * 1024):
                    digest.update(block)
                    dst.write(block)
                dst.flush()
                os.fsync(dst.fileno())
            job_id = digest.hexdigest()
            if expected is not None and job_id != expected:
                return
            if self.cfg.input_mode == "jpr":
                from .jpr import validate_container
                from .integrations import LocalASR

                validate_container(Path(tmp))
                LocalASR(self.cfg).probe(Path(tmp))
            after = path.lstat()
            if (after.st_size, after.st_mtime_ns) != signature:
                return
            dest = self.cfg.data / "audio" / (job_id + path.suffix.lower())
            existing = self.state.db.execute(
                "SELECT * FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            if existing is None:
                os.replace(tmp, dest)
                with self.state.db:
                    self.state.db.execute(
                        "INSERT OR IGNORE INTO jobs(id,audio,recorded_at,visibility) VALUES(?,?,?,?)",
                        (
                            job_id,
                            dest.name,
                            date.isoformat(),
                            "local" if private else "normal",
                        ),
                    )
            elif private and existing["stage"] not in {"done", "publishing"}:
                self.state.update(job_id, visibility="local")
            with self.state.db:
                self.state.db.execute(
                    "UPDATE sources SET hash=? WHERE path=?", (job_id, str(path))
                )
            logging.info("ingested id=%s", job_id[:12])
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def tick(self, now=None):
        from .integrations import validate_summary

        if self.memory:
            at = time.time() if now is None else now
            if not self.memory._poll_thread:
                self.memory.poll_feedback(at)
            self.memory.run_one_outbox(at)
            self.memory.run_one_revision(at)
            self.memory.run_one_seed(at)

        now = time.time() if now is None else now
        cooldown = self.state.db.execute(
            "SELECT value FROM meta WHERE key='notion_cooldown'"
        ).fetchone()
        for row in self.state.rows():
            if (
                row["stage"] in {"done", "local_done"}
                or row["blocked"]
                or row["next_attempt"] > now
            ):
                continue
            job_id, stage = row["id"], row["stage"]
            transcript = self.cfg.data / "transcripts" / (job_id + ".json")
            summary = self.cfg.data / "summaries" / (job_id + ".json")
            try:
                if stage == "queued":
                    if not transcript.exists():
                        audio = Path(row["audio"])
                        if not audio.is_absolute():
                            audio = self.cfg.data / "audio" / audio
                        atomic_json(transcript, self.asr(audio))
                    self.state.update(
                        job_id, stage="transcribed", attempts=0, error_code=None
                    )
                    stage = "transcribed"
                if self.private(job_id):
                    self.state.update(job_id, stage="local_done", error_code=None)
                    continue
                if not self.cfg.cloud_enabled:
                    continue
                if stage == "transcribed":
                    if not summary.exists():
                        text = json.loads(transcript.read_text())
                        if self.memory and (
                            self.cfg.memory_enabled or self.cfg.memory_collect_enabled
                        ):
                            enrichment = self.memory.after_asr(row, text)
                            result = self.memory.build_record(row, text, enrichment)
                        else:
                            result = self.llm(text)
                        validate_summary(result)
                        atomic_json(summary, result)
                    self.state.update(
                        job_id, stage="summarized", attempts=0, error_code=None
                    )
                    stage = "summarized"
                if self.private(job_id):
                    self.state.update(job_id, stage="local_done", error_code=None)
                    continue
                if cooldown and float(cooldown[0]) > now:
                    continue
                result = json.loads(summary.read_text())
                validate_summary(result)
                detailed = result.get("version") in (2, 3)
                resume = stage == "publishing"
                if detailed:
                    original = json.loads(transcript.read_text())["text"]
                    if (
                        result["provenance"]["source_hash"]
                        != hashlib.sha256(original.encode()).hexdigest()
                    ):
                        raise Permanent("record_source_mismatch")
                else:
                    # Legacy creation needs only its original page reconciliation.
                    found = self.notion.find(job_id)
                    if found:
                        self.state.update(
                            job_id,
                            stage="done",
                            notion_id=found["id"],
                            notion_url=found.get("url"),
                            error_code=None,
                            attempts=0,
                        )
                        continue
                    if resume:
                        raise Uncertain("notion_write_unconfirmed", delay=300)
                self.state.update(
                    job_id, stage="publishing"
                )  # durable intent BEFORE remote write
                stage = "publishing"
                try:
                    publisher = (
                        self.notion.guarded(
                            lambda: self.memory._guard(
                                job_id, json.loads(summary.read_text())
                            )
                        )
                        if self.memory
                        else self.notion
                    )
                    page = (
                        publisher.publish(
                            job_id, row["recorded_at"], result, resume=resume
                        )
                        if detailed
                        else publisher.create(job_id, row["recorded_at"], result)
                    )
                except Retryable as e:
                    if not isinstance(e, Uncertain):
                        stage = "summarized"
                        self.state.update(job_id, stage=stage)
                    raise
                self.state.update(
                    job_id,
                    stage="done",
                    notion_id=page["id"],
                    notion_url=page.get("url"),
                    attempts=0,
                    error_code=None,
                )
                if self.memory:
                    try:
                        self.memory.after_publication(
                            {
                                **row,
                                "notion_id": page["id"],
                                "notion_url": page.get("url"),
                            }
                        )
                    except Retryable as error:
                        logging.warning("memory_projection_pending code=%s", error.code)
                logging.info("published id=%s", job_id[:12])
            except Exception as e:
                if self.memory and self.private(job_id) and stage != "publishing":
                    self.state.update(
                        job_id,
                        stage="local_done",
                        visibility="local",
                        error_code=None,
                        blocked=0,
                    )
                    continue
                code = (
                    e.code
                    if isinstance(e, Retryable)
                    else "internal_" + type(e).__name__
                )
                if code in (
                    "resource_memory_pressure",
                    "resource_memory_status_unavailable",
                ):
                    self.state.update(
                        job_id,
                        next_attempt=now + max(getattr(e, "delay", 300), 300),
                        error_code=code,
                        blocked=0,
                    )
                    logging.warning(
                        "job_resource_wait id=%s code=%s", job_id[:12], code
                    )
                    continue
                attempts = row["attempts"] + 1
                delay = max(
                    getattr(e, "delay", 0),
                    min(3600, 30 * 2 ** min(attempts - 1, 7)) + random.uniform(0, 10),
                )
                # Uncertain writes remain in reconciliation indefinitely, never recreated.
                blocked = isinstance(e, Permanent) or (
                    attempts >= self.cfg.max_attempts and stage != "publishing"
                )
                self.state.update(
                    job_id,
                    attempts=attempts,
                    next_attempt=now + delay,
                    error_code=code,
                    blocked=int(blocked),
                )
                if code == "notion_rate_limit":
                    with self.state.db:
                        self.state.db.execute(
                            "INSERT OR REPLACE INTO meta VALUES('notion_cooldown',?)",
                            (str(now + delay),),
                        )
                    cooldown = (str(now + delay),)
                logging.warning(
                    "job_pending id=%s stage=%s code=%s", job_id[:12], stage, code
                )
