"""管理操作のClientとその寿命を所有する。"""

from pathlib import Path
from typing import Any
from ..clients.maintenance import ManagementClient, WorkerLock
from ..models.settings import ConfigValues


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
