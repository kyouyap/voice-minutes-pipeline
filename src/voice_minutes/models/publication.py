"""公開操作の結果。"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class PublishResult:
    """完了・待機・成否不明・復旧待ちを区別する。"""

    status: Literal["complete", "waiting", "reconcile", "blocked"]
    page_id: str | None = None
    page_url: str | None = None
    error_code: str | None = None
    retry_after_seconds: float = 0
