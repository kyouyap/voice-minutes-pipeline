from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import time
import tomllib
from types import TracebackType
from typing import Any

from .notion import NotionClient
from ..models.settings import ConfigValues

from contextlib import closing
import hashlib
import re
import sqlite3
from datetime import datetime
from .sqlite import State
from .files import save_json
from .jpr import configure
from .macos import enable_icloud_downloads
from .keychain import store_token

DEFAULT_CONFIG = (
    Path.home() / "Library/Application Support/voice-minutes-pipeline/config.toml"
)
LABEL = "local.voice-minutes-pipeline"


class WorkerLock:
    """既存状態の技術操作を実行する。"""

    def __init__(self, data: Path) -> None:
        """操作に必要な設定と資源を準備する。"""
        self.path = data / "worker.lock"

    def __enter__(self) -> WorkerLock:
        """workerの排他lockを取得する。"""
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.file = self.path.open("a+")
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.file.close()
            raise RuntimeError("worker_busy_stop_service_first") from None
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """所有するlockを解放する。"""
        self.file.close()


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


def _launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    """対象サービスへのlaunchctl操作を一回実行する。"""
    return subprocess.run(
        ["/bin/launchctl", *args], capture_output=True, text=True, timeout=10
    )


def service_diagnostics() -> int:
    """Read only this agent's configuration and launchd messages, never audio/token data."""
    target = f"gui/{os.getuid()}/{LABEL}"
    plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    result = {
        "target": target,
        "registered": _launchctl("print", target).returncode == 0,
    }
    try:
        info = plist.stat()
        definition = plistlib.loads(plist.read_bytes())
        program = Path(definition["ProgramArguments"][0])
        result.update(
            plist_valid=definition.get("Label") == LABEL,
            plist_owner=info.st_uid,
            plist_mode=oct(info.st_mode & 0o777),
            program_executable=os.access(program, os.X_OK),
            working_directory_exists=Path(definition["WorkingDirectory"]).is_dir(),
        )
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        plistlib.InvalidFileException,
    ) as e:
        result["plist_error"] = type(e).__name__
    print(json.dumps(result, ensure_ascii=False, indent=2))
    try:
        logs = subprocess.run(
            [
                "/usr/bin/log",
                "show",
                "--last",
                "3m",
                "--style",
                "compact",
                "--predicate",
                f'process == "launchd" AND eventMessage CONTAINS "{LABEL}"',
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if logs.returncode == 0:
            print(logs.stdout[-6000:])
        else:
            print(
                "launchd詳細ログを取得できません。このコマンドは通常のターミナルで実行してください。"
            )
    except (OSError, subprocess.TimeoutExpired):
        print("launchd詳細ログの取得がタイムアウトまたは失敗しました。")
    return 0


def service(action: str) -> int:
    """対象workerの起動停止を実行する。"""
    target = f"gui/{os.getuid()}/{LABEL}"
    if action == "diagnose":
        return service_diagnostics()
    if action in {"status", "stop"}:
        command = "print" if action == "status" else "bootout"
        return subprocess.run(["/bin/launchctl", command, target]).returncode
    loaded = _launchctl("print", target).returncode == 0
    if loaded:
        if action == "restart":
            # Keep the registration: bootout/bootstrap races can strand the job.
            # SIGTERM also lets the worker cancel its separate child process group.
            result = _launchctl("kill", "SIGTERM", target)
            if result.returncode == 0:
                print("再起動を要求しました。KeepAliveにより通常30秒以内に再開します。")
                return 0
            if result.returncode != 3:  # ESRCH: registered but not running
                print(result.stderr.strip(), file=sys.stderr)
                return result.returncode
        result = _launchctl("kickstart", target)
    else:
        plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
        if not plist.is_file():
            print(
                "LaunchAgentのplistがありません。docs/setup.mdの導入手順を確認してください。",
                file=sys.stderr,
            )
            return 1
        # A previous bootout can leave the label draining after it returns.
        # Retry EIO only, for at most 20 seconds; never unload another live worker.
        for delay in [0, 1, 2, 3, 4, 5, 5]:
            if delay:
                time.sleep(delay)
            result = _launchctl("bootstrap", f"gui/{os.getuid()}", str(plist))
            if result.returncode != 5:
                break
    if result.returncode:
        print(
            result.stderr.splitlines()[0]
            if result.stderr.strip()
            else f"launchctl failed: {result.returncode}",
            file=sys.stderr,
        )
        service_diagnostics()
    else:
        print("サービスの起動を要求しました。")
    return result.returncode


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
        """DBを一貫したsnapshotとして保存し原音・成果物を保全する。"""
        cfg = self.settings
        dest = destination.expanduser().resolve()
        if dest == cfg.data.resolve() or cfg.data.resolve() in dest.parents:
            raise ValueError("backup_must_be_outside_data")
        dest.mkdir(parents=True, exist_ok=False, mode=0o700)
        with (
            closing(State(cfg.data / "state.sqlite3")) as state,
            sqlite3.connect(dest / "state.sqlite3") as target,
        ):
            state.db.backup(target)
        for name in ["audio", "transcripts", "summaries", "minutes_artifacts"]:
            if (cfg.data / name).exists():
                shutil.copytree(cfg.data / name, dest / name)
        shutil.copy2(config_path, dest / "config.toml")
        return dest
