"""Read-only adapter for the observed Just Press Record M4A layout."""

from datetime import datetime
from pathlib import Path
import struct
from collections.abc import Iterator
from ..models.settings import ConfigValues


def recording_date(path: Path) -> datetime:
    # JPR's date folder and time filename avoid cloud download/mtime ambiguity.
    """JPRのディレクトリと名前から録音日時を取得する。"""
    return datetime.strptime(
        path.parent.name + "/" + path.stem, "%Y-%m-%d/%H-%M-%S"
    ).astimezone()


def recordings(folder: Path) -> Iterator[Path]:
    """JPRの正規録音だけを順に列挙する。"""
    if not folder.is_dir() or folder.is_symlink():
        return
    for day in sorted(folder.iterdir()):
        if not day.is_dir() or day.is_symlink():
            continue
        try:
            datetime.strptime(day.name, "%Y-%m-%d")
        except ValueError:
            continue
        for path in sorted(day.glob("*.m4a")):
            if not path.is_symlink():
                yield path


def validate_container(path: Path) -> None:
    # Reject open-ended/truncated MP4 atoms and require the app's final metadata
    # box, observed on this device. Never guess completion from size alone.
    """JPRの最終metadataとコンテナの完全性を確認する。"""
    end = path.stat().st_size
    seen = set()
    last = None
    with path.open("rb") as source:
        while source.tell() < end:
            start = source.tell()
            header = source.read(8)
            if len(header) != 8:
                raise ValueError("jpr_truncated_atom")
            size, kind = struct.unpack(">I4s", header)
            minimum = 8
            if size == 1:
                extended = source.read(8)
                if len(extended) != 8:
                    raise ValueError("jpr_truncated_atom")
                size = struct.unpack(">Q", extended)[0]
                minimum = 16
            if size < minimum or start + size > end:
                raise ValueError("jpr_unfinished_container")
            seen.add(kind)
            last = kind
            source.seek(start + size)
    if not {b"ftyp", b"moov", b"mdat", b"JPR2"} <= seen or last != b"JPR2":
        raise ValueError("jpr_missing_final_metadata")


def configure(config_path: Path, cfg: ConfigValues) -> None:
    """Called from the user's normal terminal; preserve all unrelated settings."""
    import tomllib
    import json
    import os
    import re
    import shutil

    folder = (
        Path.home()
        / "Library/Mobile Documents/iCloud~com~openplanetsoftware~just-press-record/Documents"
    )
    candidates = []
    for path in recordings(folder):
        try:
            candidates.append(recording_date(path))
        except ValueError:
            pass
    if not candidates:
        raise ValueError("jpr_no_recording_found")
    since = cfg.jpr_since if cfg.input_mode == "jpr" else max(candidates).isoformat()
    original = config_path.read_text()
    updated, count = re.subn(
        r"(?m)^inbox\s*=.*$", "inbox = " + json.dumps(str(folder)), original
    )
    if count != 1:
        raise ValueError("inbox_setting_ambiguous")
    if updated.count("[processing]") != 1:
        raise ValueError("processing_setting_ambiguous")
    for key in ["input_mode", "jpr_since"]:
        updated = re.sub(r"(?m)^" + key + r"\s*=.*\n?", "", updated)
    updated = updated.replace(
        "[processing]",
        '[processing]\ninput_mode = "jpr"\njpr_since = ' + json.dumps(since),
        1,
    )
    temporary = config_path.with_suffix(".jpr-partial")
    temporary.write_text(updated)
    # Validate the entire TOML and constructor before replacing the live config.
    try:
        tomllib.loads(temporary.read_text())
        backup = config_path.with_name("config.before-jpr.toml")
        if not backup.exists():
            shutil.copy2(config_path, backup)
        os.replace(temporary, config_path)
    finally:
        temporary.unlink(missing_ok=True)
    print("監視先: " + str(folder))
    print("取り込み開始日時: " + since + "（これより古い録音は除外）")
