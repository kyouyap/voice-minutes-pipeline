"""架空成果物の退避・復元と読取専用確認を検証する。"""

from contextlib import closing
import hashlib
import json
import shutil
import sqlite3

import pytest

from voice_minutes.clients.sqlite import State
from voice_minutes.models.settings import ConfigValues
from voice_minutes.services.maintenance import Maintenance


def digest(path):
    """ファイルの比較用SHA-256を返す。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("native_journal_mode", ["delete", "wal"])
def test_backup_restores_native_and_legacy_artifacts(tmp_path, native_journal_mode):
    """Given 新旧の架空成果物 / When 別領域へ復元 / Then 全参照と内容を保持する。"""
    data = tmp_path / "data"
    data.mkdir()
    cfg = ConfigValues(tmp_path / "inbox", data, tmp_path / "logs")
    config = tmp_path / "settings.toml"
    config.write_text('[notion]\ndata_source_id="sentinel"\n')
    binary = tmp_path / "tools/minutes"
    binary.parent.mkdir()
    binary.write_bytes(b"synthetic executable")
    binary.chmod(0o700)
    cfg.minutes_bin = str(binary)
    (binary.parent / "build.json").write_text('{"patch_digest":"synthetic"}')
    artifacts = {
        "audio/legacy.wav": b"original audio",
        "transcripts/legacy.json": b'{"text":"synthetic"}',
        "summaries/legacy.json": b'{"summary":"synthetic"}',
        "summaries/legacy.publish.json": b'{"page_id":"existing-page"}',
        "minutes_artifacts/native.minutes.json": json.dumps(
            {"path": str(data / "meetings/native.md")}
        ).encode(),
        "meetings/native.md": b"# synthetic native",
        "minutes-config.toml": b'[transcription]\nmodel="selected"',
        "minutes/config.toml": b'[summarization]\nengine="agent"',
        "codex/work/.minutes/templates/meeting-record.md": b"synthetic template",
        "minutes/private/native-sidecar.json": b'{"native":"state"}',
    }
    for name, value in artifacts.items():
        path = data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
    for name in ("codex/auth.json", "minutes/models/selected.bin"):
        path = data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"excluded sentinel")
    state = State(data / "state.sqlite3")
    state.register("legacy", "legacy.wav", "2026-10-24T12:00:00+09:00")
    state.db.execute(
        "INSERT INTO meta VALUES ('native_reference', ?)",
        (str(data / "meetings/native.md"),),
    )
    state.db.commit()
    assert state.db.execute("PRAGMA journal_mode").fetchall()[0][0] == "wal"
    logical_contents = {"state.sqlite3": list(state.db.iterdump())}
    state.close()
    with closing(sqlite3.connect(data / "minutes/private/native.sqlite3")) as native:
        journal_mode = native.execute(
            f"PRAGMA journal_mode={native_journal_mode}"
        ).fetchall()
        assert journal_mode == [(native_journal_mode,)]
        native.execute("CREATE TABLE artifacts(path TEXT)")
        native.execute(
            "INSERT INTO artifacts VALUES (?)", (str(data / "meetings/native.md"),)
        )
        native.commit()
        logical_contents["minutes/private/native.sqlite3"] = list(native.iterdump())
    database_names = ("state.sqlite3", "minutes/private/native.sqlite3")
    before = {
        path: (digest(path), path.stat().st_mode, path.stat().st_mtime_ns)
        for path in data.rglob("*")
        # SQLite自身が更新する一時sidecarは、元DB・成果物の不変比較から除く。
        if path.is_file() and not path.name.endswith(("-wal", "-shm"))
    }
    archive = Maintenance(cfg).backup(tmp_path / "backup", config)
    restored = tmp_path / "restored"
    shutil.copytree(archive, restored)
    manifest = json.loads((archive / "backup-manifest.json").read_text())
    assert manifest["source_data"] == str(data.resolve())
    for name, expected in manifest["sha256"].items():
        assert digest(restored / name) == expected
    for name in artifacts:
        assert digest(restored / name) == digest(data / name)
    assert digest(restored / "config.toml") == digest(config)
    assert digest(restored / "runtime/minutes") == digest(binary)
    assert digest(restored / "runtime/build.json") == digest(
        binary.parent / "build.json"
    )
    assert (restored / "templates/meeting-record.md").is_file()
    assert not (restored / "codex/auth.json").exists()
    assert not (restored / "minutes/models").exists()
    for name in database_names:
        with closing(
            sqlite3.connect(f"file:{restored / name}?mode=ro", uri=True)
        ) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert list(db.iterdump()) == logical_contents[name]
            if name == "state.sqlite3":
                assert (
                    db.execute("SELECT audio FROM jobs WHERE id='legacy'").fetchone()[0]
                    == "legacy.wav"
                )
                assert db.execute(
                    "SELECT value FROM meta WHERE key='native_reference'"
                ).fetchone()[0] == str(data / "meetings/native.md")
            else:
                assert db.execute("SELECT path FROM artifacts").fetchone()[0] == str(
                    data / "meetings/native.md"
                )
    restored_db = restored / "state.sqlite3"
    restored_db.chmod(0o440)
    identity = (
        digest(restored_db),
        restored_db.stat().st_mode,
        restored_db.stat().st_mtime_ns,
    )
    status = Maintenance(ConfigValues(cfg.inbox, restored, cfg.logs)).status()
    assert [(job["id"], job["stage"]) for job in status["jobs"]] == [
        ("legacy", "queued")
    ]
    assert identity == (
        digest(restored_db),
        restored_db.stat().st_mode,
        restored_db.stat().st_mtime_ns,
    )
    assert before == {
        path: (digest(path), path.stat().st_mode, path.stat().st_mtime_ns)
        for path in before
    }
    for name in database_names:
        with closing(
            sqlite3.connect((data / name).as_uri() + "?mode=ro", uri=True)
        ) as db:
            expected_mode = "wal" if name == "state.sqlite3" else native_journal_mode
            assert db.execute("PRAGMA journal_mode").fetchone()[0] == expected_mode

    # 復元したDBは、workerが接続すると従来どおりWALへ戻る。
    restored_db.chmod(0o600)
    resumed = State(restored_db)
    assert resumed.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert resumed.rows()[0]["audio"] == "legacy.wav"
    resumed.close()


def test_backup_excludes_selected_custom_model_directory(tmp_path):
    """Given native内の独自モデル保存先 / When backup / Then 設定を残しモデルは除外する。"""
    data = tmp_path / "data"
    models = data / "minutes/selected-models"
    models.mkdir(parents=True)
    (models / "segmentation-3.0.onnx").write_bytes(b"excluded custom model")
    binary = tmp_path / "minutes"
    binary.write_bytes(b"synthetic")
    binary.chmod(0o700)
    text = "[diarization]\nmodel_path=" + json.dumps(str(models)) + "\n"
    config = tmp_path / "config.toml"
    config.write_text(text)
    cfg = ConfigValues(
        tmp_path / "inbox",
        data,
        tmp_path / "logs",
        minutes_bin=str(binary),
        minutes_config_text=text,
    )
    destination = Maintenance(cfg).backup(tmp_path / "backup", config)
    assert not (destination / "minutes/selected-models").exists()
