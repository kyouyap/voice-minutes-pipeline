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
                cfg = Config(root, root, root)
                with (
                    patch("voice_minutes.cli.shutil.which", return_value="binary"),
                    patch(
                        "voice_minutes.cli.subprocess.run",
                        return_value=subprocess.CompletedProcess([], 0, "ChatGPT", ""),
                    ),
                    patch(
                        "voice_minutes.cli.NotionClient.token",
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

    def test_memory_seed_queues_existing_asr_while_the_worker_owns_the_heavy_lock(self):
        from voice_minutes.cli import WorkerLock

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = self.config(root)
            data = root / "data"
            state = State(data / "state.sqlite3")
            state.db.execute(
                "INSERT INTO jobs(id,stage,recorded_at,audio,visibility) VALUES('recording-a','done','2026-10-25','a.wav','normal')"
            )
            state.db.commit()
            state.close()
            (data / "transcripts").mkdir()
            (data / "transcripts/recording-a.json").write_text('{"text":"発言"}')
            with WorkerLock(data), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(
                    main(["--config", str(config), "memory", "seed", "recording-a"]), 0
                )
            self.assertEqual(json.loads(output.getvalue())["queued"], 1)
            state = State(data / "state.sqlite3")
            self.addCleanup(state.close)
            from voice_minutes.memory_store import MemoryStore

            self.assertEqual(
                MemoryStore(state.db, scope="normal").mapping("seed", "recording-a")[
                    "state"
                ],
                "queued",
            )
