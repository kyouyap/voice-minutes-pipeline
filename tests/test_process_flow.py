"""Contract E2E: real WAV/ffprobe/processes/SQLite; ASR, LLM and HTTP are explicit fakes."""

import hashlib
from contextlib import closing
import inspect
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch

from voice_minutes.integrations import LocalASR, CodexSummarizer, NotionClient
from voice_minutes.pipeline import Config, Pipeline
from test_records import fake_generation, part_for
from test_publishing import FakeNotion


class ProcessFlowTests(unittest.TestCase):
    @patch("voice_minutes.integrations.time.sleep", return_value=None)
    def test_real_process_boundaries_and_restart_publish_once(self, _sleep):
        import shutil

        if not shutil.which("ffprobe"):
            self.skipTest("ffprobe unavailable")
        with tempfile.TemporaryDirectory(prefix="vmp space 日本語 ") as temp:
            root = Path(temp)
            inbox = root / "inbox"
            inbox.mkdir()
            audio = inbox / "record.wav"
            with wave.open(str(audio), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                f.writeframes(b"\0\0" * 16000)
            digest = hashlib.sha256(audio.read_bytes()).hexdigest()
            audio.with_suffix(".wav.ready.json").write_text(
                json.dumps(
                    {"sha256": digest, "recorded_at": "2026-10-23T20:00:00+09:00"}
                )
            )
            minutes = root / "fake minutes"
            minutes.write_text(
                f"#!{sys.executable}\nimport json,sys\nassert sys.argv[1]=='transcribe'\nprint(json.dumps({{'data':{{'text':'契約テスト。','segments':[]}}}}))\n"
            )
            codex = root / "fake codex"
            codex.write_text(
                f"#!{sys.executable}\nimport sys,json,pathlib\n"
                + inspect.getsource(part_for)
                + "\n"
                + inspect.getsource(fake_generation)
                + "\nassert 'features.shell_tool=false' in sys.argv\n"
                + "data=json.loads(sys.stdin.read().split('--- DATA (JSON) ---\\n',1)[1])\n"
                + "pathlib.Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text(json.dumps(fake_generation(data),ensure_ascii=False))\n"
            )
            minutes.chmod(0o700)
            codex.chmod(0o700)
            cfg = Config(
                inbox,
                root / "data",
                root / "logs",
                settle_seconds=1,
                cloud_enabled=True,
                minutes_bin=str(minutes),
                codex_bin=str(codex),
                # This executable is a tiny ASR fixture; real host pressure is covered separately.
                resource_guard_enabled=False,
                data_source_id="fake-ds",
            )
            fake = FakeNotion()

            def opener(req, timeout):
                if req.get_method() == "POST" and req.full_url.endswith("/pages"):
                    body = json.loads(req.data)
                    self.assertEqual(
                        body["properties"]["処理ID"]["rich_text"][0]["text"]["content"],
                        digest,
                    )
                    self.assertNotIn("契約テスト", json.dumps(body, ensure_ascii=False))
                return fake(req, timeout)

            def pipeline():
                return Pipeline(
                    cfg,
                    LocalASR(cfg),
                    CodexSummarizer(cfg),
                    NotionClient(cfg, "fake-token", opener),
                )

            p = pipeline()
            p.scan(now=1)
            p.scan(now=3)
            p.tick(now=4)
            self.assertEqual(p.state.rows()[0]["stage"], "done")
            p.state.close()
            p = pipeline()
            p.scan(now=5)
            p.tick(now=6)
            self.assertEqual(len(fake.pages), 1)
            body = "\n".join(fake.text(fake.pages[0]["id"]))
            self.assertEqual(body.count("契約テスト。"), 1)
            self.assertNotIn("S000001", body)
            self.assertNotIn("記録を整理中", body)
            p.state.close()
            with closing(sqlite3.connect(cfg.data / "state.sqlite3")) as db:
                self.assertEqual(
                    db.execute("PRAGMA integrity_check").fetchone()[0], "ok"
                )


if __name__ == "__main__":
    unittest.main()
