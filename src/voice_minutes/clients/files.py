"""原音・成果物の安全なファイル操作。"""

import json
import os
import tempfile
from pathlib import Path

from ..models.job import GenerationPending


def atomic_text(path: Path, text: str) -> None:
    """所有者だけが読める一時ファイルを同期してから置き換える。"""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".partial-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_json(path: Path, value: dict[str, object]) -> None:
    """native JSONを変形せずatomicに保存する。"""
    atomic_text(path, json.dumps(value, ensure_ascii=False))


def read_json(path: Path) -> dict[str, object]:
    """公開済み構造を検証するためJSON objectを読み取る。"""
    try:
        value: object = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (OSError, ValueError):
        raise GenerationPending("minutes_invalid_artifact", delay=300) from None


def read_cached_json(path: Path) -> dict[str, object] | None:
    """保存済み成果物があれば読み取り、存在しなければNoneを返す。"""
    if path.is_symlink():
        raise GenerationPending("minutes_invalid_artifact", delay=300)
    return read_json(path) if path.exists() else None
