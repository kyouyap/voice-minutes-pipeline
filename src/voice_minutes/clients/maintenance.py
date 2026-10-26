from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tomllib
from typing import Any

from .backup import create_backup
from .worker import WorkerLock as WorkerLock, service as service
from .notion import NotionClient
from ..models.settings import ConfigValues

from contextlib import closing
import hashlib
import re
import sqlite3
from datetime import datetime
from .files import save_json
from .jpr import configure
from .macos import enable_icloud_downloads
from .keychain import store_token

DEFAULT_CONFIG = (
    Path.home() / "Library/Application Support/voice-minutes-pipeline/config.toml"
)


def check(cfg: ConfigValues, remote: bool = False) -> dict[str, Any]:
    """確定済み設定に対応する導入状態を取得する。"""
    result: dict[str, Any] = {
        "config": True,
        "cloud_enabled": cfg.cloud_enabled,
        "inbox_exists": cfg.inbox.is_dir(),
    }
    for name in ["minutes", "codex", "ffmpeg", "ffprobe"]:
        result[name + "_available"] = bool(
            shutil.which(
                getattr(cfg, name + "_bin"),
                path=cfg.parent_environment.get("PATH", os.defpath),
            )
        )
    try:
        speech = tomllib.loads(cfg.minutes_config_text)["transcription"]
        name = speech["model"]
        minimum = {
            "tiny": 70_000_000,
            "base": 130_000_000,
            "small": 400_000_000,
            "medium": 1_400_000_000,
            "large-v3": 3_000_000_000,
        }[name]
        model_path = str(speech.get("model_path", cfg.data / "minutes/models"))
        if model_path.startswith("~/"):
            model_path = cfg.parent_environment["HOME"] + model_path[1:]
        folder = Path(model_path)
        model = folder / f"ggml-{name}.bin"
        result["speech_model_installed"] = (
            model.is_file() and model.stat().st_size > minimum
        )
    except (OSError, ValueError, KeyError, TypeError):
        result["speech_model_installed"] = False
    result["isolated_codex_auth"] = bool((cfg.data / "codex/auth.json").is_file())
    try:
        env = dict(cfg.parent_environment)
        r = subprocess.run(
            [cfg.codex_bin, "login", "status"],
            env={**env, "CODEX_HOME": str(cfg.data / "codex")},
            capture_output=True,
            text=True,
            timeout=30,
        )
        result["codex_logged_in"] = r.returncode == 0 and "ChatGPT" in (
            r.stdout + r.stderr
        )
    except (OSError, subprocess.TimeoutExpired):
        result["codex_logged_in"] = False
    try:
        token = NotionClient(cfg).token()
        result["notion_keychain_token"] = bool(token)
        if remote:
            source = NotionClient(cfg, token).request(
                "GET", "data_sources/" + cfg.data_source_id
            )
            expected = {
                "タイトル": "title",
                "録音日時": "date",
                "カテゴリ": "multi_select",
                "参加者": "multi_select",
                "ToDo有無": "checkbox",
                "処理ID": "rich_text",
            }
            result["notion_schema"] = all(
                source.get("properties", {}).get(k, {}).get("type") == v
                for k, v in expected.items()
            )
    except Exception:
        result["notion_keychain_token"] = False
    return result


class ManagementClient:
    """単独の管理要求をClientへ接続する。"""

    def __init__(self, settings: ConfigValues):
        """確定済み設定を保持する。"""
        self.settings = settings

    def lock(self) -> WorkerLock:
        """worker排他の寿命を呼出元へ返す。"""
        return WorkerLock(self.settings.data)

    def prepare_worker(self) -> None:
        """iCloud原音のローカル化をこのプロセスへ許可する。"""
        enable_icloud_downloads()

    @staticmethod
    def token(value: str) -> None:
        """入力済みsecretだけをKeychainへ渡す。"""
        store_token(value)

    @staticmethod
    def service(action: str) -> int:
        """指定サービスの管理操作を実行する。"""
        return service(action)

    def check(self, remote: bool = False) -> dict[str, Any]:
        """設定済み外部環境を検査する。"""
        return check(self.settings, remote)

    def configure_jpr(self, config_path: Path) -> None:
        """既存設定を保持してJPR入口を設定する。"""
        configure(config_path, self.settings)

    def enable_cloud(self, path: Path) -> None:
        """明示指定された送信許可だけを変更する。"""
        original = path.read_text()
        updated, count = re.subn(
            r"(?m)^cloud_enabled\s*=\s*false\s*$", "cloud_enabled = true", original
        )
        if not count and not self.settings.cloud_enabled:
            raise RuntimeError("cloud_setting_not_found")
        temporary = path.with_suffix(".partial")
        temporary.write_text(updated)
        os.replace(temporary, path)

    def status(self) -> dict[str, Any]:
        """読取専用接続で状態を表示用に取得する。"""
        path = self.settings.data / "state.sqlite3"
        result: dict[str, Any] = dict(
            cloud_enabled=self.settings.cloud_enabled,
            state_exists=path.is_file(),
            jobs=[],
            waiting_sources=0,
            heartbeat={},
        )
        if path.is_file():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                result["jobs"] = [
                    dict(row)
                    for row in db.execute(
                        "SELECT id,stage,visibility,attempts,error_code,blocked,notion_url FROM jobs ORDER BY recorded_at,id"
                    )
                ]
                result["waiting_sources"] = db.execute(
                    "SELECT COUNT(*) FROM sources WHERE hash IS NULL"
                ).fetchone()[0]
                result["heartbeat"] = dict(
                    db.execute(
                        "SELECT key,value FROM meta WHERE key IN ('heartbeat','worker_pid')"
                    )
                )
        return result

    def enqueue(self, audio: Path) -> str:
        """通常録音として安全なコピーと完了markerを作る。"""
        if audio.is_symlink():
            raise ValueError("audio_symlink")
        source = audio.resolve(strict=True)
        folder = self.settings.inbox
        folder.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with source.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        identity = digest.hexdigest()
        dest = folder / (identity + source.suffix.lower())
        temporary = folder / (".enqueue-" + str(os.getpid()))
        shutil.copyfile(source, temporary)
        os.replace(temporary, dest)
        save_json(
            dest.with_suffix(dest.suffix + ".ready.json"),
            dict(
                sha256=identity,
                recorded_at=datetime.fromtimestamp(source.stat().st_mtime)
                .astimezone()
                .isoformat(),
            ),
        )
        return identity

    def backup(self, destination: Path, config_path: Path) -> Path:
        """worker停止下で復旧に必要なファイルを退避する。"""
        return create_backup(self.settings, destination, config_path)
