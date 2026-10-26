"""旧importの互換入口。"""

from .clients.jpr import (
    configure as configure,
    recording_date as recording_date,
    recordings as recordings,
    validate_container as validate_container,
)
