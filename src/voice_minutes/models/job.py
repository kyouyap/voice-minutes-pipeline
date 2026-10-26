"""工程間で共有する公開例外とジョブ値。"""

from dataclasses import dataclass


class Retryable(Exception):
    """秘密を含まない理由コードと再試行待ち時間。"""

    def __init__(self, code: str, delay: float = 0):
        """理由コードと最短待ち時間を保持する。"""
        super().__init__(code)
        self.code, self.delay = code, delay


class Uncertain(Retryable):
    """外部保存の成否が不明で、照合を要する。"""


class Permanent(Retryable):
    """設定などの修正まで処理を止める。"""


class GenerationPending(Retryable):
    """議事録が完成しておらず、公開を保留する。"""


@dataclass
class Job:
    """既存jobs行の保存値を維持する状態。"""

    id: str
    audio: str
    recorded_at: str
    visibility: str
    stage: str = "queued"
    attempts: int = 0
    next_attempt: float = 0
    error_code: str | None = None
    notion_id: str | None = None
    notion_url: str | None = None
    blocked: int = 0
    updated_at: float = 0
