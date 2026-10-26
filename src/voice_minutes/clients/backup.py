"""原音と新旧成果物を復旧用の私有ディレクトリへ退避する。"""

from contextlib import closing
import hashlib
from importlib.resources import files
from pathlib import Path
import shutil
import sqlite3
import tomllib

from ..models.settings import ConfigValues
from .files import save_json


def _snapshot_database(source: Path, destination: Path) -> None:
    """読取専用接続からsidecar不要の整合したSQLite snapshotを作る。"""
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as origin,
        closing(sqlite3.connect(destination)) as target,
    ):
        origin.backup(target)
        # 元DBのWAL設定は保持し、静的な退避先だけ単独で読める形式にする。
        target.execute("PRAGMA journal_mode=DELETE")
    destination.chmod(0o600)


def _sha256(path: Path) -> str:
    """大きな原音をメモリへ一括展開せず照合値を取得する。"""
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def create_backup(cfg: ConfigValues, destination: Path, config_path: Path) -> Path:
    """停止中のworkerの成果物・設定・実行binaryを保全する。

    Args:
        cfg: 起動時に確定した設定。
        destination: 未作成でdataの外側にある退避先。
        config_path: 元のVMP設定ファイル。

    Returns:
        作成した退避先。参照先は書き換えず、元のdata位置をmanifestへ記録する。

    Raises:
        ValueError: 退避先がdata内、または保存対象がsymlinkの場合。
        OSError: 読み取りや保存が失敗した場合。
    """
    data = cfg.data.resolve()
    dest = destination.expanduser().resolve()
    if dest == data or data in dest.parents:
        raise ValueError("backup_must_be_outside_data")
    excluded = {data / "minutes/models"}
    native = tomllib.loads(cfg.minutes_config_text)
    for section in ("transcription", "diarization"):
        selection = native.get(section, {})
        model_path = (
            selection.get("model_path") if isinstance(selection, dict) else None
        )
        if isinstance(model_path, str):
            if model_path.startswith("~/"):
                model_path = cfg.parent_environment.get("HOME", "~") + model_path[1:]
            folder = Path(model_path)
            if not folder.is_absolute():
                folder = data / "codex/work" / folder
            excluded.add(folder.resolve())
    dest.mkdir(parents=True, exist_ok=False, mode=0o700)
    for name in (
        "audio",
        "transcripts",
        "summaries",
        "minutes_artifacts",
        "meetings",
        "minutes",
        "minutes-config.toml",
        "runtime-versions.json",
        "codex/work/.minutes/templates",
    ):
        source = data / name
        if not source.exists():
            continue
        candidates = [source, *source.rglob("*")] if source.is_dir() else [source]
        for path in candidates:
            relative = path.relative_to(data)
            if any(path == folder or folder in path.parents for folder in excluded):
                continue
            if "models" in relative.parts or path.name in {
                "auth.json",
                "auth.json.lock",
            }:
                continue
            if path.is_symlink():
                raise ValueError("backup_symlink")
            target = dest / relative
            if path.is_dir():
                target.mkdir(parents=True, exist_ok=True, mode=0o700)
            elif path.suffix in {".sqlite3", ".sqlite", ".db"}:
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                _snapshot_database(path, target)
            elif not path.name.endswith(("-wal", "-shm", "-journal")):
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                shutil.copy2(path, target)
    if (data / "state.sqlite3").is_file():
        _snapshot_database(data / "state.sqlite3", dest / "state.sqlite3")
    shutil.copy2(config_path, dest / "config.toml")
    binary_name = shutil.which(
        cfg.minutes_bin, path=cfg.parent_environment.get("PATH", "")
    )
    if binary_name:
        binary = Path(binary_name).resolve()
        runtime = dest / "runtime"
        runtime.mkdir(mode=0o700)
        for name in (
            binary.name,
            "build.json",
            "archive.sha256",
            "libminutes_sherpa.dylib",
            "libsherpa-onnx-c-api.dylib",
            "libonnxruntime.dylib",
        ):
            source = binary.parent / name
            if source.is_file():
                shutil.copy2(source, runtime / name)
    else:
        raise FileNotFoundError("backup_minutes_binary_missing")
    templates = dest / "templates"
    templates.mkdir(mode=0o700)
    (templates / "meeting-record.md").write_text(
        files("voice_minutes")
        .joinpath("templates/minutes/meeting-record.md")
        .read_text()
    )
    hashes = {
        str(path.relative_to(dest)): _sha256(path)
        for path in sorted(dest.rglob("*"))
        if path.is_file()
    }
    save_json(
        dest / "backup-manifest.json",
        {
            "source_data": str(data),
            "source_config": str(config_path.resolve()),
            "source_binary": str(binary),
            "sha256": hashes,
        },
    )
    return dest
