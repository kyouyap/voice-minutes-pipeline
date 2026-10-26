"""旧CLI importの互換入口。"""

from .commands.cli import main as main, entry as entry
from .clients.maintenance import (
    check as check,
    service as service,
    WorkerLock as WorkerLock,
)
