"""macOSの空きメモリを確認し、通常ASRの開始待ち・中断を制御する。"""

from __future__ import annotations

import math
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypedDict

from ..models.job import Retryable
from ..models.settings import ConfigValues


class MemoryStatus(TypedDict):
    """メモリ監視で取得する空き容量と圧迫状態。"""

    free_percent: int
    pressure_level: int


def memory_status() -> MemoryStatus:
    """macOSのメモリ状態を取得する。

    Returns:
        空きメモリの割合と圧迫状態。

    Raises:
        Retryable: 状態を取得できず、安全な実行可否を判断できない場合。
    """
    try:
        free = subprocess.run(
            ["/usr/bin/memory_pressure", "-Q"],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        )
        pressure = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        )
        match = re.search(r"System-wide memory free percentage:\s*(\d+)%", free.stdout)
        level = int(pressure.stdout.strip())
        if not match or level not in (1, 2, 4):
            raise ValueError("unknown_memory_status")
        return {"free_percent": int(match[1]), "pressure_level": level}
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Retryable("resource_memory_status_unavailable", delay=300) from None


@dataclass
class MemoryPolicy:
    """開始時と実行中のメモリ下限を管理する。"""

    query: Callable[[], MemoryStatus] = memory_status
    start_percent: float = 20.0
    running_percent: float = 15.0
    check_seconds: float = 5.0

    def __post_init__(self) -> None:
        """メモリ下限と監視間隔が安全な範囲か確認する。"""
        if not (
            0 < self.running_percent <= self.start_percent <= 100
            and math.isfinite(self.check_seconds)
            and self.check_seconds > 0
        ):
            raise ValueError("invalid_memory_policy")

    def check(self, *, starting: bool) -> None:
        """メモリが不足していれば再試行待ちへ移す。

        Args:
            starting: 子プロセス開始前の確認かどうか。

        Raises:
            Retryable: 空きメモリ不足またはメモリ圧迫を検知した場合。
        """
        status = self.query()
        minimum = self.start_percent if starting else self.running_percent
        if status["pressure_level"] != 1 or status["free_percent"] < minimum:
            raise Retryable("resource_memory_pressure", delay=300)

    @classmethod
    def for_config(cls, cfg: ConfigValues) -> MemoryPolicy | None:
        """macOSかつ保護有効時に、設定から監視ポリシーを生成する。

        Args:
            cfg: パイプラインの処理設定。

        Returns:
            有効な監視ポリシー。無効な場合はNone。
        """
        if sys.platform != "darwin" or not cfg.resource_guard_enabled:
            return None
        return cls(
            start_percent=cfg.resource_start_free_percent,
            running_percent=cfg.resource_running_free_percent,
            check_seconds=cfg.resource_check_seconds,
        )
