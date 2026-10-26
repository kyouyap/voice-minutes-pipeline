"""取り込み操作とそのClient寿命を所有する。"""

from ..clients.recordings import RecordingsClient
from ..models.recording import Recording
from ..models.settings import ConfigValues


class RecordingIntake:
    """同期が完了した録音の参照を返す。"""

    def __init__(self, settings: ConfigValues):
        """確定済み設定からClientを準備する。"""
        self.client = RecordingsClient(settings)

    def scan(self, now: float | None = None) -> list[Recording]:
        """原音の同期確認と保存を行う。"""
        return self.client.scan(now)

    def refresh_privacy(self) -> None:
        """処理中に到着した旧非公開指定を取り込む。"""
        self.client.refresh_privacy()
