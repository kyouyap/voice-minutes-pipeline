"""管理操作のClientとその寿命を所有する。"""

from contextlib import closing
from pathlib import Path
from typing import Any
from ..clients.maintenance import ManagementClient, WorkerLock
from ..clients.sqlite import State
from ..clients.notion import NotionClient
from ..models.settings import ConfigValues
from .notion_publishing import find_page, reset_missing_root


class Maintenance:
    """管理要求を意味のある操作へ分離する。"""

    def __init__(self, settings: ConfigValues):
        """確定済み設定でClientを準備する。"""
        self.settings = settings
        self.client = ManagementClient(settings)

    def lock(self) -> WorkerLock:
        """worker排他を提供する。"""
        return self.client.lock()

    def prepare_worker(self) -> None:
        """同期取得を準備する。"""
        self.client.prepare_worker()

    @staticmethod
    def token(value: str) -> None:
        """秘密情報を保存する。"""
        ManagementClient.token(value)

    @staticmethod
    def service(action: str) -> int:
        """サービス操作を実行する。"""
        return ManagementClient.service(action)

    def check(self, remote: bool = False) -> dict[str, Any]:
        """導入状態を確認する。"""
        return self.client.check(remote)

    def configure_jpr(self, path: Path) -> None:
        """JPR入力を設定する。"""
        self.client.configure_jpr(path)

    def enable_cloud(self, path: Path) -> None:
        """送信許可を設定する。"""
        self.client.enable_cloud(path)

    def status(self) -> dict[str, Any]:
        """読取専用で状態を取得する。"""
        return self.client.status()

    def enqueue(self, audio: Path) -> str:
        """原音を通常取り込みへ送る。"""
        return self.client.enqueue(audio)

    def backup(self, destination: Path, config_path: Path) -> Path:
        """原音と保存状態を保全する。"""
        return self.client.backup(destination, config_path)

    def retry(self, prefix: str, resolve_missing: bool = False) -> None:
        """一意な未完了ジョブの再試行または明示照合を予約する。"""
        with closing(State(self.settings.data / "state.sqlite3")) as state:
            matches = [row for row in state.rows() if row["id"].startswith(prefix)]
            if len(matches) != 1:
                raise ValueError("id_missing_or_ambiguous")
            row = matches[0]
            if row["stage"] in {"done", "local_done"}:
                raise ValueError("job_already_finished")
            if resolve_missing:
                if row["stage"] != "publishing":
                    raise ValueError("not_an_uncertain_write")
                client = NotionClient(self.settings)
                if find_page(client, row["id"]):
                    raise ValueError("page_exists_use_retry_to_reconcile")
                reset_missing_root(client, row["id"])
                state.update(row["id"], stage="summarized")
            state.update(
                row["id"], attempts=0, next_attempt=0, error_code=None, blocked=0
            )
