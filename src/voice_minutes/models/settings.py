"""入口で確定した設定値を下位層へ渡す。"""

import math
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ConfigValues:
    """全工程が共有する確定済みの純粋な設定値。"""

    inbox: Path
    data: Path
    logs: Path
    settle_seconds: float = 30
    poll_seconds: float = 15
    cloud_enabled: bool = False
    data_source_id: str = ""
    database_id: str = ""
    minutes_bin: str = "minutes"
    codex_bin: str = "codex"
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    codex_model: str = "gpt-6.1-sol"
    max_attempts: int = 12
    resource_guard_enabled: bool = True
    resource_start_free_percent: float = 20.0
    resource_running_free_percent: float = 15.0
    resource_check_seconds: float = 5.0
    input_mode: str = "marker"
    jpr_since: str = ""

    parent_environment: dict[str, str] = field(default_factory=dict)
    minutes_config_text: str = ""
    minutes_timeout_seconds: float = 10800
    agent_timeout_seconds: int = 1800

    def __post_init__(self) -> None:
        """Minutesとagentの時間上限が有限か確認する。"""
        if (
            not math.isfinite(self.minutes_timeout_seconds)
            or self.minutes_timeout_seconds <= 0
            or not math.isfinite(self.agent_timeout_seconds)
            or self.agent_timeout_seconds <= 0
        ):
            raise ValueError("invalid_minutes_timeout")
