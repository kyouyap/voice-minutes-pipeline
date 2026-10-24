import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from voice_minutes.cli import main
from voice_minutes.pipeline import State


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
                    "voice_minutes.pipeline.os.chmod",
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
