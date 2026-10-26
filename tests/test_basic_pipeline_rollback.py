"""旧設定と未反映訂正を保持したまま基本処理だけが動くことを確認する。"""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock

from voice_minutes.pipeline import Config
from voice_minutes.services.recording_pipeline import RecordingPipeline
from voice_minutes.clients.sqlite import State
from voice_minutes.models.minutes import ArtifactRef
from voice_minutes.models.publication import PublishResult


class BasicPipelineRollbackTests(unittest.TestCase):
    def test_legacy_memory_settings_and_rows_remain_inert(self) -> None:
        """Given 旧設定・未反映訂正、When 基本処理、Then 訂正表を変更しない。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config_path = root / "config.toml"
            config_path.write_text(
                "[paths]\n"
                + "\n".join(
                    f"{name} = {json.dumps(str(root / name))}"
                    for name in ("inbox", "data", "logs")
                )
                + "\n[processing]\nsettle_seconds = 1\n"
                + "[privacy]\ncloud_enabled = true\n"
                + '[notion]\ndata_source_id = "synthetic-ds"\n'
                + "[memory]\nenabled = true\ncollect_enabled = true\n"
            )
            cfg = Config.load(config_path)
            cfg.inbox.mkdir()
            cfg.data.mkdir()
            tables = (
                "memory_outbox",
                "memory_revisions",
                "memory_questions",
                "memory_mappings",
            )
            with closing(sqlite3.connect(cfg.data / "state.sqlite3")) as db:
                db.executescript("""
                    CREATE TABLE memory_outbox(scope TEXT,id TEXT,kind TEXT,state TEXT,
                        payload TEXT,result TEXT,next_attempt REAL,attempts INTEGER);
                    CREATE TABLE memory_revisions(scope TEXT,id TEXT,recording_id TEXT,
                        state TEXT,data TEXT,result TEXT,next_attempt REAL);
                    CREATE TABLE memory_questions(scope TEXT,id TEXT,logical_key TEXT,
                        version TEXT,state TEXT,recording_id TEXT);
                    CREATE TABLE memory_mappings(scope TEXT,kind TEXT,local_key TEXT,data TEXT);
                    INSERT INTO memory_outbox VALUES('normal','outbox','apply','pending',
                        '{ "synthetic": "訂正" }','{}',0,2);
                    INSERT INTO memory_revisions VALUES('normal','revision','r','pending',
                        '{ "synthetic": "未反映" }','{}',0);
                    INSERT INTO memory_questions VALUES('normal','question','key','v1','open','r');
                    INSERT INTO memory_mappings VALUES('normal','pages','r','{"page_id":"synthetic"}');
                """)
                before = {
                    table: db.execute(f"SELECT * FROM {table}").fetchall()
                    for table in tables
                }
                schema_before = db.execute(
                    "SELECT name,sql FROM sqlite_master WHERE name LIKE 'memory_%' ORDER BY name"
                ).fetchall()
            source = cfg.inbox / "synthetic.wav"
            source.write_bytes(b"synthetic-audio")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            source.with_suffix(".wav.ready.json").write_text(
                json.dumps(
                    {
                        "sha256": digest,
                        "recorded_at": "2026-10-26T10:00:00+09:00",
                    }
                )
            )
            pipeline = RecordingPipeline(cfg)
            pipeline.processing = Mock()
            pipeline.processing.process.return_value = ArtifactRef(
                digest, root / "native.json", "minutes"
            )
            pipeline.publishing = Mock()
            pipeline.publishing.saved_artifact.return_value = None
            pipeline.publishing.publish.return_value = PublishResult(
                "complete", "page", "url"
            )
            pipeline.run_once(1)
            pipeline.run_once(3)
            state = State(cfg.data / "state.sqlite3")
            self.addCleanup(state.close)
            self.assertEqual(state.rows()[0]["stage"], "done")
            self.assertEqual(source.read_bytes(), b"synthetic-audio")
            for table in tables:
                after = [
                    tuple(row) for row in state.db.execute(f"SELECT * FROM {table}")
                ]
                self.assertEqual(after, before[table])
            schema_after = [
                tuple(row)
                for row in state.db.execute(
                    "SELECT name,sql FROM sqlite_master WHERE name LIKE 'memory_%' ORDER BY name"
                )
            ]
            self.assertEqual(schema_after, schema_before)
            self.assertFalse(
                any(name.startswith("voice_minutes.memory") for name in sys.modules)
            )
