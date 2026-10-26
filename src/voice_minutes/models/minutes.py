"""保存済み議事録の参照。nativeの本文構造は再定義しない。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class ArtifactRef:
    """公開工程が読み取る永続化済み成果物。"""

    job_id: str
    path: Path
    kind: Literal["minutes", "legacy_summary", "legacy_record"]
