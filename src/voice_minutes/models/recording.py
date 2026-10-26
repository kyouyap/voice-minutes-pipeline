"""工程間で受け渡す録音の参照。"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Recording:
    """保存済み原音と録音日時。"""

    job_id: str
    audio_path: Path
    recorded_at: datetime
    recorded_at_text: str | None = None

    def __post_init__(self) -> None:
        """パスへ安全に使用できるIDと時差を確認する。"""
        if not self.job_id or any(
            c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
            for c in self.job_id
        ):
            raise ValueError("invalid_job_id")
        if self.recorded_at.tzinfo is None:
            raise ValueError("recording_timezone_required")
