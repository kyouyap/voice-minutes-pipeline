"""管理要求を対応Componentへ委譲する。"""

from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any
from ..components.maintenance import Maintenance as Operations
from ..components.job_tracking import JobTracking
from ..components.notion_publishing import NotionPublishing
from ..models.settings import ConfigValues


class Maintenance:
    """Commandが利用する管理操作。"""

    def __init__(self, settings: ConfigValues):
        """管理Componentを準備する。"""
        self.operations = Operations(settings)
        self.tracking = JobTracking(settings)
        self.publishing = NotionPublishing(settings)

    def lock(self) -> AbstractContextManager[Any]:
        """worker排他範囲を提供する。"""
        return self.operations.lock()

    def prepare_worker(self) -> None:
        """取り込みプロセスを準備する。"""
        self.operations.prepare_worker()

    @staticmethod
    def token(value: str) -> None:
        """secret保存を委譲する。"""
        Operations.token(value)

    @staticmethod
    def service(action: str) -> int:
        """サービス管理を委譲する。"""
        return Operations.service(action)

    def check(self, remote: bool = False) -> dict[str, Any]:
        """導入状態を取得する。"""
        return self.operations.check(remote)

    def status(self) -> dict[str, Any]:
        """読取専用の全体状態を取得する。"""
        return self.operations.status()

    def configure_jpr(self, path: Path) -> None:
        """入力設定の変更を委譲する。"""
        self.operations.configure_jpr(path)

    def enable_cloud(self, path: Path) -> None:
        """送信許可の変更を委譲する。"""
        self.operations.enable_cloud(path)

    def enqueue(self, audio: Path) -> str:
        """録音の通常取り込みを依頼する。"""
        return self.operations.enqueue(audio)

    def backup(self, destination: Path, config_path: Path) -> Path:
        """保全操作を委譲する。"""
        return self.operations.backup(destination, config_path)

    def retry(self, prefix: str, resolve_missing: bool = False) -> None:
        """未完了ジョブの再開予約を委譲する。"""
        job = self.tracking.get_unfinished(prefix)
        if resolve_missing:
            if job.stage != "publishing":
                raise ValueError("not_an_uncertain_write")
            self.publishing.confirm_missing(job.id)
            job.stage = "summarized"
        job.attempts, job.next_attempt, job.error_code, job.blocked = 0, 0, None, 0
        self.tracking.save(job)
