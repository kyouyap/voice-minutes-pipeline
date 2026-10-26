import json
from datetime import datetime
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from voice_minutes.config.settings import Config
from voice_minutes.services.recording_pipeline import RecordingPipeline
from voice_minutes.clients.sqlite import State
from voice_minutes.jpr import configure


def atom(kind, payload=b"sample"):
    return struct.pack(">I4s", len(payload) + 8, kind) + payload


class JPRTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.cfg = Config(
            root / "inbox",
            root / "data",
            root / "logs",
            settle_seconds=1,
            input_mode="jpr",
            jpr_since=datetime(2026, 10, 24, 14, 3, 18).astimezone().isoformat(),
        )
        self.folder = self.cfg.inbox / "2026-10-24"
        self.folder.mkdir(parents=True)
        self.asr = Mock()
        self.pipeline = RecordingPipeline(self.cfg)
        self.state = State(self.cfg.data / "state.sqlite3")
        probe = patch("voice_minutes.clients.recordings.probe", return_value=2.0)
        probe.start()
        self.addCleanup(probe.stop)

    def tearDown(self):
        if hasattr(self, "pipeline"):
            self.state.close()
        self.temp.cleanup()

    def save(self, name="14-03-18.m4a", complete=True):
        p = self.folder / name
        p.write_bytes(
            atom(b"ftyp")
            + atom(b"moov")
            + atom(b"mdat")
            + (atom(b"JPR2", json.dumps({"test": True}).encode()) if complete else b"")
        )
        return p

    def scan(self):
        self.pipeline.run_once(now=100)
        self.pipeline.run_once(now=170)

    def test_nested_final_recording_needs_no_shortcut_marker(self):
        self.save()
        self.scan()
        self.assertEqual(len(self.state.rows()), 1)
        self.assertEqual(self.state.rows()[0]["recorded_at"], self.cfg.jpr_since)

    def test_in_progress_and_truncated_containers_are_not_admitted(self):
        self.save(complete=False)
        p = self.save("14-04-00.m4a")
        p.write_bytes(p.read_bytes()[:-2])
        self.scan()
        self.assertEqual(self.state.rows(), [])

    def test_older_recordings_and_symlinked_folders_are_excluded(self):
        self.save("14-00-00.m4a")
        outside = self.cfg.inbox.parent / "outside"
        outside.mkdir()
        (self.cfg.inbox / "2026-10-25").symlink_to(outside)
        self.scan()
        self.assertEqual(self.state.rows(), [])

    def test_edits_of_an_admitted_path_do_not_create_a_second_job(self):
        p = self.save()
        self.scan()
        p.write_bytes(p.read_bytes() + atom(b"free", b"changed metadata"))
        self.scan()
        self.assertEqual(len(self.state.rows()), 1)

    def test_switch_preserves_cloud_settings_and_cutoff_on_repeat(self):
        home = self.cfg.inbox.parent / "home"
        folder = (
            home
            / "Library/Mobile Documents/iCloud~com~openplanetsoftware~just-press-record/Documents"
        )
        (folder / "2026-10-24").mkdir(parents=True)
        (folder / "2026-10-24/14-03-18.m4a").write_bytes(b"fixture")
        config = self.cfg.inbox.parent / "config.toml"
        config.write_text(
            "[paths]\ninbox = "
            + json.dumps(str(self.cfg.inbox))
            + "\ndata = "
            + json.dumps(str(self.cfg.data))
            + "\nlogs = "
            + json.dumps(str(self.cfg.logs))
            + "\n[processing]\nsettle_seconds=30\n[privacy]\ncloud_enabled=true\n"
        )
        with patch("voice_minutes.clients.jpr.Path.home", return_value=home):
            configure(config, Config.load(config))
            first = Config.load(config)
            self.assertTrue(first.cloud_enabled)
            self.assertEqual(first.inbox, folder.resolve())
            self.assertEqual(first.input_mode, "jpr")
            (folder / "2026-10-24/15-00-00.m4a").write_bytes(b"new")
            configure(config, first)
            self.assertEqual(Config.load(config).jpr_since, first.jpr_since)
        self.assertTrue(config.with_name("config.before-jpr.toml").is_file())
