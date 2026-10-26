from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from typing import Any, TYPE_CHECKING
from pathlib import Path

from jsonschema import Draft202012Validator
from .pipeline import Permanent, Retryable, atomic_json
from .clients.notion import NotionClient as HTTPNotionClient
from .components.legacy_records import (
    page_payload,
    validate_summary as validate_summary,
)
from .prompts import DETAIL_PROMPT as PROMPT

if TYPE_CHECKING:
    from .resource_policy import MemoryPolicy

SCHEMA = Path(__file__).with_name("summary.schema.json")
ACTIVE_CHILD = None


def cancel_active_child():
    process = ACTIVE_CHILD
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run_private(
    args: Sequence[str],
    *,
    timeout: float,
    env: Mapping[str, str] | None = None,
    input: str | None = None,
    cwd: str | Path | None = None,
    memory_policy: MemoryPolicy | None = None,
) -> str:
    """子プロセスの出力を非公開で取得し、時間とメモリを監視する。

    Args:
        args: 実行するコマンドと引数。
        timeout: 実行時間の上限秒数。
        env: 子プロセスに渡す環境変数。
        input: 標準入力へ渡すテキスト。
        cwd: 子プロセスの作業ディレクトリ。
        memory_policy: 通常ASRのメモリ監視設定。

    Returns:
        子プロセスの標準出力。

    Raises:
        Permanent: コマンドを開始できない場合。
        Retryable: 時間上限、メモリ不足、コマンド失敗を検知した場合。
    """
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
                    raise Retryable("command_timeout") from None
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

    def __call__(self, path: Path) -> dict[str, Any]:
        """通常ASRをメモリ監視付きで実行し、保存済み分割結果から再開する。

        Args:
            path: 不変のローカル音声ファイル。

        Returns:
            文字起こし本文、区間、長さ、言語を含む結果。
        """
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

    def detailed(self, transcript):
        from .records import RecordBuilder

        return RecordBuilder(self.cfg, self.generate)(transcript)

    def __call__(self, transcript):
        return self.detailed(transcript)


class NotionClient(HTTPNotionClient):
    """旧worker向けの公開APIを維持する互換入口。"""

    def find(self, job_id):
        """旧呼出元へ一意なpageを返す。"""
        from .components.notion_publishing import find_page

        return find_page(self, job_id)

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
