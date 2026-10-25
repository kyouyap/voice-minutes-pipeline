"""Rejecting changed evidence must happen before a child or voice DB is opened."""

import hashlib
import json
import tempfile
import unittest
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

try:
    from voice_minutes.minutes_bridge import MinutesBridge
    from voice_minutes.memory_types import AnalysisRef, AudioEvidence, SourceRef
except ImportError:
    MinutesBridge = None


class MinutesBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        (self.data / "audio").mkdir()
        self.audio = self.data / "audio" / "sample.wav"
        self.audio.write_bytes(b"original audio")
        self.audio_hash = hashlib.sha256(b"original audio").hexdigest()
        self.cfg = SimpleNamespace(
            data=self.data,
            minutes_bridge_bin="/no/bridge",
            ffmpeg_bin="ffmpeg",
            minutes_diarization_model="community-1",
        )

    def bridge(self):
        self.assertIsNotNone(MinutesBridge, "Minutes bridge is not implemented")
        return MinutesBridge(self.cfg)

    def test_rejects_changed_audio_hash_and_outside_root(self):
        bridge = self.bridge()
        self.audio.write_bytes(b"changed audio")
        with self.assertRaisesRegex(ValueError, "audio_hash"):
            bridge.analyze(self.audio, recording_id=self.audio_hash, scope="normal")
        outside = self.data / "outside.wav"
        outside.write_bytes(b"original audio")
        with self.assertRaisesRegex(ValueError, "outside"):
            bridge.analyze(outside, recording_id=self.audio_hash, scope="normal")
        self.assertFalse((self.data / "memory").exists())

    def test_enroll_rejects_changed_analysis_before_voice_write(self):
        bridge = self.bridge()
        root = self.data / "memory" / "normal"
        root.mkdir(parents=True)
        artifact = root / "analysis.json"
        artifact.write_text(
            json.dumps({"audio_hash": self.audio_hash, "model_id": "model-a"})
        )
        ref = AnalysisRef(self.audio_hash, "stale-hash", "model-a", "analysis.json")
        evidence = AudioEvidence(ref, "track-a", ((0.0, 15.0),))
        with self.assertRaisesRegex(ValueError, "analysis_hash"):
            bridge.enroll(
                "person-a",
                "確認した人",
                SourceRef(self.audio_hash, "asr-a", ("s1",)),
                evidence,
                feedback_id="answer-v1",
                scope="normal",
            )
        self.assertFalse((root / "voices.db").exists())

    def test_scope_and_symlink_cannot_escape_private_root(self):
        bridge = self.bridge()
        with self.assertRaises(ValueError):
            bridge.analyze(self.audio, recording_id=self.audio_hash, scope="../normal")
        outside = self.data / "external"
        outside.mkdir()
        (self.data / "memory").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink|outside"):
            bridge.analyze(self.audio, recording_id=self.audio_hash, scope="local")
        self.assertEqual(list(outside.iterdir()), [])

    def test_service_stop_cancels_a_running_bridge_process(self):
        from voice_minutes import integrations

        program = self.data / "bridge"
        program.write_text(
            f"#!{sys.executable}\nimport time\ntime.sleep(4)\nprint('{{\"ok\":true}}')\n"
        )
        program.chmod(0o700)
        self.cfg.minutes_bridge_bin = str(program)
        errors = []

        def task():
            try:
                self.bridge()._request("normal", op="test")
            except Exception as error:
                errors.append(error)

        thread = threading.Thread(target=task, daemon=True)
        thread.start()
        deadline = time.monotonic() + 0.5
        while integrations.ACTIVE_CHILD is None and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            integrations.cancel_active_child()
            thread.join(timeout=0.5)
            self.assertFalse(
                thread.is_alive(),
                "bridge does not participate in graceful service cancellation",
            )
            self.assertTrue(errors)
        finally:
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
