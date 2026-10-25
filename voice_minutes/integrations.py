from __future__ import annotations

import json
import copy
import getpass
import math
import os
import signal
import subprocess
import tempfile
import time
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from jsonschema import Draft202012Validator
from .pipeline import Permanent, Retryable, Uncertain, atomic_json
from .prompts import DETAIL_PROMPT as PROMPT

SCHEMA = Path(__file__).with_name("summary.schema.json")
ACTIVE_CHILD = None


def cancel_active_child():
    process = ACTIVE_CHILD
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def validate_summary(value):
    if value.get("version") in (2, 3):
        from .records import validate_record

        validate_record(value)
        return
    Draft202012Validator(json.loads(SCHEMA.read_text())).validate(value)


def run_private(args, *, timeout, env=None, input=None, cwd=None, memory_policy=None):
    """Never forward raw child output/errors to logs or the console."""
    global ACTIVE_CHILD
    if memory_policy:
        memory_policy.check(starting=True)
    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=cwd,
            start_new_session=True,
        )
    except OSError:
        raise Permanent("command_unavailable") from None
    ACTIVE_CHILD = process
    try:
        deadline = time.monotonic() + timeout
        pending_input = input
        while True:
            remaining = deadline - time.monotonic()
            try:
                stdout, _ = process.communicate(
                    input=pending_input,
                    timeout=min(remaining, memory_policy.check_seconds)
                    if memory_policy
                    else remaining,
                )
                break
            except subprocess.TimeoutExpired:
                pending_input = None
                if time.monotonic() >= deadline:
                    raise Retryable("command_timeout")
                if memory_policy:
                    memory_policy.check(starting=False)
        if process.returncode:
            raise Retryable("command_exit_" + str(process.returncode))
        return stdout
    except BaseException:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.communicate()
        raise
    finally:
        if ACTIVE_CHILD is process:
            ACTIVE_CHILD = None


def minutes_env(cfg):
    env = os.environ.copy()
    env["MINUTES_CONFIG_PATH"] = str(cfg.data / "minutes-config.toml")
    env["MINUTES_DATA_DIR"] = str(cfg.data / "minutes")
    env["MINUTES_FFMPEG"] = cfg.ffmpeg_bin
    return env


class LocalASR:
    def __init__(self, cfg):
        self.cfg = cfg

    def probe(self, path):
        s = run_private(
            [
                self.cfg.ffprobe_bin,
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
            seconds = float(json.loads(s)["format"]["duration"])
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError()
            return seconds
        except (ValueError, KeyError, TypeError):
            raise Permanent("invalid_audio") from None

    def __call__(self, path):
        from .resource_policy import MemoryPolicy

        duration = self.probe(path)
        parts_dir = self.cfg.data / "transcripts" / (path.stem + ".parts")
        parts_dir.mkdir(mode=0o700, exist_ok=True)
        combined = {
            "text": "",
            "segments": [],
            "duration_ms": round(duration * 1000),
            "language": "ja",
        }
        for index, start in enumerate(range(0, math.ceil(duration), 1800)):
            part_json = parts_dir / f"{index:05}.json"
            if part_json.exists():
                part = json.loads(part_json.read_text())
            else:
                with tempfile.TemporaryDirectory(
                    dir=self.cfg.data / "audio", prefix=".decode-"
                ) as work:
                    source = path
                    if duration > 1800:
                        source = Path(work) / "chunk.wav"
                        run_private(
                            [
                                self.cfg.ffmpeg_bin,
                                "-nostdin",
                                "-v",
                                "error",
                                "-ss",
                                str(start),
                                "-i",
                                str(path),
                                "-t",
                                "1800",
                                "-ar",
                                "16000",
                                "-ac",
                                "1",
                                "-c:a",
                                "pcm_s16le",
                                str(source),
                            ],
                            timeout=600,
                        )
                    raw = run_private(
                        [
                            self.cfg.minutes_bin,
                            "transcribe",
                            str(source),
                            "--json",
                            "--language",
                            "ja",
                        ],
                        timeout=7200,
                        env=minutes_env(self.cfg),
                        memory_policy=MemoryPolicy.for_config(self.cfg),
                    )
                    try:
                        part = json.loads(raw)["data"]
                        if not isinstance(part["text"], str):
                            raise ValueError()
                    except (ValueError, TypeError, KeyError):
                        raise Retryable("minutes_invalid_json") from None
                    atomic_json(part_json, part)
            combined["text"] += part["text"] + "\n"
            for seg in part.get("segments", []):
                combined["segments"].append(
                    {**seg, "start": seg["start"] + start, "end": seg["end"] + start}
                )
        if not combined["text"].strip():
            raise Permanent("empty_transcript")
        return combined


def codex_command(binary, schema, output, work, model=None):
    args = [
        binary,
        "exec",
        "--ignore-user-config",
        "--ignore-rules",
        "--strict-config",
        "--skip-git-repo-check",
        "--ephemeral",
        "--sandbox",
        "read-only",
        "-c",
        'approval_policy="never"',
        "-c",
        'web_search="disabled"',
        "--output-schema",
        str(schema),
        "--output-last-message",
        str(output),
        "--cd",
        str(work),
        "--color",
        "never",
    ]
    # read-only alone still permits reads. Disable the installed CLI's other
    # tool surfaces too, rather than relying on transcript instructions.
    disabled = [
        "shell_tool",
        "unified_exec",
        "multi_agent",
        "multi_agent_v2",
        "view_image",
        "image_generation",
        "apps",
        "plugins",
        "remote_plugin",
        "hooks",
        "memories",
        "chronicle",
        "code_mode",
        "code_mode_host",
        "browser_use",
        "browser_use_external",
        "browser_use_full_cdp_access",
        "computer_use",
        "in_app_browser",
        "in_app_chat",
        "in_app_voice",
        "in_app_dictation",
        "in_app_local_automation",
        "skill_search",
        "skill_mcp_dependency_install",
        "tool_suggest",
        "auth_elicitation",
        "tool_call_mcp_elicitation",
        "realtime_conversation",
        "sleep_tool",
        "artifact",
        "goals",
    ]
    for name in disabled:
        args.extend(["-c", f"features.{name}=false"])
    args.extend(
        [
            "-c",
            "features.skip_host_skill_discovery=true",
            "-c",
            "cloud.skills.enabled=false",
            "-c",
            "skills.include_instructions=false",
            "-c",
            "tools.update_plan.enabled=false",
            "-c",
            "tools.experimental_request_user_input.enabled=false",
        ]
    )
    if model:
        args.extend(["--model", model])
    return args + ["-"]


class CodexSummarizer:
    def __init__(self, cfg):
        self.cfg = cfg

    def generate(self, data, *, prompt=None, schema=None):
        schema = schema or SCHEMA
        root = self.cfg.data / "codex"
        auth = root / "auth.json"
        if auth.is_file():
            credentials = json.loads(auth.read_text())
            if credentials.get("OPENAI_API_KEY") or credentials.get("auth_mode") in {
                "apikey",
                "api_key",
            }:
                raise Permanent("codex_chatgpt_login_required")
        work = root / "work"
        work.mkdir(parents=True, exist_ok=True, mode=0o700)
        env = {
            k: os.environ[k]
            for k in ["HOME", "PATH", "TMPDIR", "LANG", "SSL_CERT_FILE"]
            if k in os.environ
        }
        env["CODEX_HOME"] = str(root)
        # Never inherit API keys, MCP configuration, shell setup or user hooks.
        with tempfile.TemporaryDirectory(dir=root, prefix=".result-") as temp:
            output = Path(temp) / "summary.json"
            run_private(
                codex_command(
                    self.cfg.codex_bin, schema, output, work, self.cfg.codex_model
                ),
                timeout=900,
                env=env,
                input=(prompt or PROMPT) + json.dumps(data, ensure_ascii=False),
            )
            try:
                value = json.loads(output.read_text())
                Draft202012Validator(json.loads(Path(schema).read_text())).validate(
                    value
                )
                return value
            except Exception:
                raise Retryable("codex_invalid_schema") from None

    def detailed(self, transcript, *, enrichment=None):
        from .records import RecordBuilder

        return RecordBuilder(self.cfg, self.generate)(transcript, enrichment=enrichment)

    def __call__(self, transcript):
        return self.detailed(transcript)


def rich(text):
    return [
        {"type": "text", "text": {"content": text[i : i + 1900]}}
        for i in range(0, len(text), 1900)
    ]


def page_payload(data_source_id, job_id, recorded_at, s):
    validate_summary(s)
    detailed = s.get("version") in (2, 3)
    if detailed:
        s = s["summary"]
        recorded_at = (
            datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
            .date()
            .isoformat()
        )

    def block(kind, text, **more):
        return {
            "object": "block",
            "type": kind,
            kind: {"rich_text": rich(text), **more},
        }

    payload = {
        "parent": {"type": "data_source_id", "data_source_id": data_source_id},
        "properties": {
            "タイトル": {"title": rich(s["title"])},
            "録音日時": {"date": {"start": recorded_at}},
            "カテゴリ": {"multi_select": [{"name": s["category"]}]},
            "参加者": {
                "multi_select": [{"name": v} for v in dict.fromkeys(s["participants"])]
            },
            "ToDo有無": {"checkbox": bool(s["todos"])},
            "処理ID": {"rich_text": rich(job_id)},
        },
    }
    if detailed:
        return payload | {"children": [block("paragraph", "記録を整理中")]}
    children = [block("heading_2", "概要"), block("paragraph", s["overview"])]
    sections = [
        ("重要な論点", "topics"),
        ("決定事項", "decisions"),
        ("未決事項", "open_questions"),
        ("アイデア・気づき", "ideas"),
        ("不確実な情報", "uncertainties"),
    ]
    for title, key in sections:
        if s[key]:
            children.append(block("heading_2", title))
            children.extend(block("bulleted_list_item", v) for v in s[key])
    if s["todos"]:
        children.append(block("heading_2", "ToDo"))
        for t in s["todos"]:
            details = " / ".join(v for v in [t["assignee"], t["due"]] if v)
            children.append(
                block(
                    "to_do",
                    t["task"] + ("（" + details + "）" if details else ""),
                    checked=False,
                )
            )
    children.append(
        block(
            "paragraph",
            "AIによる整理です。聞き取りと要約の誤りは原音で確認してください。",
        )
    )
    return payload | {"children": children}


class NotionClient:
    def __init__(self, cfg, token=None, opener=None):
        self.cfg, self._token = cfg, token
        self.opener = opener or urllib.request.urlopen
        self.last_request = 0
        self._rate = {"lock": threading.Lock(), "last": 0.0}
        self._guard = None

    def guarded(self, guard):
        client = copy.copy(self)
        previous = self._guard

        def check():
            if previous:
                previous()
            guard()

        client._guard = check
        return client

    def token(self):
        if self._token is None:
            self._token = run_private(
                [
                    "/usr/bin/security",
                    "find-generic-password",
                    "-s",
                    "voice-minutes-pipeline.notion",
                    "-a",
                    getpass.getuser(),
                    "-w",
                ],
                timeout=30,
            ).strip()
        if not self._token:
            raise Permanent("notion_missing_token")
        return self._token

    def request(self, method, path, body=None, *, write=False, guard=None):
        with self._rate["lock"]:
            return self._request_locked(method, path, body, write=write, guard=guard)

    def _request_locked(self, method, path, body=None, *, write=False, guard=None):
        wait = max(0, 0.4 - (time.monotonic() - self._rate["last"]))
        if wait:
            time.sleep(wait)
        req = urllib.request.Request(
            "https://api.notion.com/v1/" + path,
            data=json.dumps(body, ensure_ascii=False).encode()
            if body is not None
            else None,
            method=method,
            headers={
                "Authorization": "Bearer " + self.token(),
                "Notion-Version": "2026-03-11",
                "Content-Type": "application/json",
            },
        )
        if self._guard:
            self._guard()
        if guard:
            guard()
        self.last_request = self._rate["last"] = time.monotonic()
        try:
            with self.opener(req, timeout=45) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in {429, 529}:
                try:
                    delay = float(e.headers.get("Retry-After", "60"))
                except ValueError:
                    delay = 60
                raise Retryable("notion_rate_limit", delay=delay) from None
            if e.code >= 500 or e.code == 408:
                raise (Uncertain if write else Retryable)(
                    "notion_http_" + str(e.code)
                ) from None
            raise Permanent("notion_http_" + str(e.code)) from None
        except (OSError, TimeoutError, ValueError):
            raise (Uncertain if write else Retryable)("notion_transport") from None

    def find(self, job_id):
        result = self.request(
            "POST",
            f"data_sources/{self.cfg.data_source_id}/query",
            {
                "filter": {"property": "処理ID", "rich_text": {"equals": job_id}},
                "page_size": 2,
            },
        )
        pages = result["results"]
        if len(pages) > 1:
            raise Permanent("notion_duplicate_existing")
        return pages[0] if pages else None

    def create(self, job_id, recorded_at, summary):
        return self.request(
            "POST",
            "pages",
            page_payload(self.cfg.data_source_id, job_id, recorded_at, summary),
            write=True,
        )

    def publish(self, job_id, recorded_at, record, *, resume=False):
        from .publishing import publish_record

        return publish_record(self, job_id, recorded_at, record, resume=resume)

    def reset_missing(self, job_id):
        from .publishing import reset_missing_root

        return reset_missing_root(self, job_id)

    def publish_revision(self, request, record, *, resume=False):
        from .revisions import publish_revision

        return publish_revision(self, request, record, resume=resume)
