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
