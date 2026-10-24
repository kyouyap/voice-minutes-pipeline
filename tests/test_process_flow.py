"""Contract E2E: real WAV/ffprobe/processes/SQLite; ASR, LLM and HTTP are explicit fakes."""

import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
import wave

from voice_minutes.integrations import LocalASR, CodexSummarizer, NotionClient
from voice_minutes.pipeline import Config, Pipeline
from test_pipeline import summary


class ProcessFlowTests(unittest.TestCase):
    def test_real_process_boundaries_and_restart_publish_once(self):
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
                f"#!{sys.executable}\nimport sys,json,pathlib\nassert 'features.shell_tool=false' in sys.argv\nassert '契約テスト' in sys.stdin.read()\npathlib.Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text({json.dumps(summary(), ensure_ascii=False)!r})\n"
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
                data_source_id="fake-ds",
            )
            pages = []

            def opener(req, timeout):
                if req.full_url.endswith("/query"):
                    result = {"results": pages}
                else:
                    body = json.loads(req.data)
                    self.assertEqual(
                        body["properties"]["処理ID"]["rich_text"][0]["text"]["content"],
                        digest,
                    )
                    self.assertNotIn("契約テスト", json.dumps(body, ensure_ascii=False))
                    pages.append(
                        {"id": "fake-page", "url": "https://example.test/fake"}
                    )
                    result = pages[-1]
                return io.BytesIO(json.dumps(result).encode())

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
            self.assertEqual(len(pages), 1)
            p.state.close()
            with sqlite3.connect(cfg.data / "state.sqlite3") as db:
                self.assertEqual(
                    db.execute("PRAGMA integrity_check").fetchone()[0], "ok"
                )


if __name__ == "__main__":
    unittest.main()
