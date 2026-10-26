"""同期確認と変更不能な原音コピー。"""

from __future__ import annotations
import hashlib
import json
import logging
import math
import os
import stat
import tempfile
import time
from datetime import datetime
from pathlib import Path
from ..models.settings import ConfigValues
from ..models.recording import Recording
from ..models.job import Permanent, Retryable
from .sqlite import State
from .processes import run_private


def probe(cfg: ConfigValues, path: Path) -> float:
    """原音の正の再生時間を検査する。"""
    raw = run_private(
        [
            cfg.ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        timeout=120,
    )
    try:
        seconds = float(json.loads(raw)["format"]["duration"])
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError
        return seconds
    except (ValueError, KeyError, TypeError):
        raise Permanent("invalid_audio") from None


def read_marker(path: Path) -> tuple[str, datetime]:
    """原音に対応する完了markerと日時を検証する。"""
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


class RecordingsClient:
    """原音の同期観測を所有し、ジョブは登録しない。"""

    def __init__(self, cfg: ConfigValues):
        """確定済み設定を受け取る。"""
        self.cfg = cfg
        self.found: list[Recording] = []

    def scan(self, now: float | None = None) -> list[Recording]:
        """SQLite観測の寿命を走査内へ限定する。"""
        (self.cfg.data / "audio").mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state = State(self.cfg.data / "state.sqlite3")
        try:
            return self._scan(now)
        finally:
            self.state.close()

    def refresh_privacy(self) -> None:
        """遅れて到着した旧非公開markerを保存する。"""
        self.state = State(self.cfg.data / "state.sqlite3")
        try:
            self.refresh_private_intents()
        finally:
            self.state.close()

    def refresh_private_intents(self) -> set[str]:
        """旧非公開markerの意図を保存し既存意図を取得する。"""
        private_hashes: set[str] = set()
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
        return private_hashes

    def _scan(self, now: float | None = None) -> list[Recording]:
        """同期を確認して保存済み原音の参照を返す。"""
        self.found = []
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
            return self.found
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

        return self.found

    def _admit(
        self, path: Path, private: bool, now: float, private_hashes: set[str]
    ) -> None:
        """同期済み原音を変更不能なコピーへ保存する。"""
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size == 0:
            return
        previous = self.state.db.execute(
            "SELECT * FROM sources WHERE path=?", (str(path),)
        ).fetchone()
        signature = (st.st_size, st.st_mtime_ns)
        registered = (
            previous
            and previous["hash"]
            and self.state.db.execute(
                "SELECT 1 FROM jobs WHERE id=?", (previous["hash"],)
            ).fetchone()
        )
        if self.cfg.input_mode == "jpr" and registered:
            return  # Metadata edits of an admitted recording are not new meetings.
        if previous and (previous["size"], previous["mtime"]) == signature:
            if registered:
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

                validate_container(Path(tmp))
                probe(self.cfg, Path(tmp))
            after = path.lstat()
            if (after.st_size, after.st_mtime_ns) != signature:
                return
            dest = self.cfg.data / "audio" / (job_id + path.suffix.lower())
            if not dest.exists():
                os.replace(tmp, dest)
            self.found.append(Recording(job_id, dest, date, date.isoformat()))
            if private:
                with self.state.db:
                    self.state.db.execute(
                        "INSERT OR IGNORE INTO private_intents VALUES(?)", (job_id,)
                    )
            with self.state.db:
                self.state.db.execute(
                    "UPDATE sources SET hash=? WHERE path=?", (job_id, str(path))
                )
            logging.info("ingested id=%s", job_id[:12])
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
