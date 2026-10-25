"""Conservative macOS admission and cancellation for local speech models."""

from dataclasses import dataclass
import math
import re
import subprocess
import sys

from .pipeline import Retryable


def memory_status():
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
    query: object = memory_status
    start_percent: float = 20.0
    running_percent: float = 15.0
    check_seconds: float = 5.0

    def __post_init__(self):
        if not (
            0 < self.running_percent <= self.start_percent <= 100
            and math.isfinite(self.check_seconds)
            and self.check_seconds > 0
        ):
            raise ValueError("invalid_memory_policy")

    def check(self, *, starting):
        status = self.query()
        minimum = self.start_percent if starting else self.running_percent
        if status["pressure_level"] != 1 or status["free_percent"] < minimum:
            raise Retryable("resource_memory_pressure", delay=300)

    @classmethod
    def for_config(cls, cfg):
        if sys.platform != "darwin" or not getattr(cfg, "resource_guard_enabled", True):
            return None
        return cls(
            start_percent=getattr(cfg, "resource_start_free_percent", 20.0),
            running_percent=getattr(cfg, "resource_running_free_percent", 15.0),
            check_seconds=getattr(cfg, "resource_check_seconds", 5.0),
        )
