"""Minutes CLIを専用環境で実行し、native JSONを読み取る。"""

from __future__ import annotations

import json
import os
import re
from importlib.resources import files
from pathlib import Path
from typing import cast

from ..models.job import Permanent, Retryable
from ..models.settings import ConfigValues
from .files import atomic_text
from .processes import run_private
from .resource_policy import MemoryPolicy


class MinutesClient:
    """CLI・設定ファイル・テンプレートの具体的操作を担う。"""

    def __init__(self, settings: ConfigValues):
        """入口で確定した設定値を保持する。"""
        self.settings = settings
        self.work = settings.data / "codex" / "work"
        self.output = settings.data / "meetings"
        self.environment: dict[str, str] | None = None

    def _prepare(self) -> dict[str, str]:
        """API認証を拒否し、ユーザーのglobal設定に依存しない環境を準備する。"""
        cfg = self.settings
        root = cfg.data / "codex"
        auth = root / "auth.json"
        try:
            if auth.exists():
                credentials = json.loads(auth.read_text())
                if (
                    not isinstance(credentials, dict)
                    or credentials.get("OPENAI_API_KEY")
                    or credentials.get("auth_mode") in ("apikey", "api_key")
                ):
                    raise Permanent("codex_chatgpt_login_required")
        except (OSError, ValueError):
            raise Permanent("codex_auth_invalid") from None
        if self.environment is not None:
            return self.environment
        for directory in (cfg.data, root, self.work, self.output, cfg.data / "minutes"):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            directory.chmod(0o700)
        template = (
            files("voice_minutes")
            .joinpath("templates/minutes/meeting-record.md")
            .read_text()
        )
        if "MEETING_RECORD_V1" not in template:
            raise Permanent("minutes_template_invalid")
        atomic_text(self.work / ".minutes/templates/meeting-record.md", template)
        config = cfg.minutes_config_text
        config = _update_section(config, "", {"output_dir": str(self.output)})
        config = _update_section(
            config,
            "transcription",
            {"engine": "whisper", "language": "ja"},
            defaults={
                "model": "large-v3",
                "model_path": str(cfg.data / "minutes/models"),
            },
        )
        config = _update_section(
            config,
            "summarization",
            {
                "engine": "agent",
                "agent_command": cfg.codex_bin,
                "agent_model": cfg.codex_model,
                "agent_timeout_secs": cfg.agent_timeout_seconds,
            },
        )
        config = _update_section(
            config,
            "diarization",
            {"engine": "pyannote-rs"},
            defaults={
                "model": "legacy",
                "model_path": str(cfg.data / "minutes/models"),
            },
        )
        atomic_text(cfg.data / "minutes-config.toml", config)
        env = {
            key: os.environ[key]
            for key in ("HOME", "PATH", "TMPDIR", "LANG", "SSL_CERT_FILE")
            if key in os.environ
        }
        env.update(
            CODEX_HOME=str(root),
            MINUTES_CONFIG_PATH=str(cfg.data / "minutes-config.toml"),
            MINUTES_DATA_DIR=str(cfg.data / "minutes"),
            MINUTES_FFMPEG=cfg.ffmpeg_bin,
        )
        version = run_private(
            [cfg.minutes_bin, "--version"], timeout=30, env=env, cwd=self.work
        )
        if not version.splitlines() or not re.fullmatch(
            r"minutes 0\.30\.10-vmp\.[0-9a-f]{64}", version.splitlines()[0]
        ):
            raise Permanent("minutes_patched_binary_required")
        self.environment = env
        return env

    def process(self, audio_path: Path) -> Path:
        """音声を処理し、stdout JSONが示す専用保存先を返す。

        Args:
            audio_path: 保存済み原音。

        Returns:
            専用meetings配下のnative Markdownパス。

        Raises:
            Retryable: 不成功statusや不正な出力の場合。
            Permanent: 専用認証・patched binaryが不適合の場合。
        """
        cfg = self.settings
        raw = run_private(
            [
                cfg.minutes_bin,
                "process",
                str(audio_path),
                "--content-type",
                "meeting",
                "--language",
                "ja",
                "--template",
                "meeting-record",
            ],
            timeout=cfg.minutes_timeout_seconds,
            env=self._prepare(),
            cwd=self.work,
            memory_policy=MemoryPolicy.for_config(cfg),
        )
        try:
            result = json.loads(raw)
            if (
                not isinstance(result, dict)
                or result.get("status") != "done"
                or not isinstance(result.get("file"), str)
                or not result["file"]
            ):
                raise ValueError
            return self._meeting_path(Path(result["file"]))
        except (ValueError, TypeError):
            raise Retryable("minutes_invalid_process_result", delay=300) from None

    def _meeting_path(self, path: Path) -> Path:
        """専用出力ディレクトリ内の既存Markdownに限定する。"""
        candidate = path if path.is_absolute() else self.work / path
        try:
            resolved = candidate.resolve(strict=True)
            if (
                resolved.suffix != ".md"
                or not resolved.is_file()
                or not resolved.is_relative_to(self.output.resolve())
            ):
                raise ValueError
            return resolved
        except (OSError, ValueError):
            raise Retryable("minutes_invalid_meeting_path", delay=300) from None

    def get(self, meeting_path: Path) -> dict[str, object]:
        """processが返した保存先をget --jsonで読み取る。"""
        env = self._prepare()
        path = self._meeting_path(meeting_path)
        raw = run_private(
            [self.settings.minutes_bin, "get", str(path), "--json"],
            timeout=120,
            env=env,
            cwd=self.work,
        )
        try:
            value: object = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError
            return cast(dict[str, object], value)
        except (ValueError, TypeError):
            raise Retryable("minutes_invalid_json", delay=300) from None


def _update_section(
    text: str,
    section: str,
    values: dict[str, str | int],
    *,
    defaults: dict[str, str | int] | None = None,
) -> str:
    """既存のモデル選択と無関係なnative設定を保持して必要なキーを更新する。"""
    headers = list(re.finditer(r"(?m)^\[([^\]\n]+)\][ \t]*(?:#.*)?$", text))
    if section:
        matching = [item for item in headers if item.group(1) == section]
        if matching:
            header = matching[0]
            start = header.end()
            end = next(
                (item.start() for item in headers if item.start() > start), len(text)
            )
        else:
            return _update_section(
                text.rstrip() + f"\n[{section}]\n", section, values, defaults=defaults
            )
    else:
        start, end = 0, headers[0].start() if headers else len(text)
    body = text[start:end]
    for key, value in {**(defaults or {}), **values}.items():
        pattern = rf"(?m)^{re.escape(key)}\s*=.*$"
        if key not in values and re.search(pattern, body):
            continue
        line = f"{key} = {json.dumps(value, ensure_ascii=False)}"
        if re.search(pattern, body):
            body = re.sub(pattern, lambda _: line, body)
        else:
            body = body.rstrip() + "\n" + line + "\n"
    return text[:start] + body + text[end:]
