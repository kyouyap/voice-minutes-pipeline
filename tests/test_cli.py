import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
from unittest.mock import patch

from voice_minutes.cli import check, main
from voice_minutes.pipeline import Config, State


class HealthcheckTests(unittest.TestCase):
    def test_selected_large_model_is_checked_without_requiring_medium(self):
        for installed in (True, False):
            with (
                self.subTest(installed=installed),
                tempfile.TemporaryDirectory() as temp,
            ):
                root = Path(temp)
                models = root / "models"
                models.mkdir()
                (root / "minutes-config.toml").write_text(
                    '[transcription]\nmodel = "large-v3"\nmodel_path = '
                    + json.dumps(str(models))
                )
                name = "ggml-large-v3.bin" if installed else "ggml-medium.bin"
                with (models / name).open("wb") as file:
                    file.truncate(3_095_033_483 if installed else 1_533_763_059)
                cfg = Config(
                    root,
                    root,
                    root,
                    minutes_config_text=(root / "minutes-config.toml").read_text(),
                )
                with (
                    patch(
                        "voice_minutes.clients.maintenance.shutil.which",
                        return_value="binary",
                    ),
                    patch(
                        "voice_minutes.clients.maintenance.subprocess.run",
                        return_value=subprocess.CompletedProcess([], 0, "ChatGPT", ""),
                    ),
                    patch(
                        "voice_minutes.clients.maintenance.NotionClient.token",
                        return_value="test-token",
                    ),
                ):
                    self.assertEqual(
                        check(cfg).get("speech_model_installed"), installed
                    )


class StatusTests(unittest.TestCase):
    def config(self, root):
        config = root / "config.toml"
        config.write_text(
            "[paths]\ninbox = "
            + json.dumps(str(root / "inbox"))
            + "\ndata = "
            + json.dumps(str(root / "data"))
            + "\nlogs = "
            + json.dumps(str(root / "logs"))
            + "\n"
        )
        return config

    def test_status_reads_existing_state_without_changing_permissions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = self.config(root)
            state = State(root / "data/state.sqlite3")
            state.db.execute("INSERT INTO meta VALUES ('heartbeat','123')")
            state.db.commit()
            state.close()
            output = io.StringIO()
            with (
                patch(
                    "voice_minutes.clients.sqlite.os.chmod",
                    side_effect=PermissionError("read-only observer"),
                ),
                contextlib.redirect_stdout(output),
            ):
                code = main(["--config", str(config), "status"])
            self.assertEqual(code, 0)
            self.assertEqual(
                json.loads(output.getvalue())["heartbeat"], {"heartbeat": "123"}
            )

    def test_status_does_not_initialize_a_missing_data_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = self.config(root)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--config", str(config), "status"]), 0)
            self.assertFalse((root / "data").exists())


def test_normal_installer_preserves_existing_runtime_sentinels(tmp_path, monkeypatch):
    """Given 設定済み環境 / When 通常installerを代替processで実行 / Then 選択値と認証を保持する。"""
    from scripts import install

    home = tmp_path / "home"
    data = home / "Library/Application Support/voice-minutes-pipeline"
    data.mkdir(parents=True)
    sentinels = {
        data
        / "config.toml": b'[notion]\ndata_source_id="selected-source"\ndatabase_id="selected-database"\n',
        data
        / "minutes-config.toml": b'[transcription]\nmodel="large-v3"\nmodel_path="selected-models"\n',
        data / "minutes/models/ggml-large-v3.bin": b"selected non-medium model",
        data / "minutes/models/custom.onnx": b"selected native model",
        data / "codex/auth.json": b'{"auth_mode":"chatgpt","sentinel":"dedicated"}',
        home / ".codex/auth.json": b'{"auth_mode":"chatgpt","sentinel":"global"}',
    }
    for path, value in sentinels.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
    (home / "Library/Mobile Documents/com~apple~CloudDocs").mkdir(parents=True)
    calls = []

    def fake_run(command, **kwargs):
        """実導入・download・サービス操作を代替し、呼出契約を記録する。"""
        calls.append((command, kwargs))
        assert command[0] != "/bin/launchctl"
        return subprocess.CompletedProcess(
            command, 0, "--content-type" if "--help" in command else "synthetic version", ""
        )

    monkeypatch.setattr(install.Path, "home", lambda: home)
    monkeypatch.setattr(
        install.sys, "argv", ["install.py", "--install-deps", "--no-start"]
    )
    monkeypatch.setattr(install.sys, "platform", "darwin")
    monkeypatch.setattr(install.shutil, "which", lambda name: "/synthetic/" + name)
    monkeypatch.setattr(install.subprocess, "run", fake_run)
    install.main()
    assert all(path.read_bytes() == value for path, value in sentinels.items())
    setup = [(command, kwargs) for command, kwargs in calls if "setup" in command]
    assert len(setup) == 1
    assert setup[0][0][1:] == ["setup", "--model", "medium", "--download-only"]
    assert setup[0][1]["env"]["MINUTES_CONFIG_PATH"] == str(
        data / "minutes-config.toml"
    )
    assert setup[0][1]["env"]["MINUTES_DATA_DIR"] == str(data / "minutes")


def test_backup_cli_acquires_worker_lock_once(tmp_path, capsys):
    """Given 停止済みworker / When backup CLI / Then 二重lockせずsnapshotを保存する。"""
    binary = tmp_path / "minutes"
    binary.write_bytes(b"synthetic binary")
    binary.chmod(0o700)
    config = tmp_path / "config.toml"
    config.write_text(
        "[paths]\ninbox="
        + json.dumps(str(tmp_path / "inbox"))
        + "\ndata="
        + json.dumps(str(tmp_path / "data"))
        + "\nlogs="
        + json.dumps(str(tmp_path / "logs"))
        + "\n[processing]\nminutes_bin="
        + json.dumps(str(binary))
        + "\n"
    )
    state = State(tmp_path / "data/state.sqlite3")
    state.close()
    destination = tmp_path / "backup"
    assert main(["--config", str(config), "backup", str(destination)]) == 0
    assert (destination / "state.sqlite3").is_file()
    assert str(destination) in capsys.readouterr().out
