"""単一workerの排他とmacOSサービス操作を担う。"""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time
from types import TracebackType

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


def _launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    """対象サービスへのlaunchctl操作を一回実行する。"""
    return subprocess.run(
        ["/bin/launchctl", *args], capture_output=True, text=True, timeout=10
    )


def service_diagnostics() -> int:
    """対象workerの定義とlaunchd診断だけを表示する。"""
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
                "LaunchAgentのplistがありません。docs/operations/setup.mdの導入手順を確認してください。",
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
