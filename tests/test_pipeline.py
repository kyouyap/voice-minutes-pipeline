import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from voice_minutes.pipeline import Config, Pipeline, Retryable, Uncertain
from voice_minutes.integrations import page_payload, validate_summary, codex_command


def summary():
    return dict(
        title="テスト会話",
        overview="自動化の確認",
        category="アイデア",
        participants=[],
        topics=["ローカルで処理する"],
        decisions=[],
        todos=[],
        open_questions=[],
        ideas=[],
        uncertainties=[],
    )


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = Config(
            self.root / "inbox",
            self.root / "data",
            self.root / "logs",
            settle_seconds=1,
            cloud_enabled=True,
        )
        self.cfg.inbox.mkdir()
        self.asr = Mock(return_value={"text": "テスト会話", "segments": []})
        self.llm = Mock(return_value=summary())
        self.notion = Mock()
        self.notion.find.return_value = None
        self.notion.create.return_value = {
            "id": "page-1",
            "url": "https://example.test/1",
        }
        self.p = Pipeline(self.cfg, self.asr, self.llm, self.notion)

    def tearDown(self):
        self.p.state.close()
        self.tmp.cleanup()

    def source(self, name="test.wav", data=b"audio", private=False, marker=True):
        folder = self.cfg.inbox / "local-only" if private else self.cfg.inbox
        folder.mkdir(exist_ok=True)
        f = folder / name
        f.write_bytes(data)
        if marker:
            f.with_suffix(f.suffix + ".ready.json").write_text(
                json.dumps(
                    {
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "recorded_at": "2026-10-23T19:00:00+09:00",
                    }
                )
            )
        return f

    def ingest(self):
        self.p.scan(now=100)
        self.p.scan(now=102)

    def test_complete_and_duplicate_bytes_only_publish_once(self):
        self.source()
        self.ingest()
        self.p.tick(now=103)
        self.source("renamed.wav")
        self.ingest()
        self.p.tick(now=104)
        self.assertEqual(len(self.p.state.rows()), 1)
        self.assertEqual(self.p.state.rows()[0]["stage"], "done")
        self.asr.assert_called_once()
        self.llm.assert_called_once()
        self.notion.create.assert_called_once()

    def test_audio_state_can_move_with_the_data_directory(self):
        self.source()
        self.ingest()
        row = self.p.state.rows()[0]
        self.assertFalse(Path(row["audio"]).is_absolute())
        self.p.tick(now=103)
        self.assertEqual(self.asr.call_args.args[0].parent, self.cfg.data / "audio")

    def test_syncing_file_and_missing_marker_are_not_admitted(self):
        f = self.source(marker=False)
        self.ingest()
        self.assertEqual(self.p.state.rows(), [])
        self.source(data=b"complete")
        f.write_bytes(b"partial")
        self.ingest()
        self.assertEqual(self.p.state.rows(), [])

    def test_local_only_never_leaves_mac_even_if_normal_duplicate_arrives(self):
        self.source(private=True)
        self.ingest()
        self.p.tick(now=103)
        self.source()
        self.ingest()
        self.p.tick(now=104)
        self.assertEqual(self.p.state.rows()[0]["stage"], "local_done")
        self.asr.assert_called_once()
        self.llm.assert_not_called()
        self.notion.create.assert_not_called()

    def test_disabled_cloud_retains_transcript_until_enabled(self):
        self.cfg.cloud_enabled = False
        self.source()
        self.ingest()
        self.p.tick(now=103)
        self.assertEqual(self.p.state.rows()[0]["stage"], "transcribed")
        self.llm.assert_not_called()
        self.cfg.cloud_enabled = True
        self.p.tick(now=104)
        self.assertEqual(self.p.state.rows()[0]["stage"], "done")

    def test_llm_failure_resumes_without_retranscribing(self):
        self.llm.side_effect = [Retryable("codex_exit"), summary()]
        self.source()
        self.ingest()
        self.p.tick(now=103)
        row = self.p.state.rows()[0]
        self.assertEqual(row["stage"], "transcribed")
        self.p.tick(now=row["next_attempt"] + 1)
        self.asr.assert_called_once()
        self.assertEqual(self.llm.call_count, 2)
        self.assertEqual(self.p.state.rows()[0]["stage"], "done")

    def test_timeout_then_reconcile_does_not_post_twice(self):
        self.notion.create.side_effect = Uncertain("notion_timeout")
        self.source()
        self.ingest()
        self.p.tick(now=103)
        row = self.p.state.rows()[0]
        self.assertEqual(row["stage"], "publishing")
        self.notion.find.return_value = {
            "id": "page-1",
            "url": "https://example.test/1",
        }
        self.p.tick(now=row["next_attempt"] + 1)
        self.assertEqual(self.p.state.rows()[0]["stage"], "done")
        self.notion.create.assert_called_once()

    def test_uncertain_write_never_blindly_recreates(self):
        self.notion.create.side_effect = Uncertain("notion_timeout")
        self.source()
        self.ingest()
        self.p.tick(now=103)
        for _ in range(3):
            self.p.tick(now=self.p.state.rows()[0]["next_attempt"] + 1)
        self.notion.create.assert_called_once()
        self.assertEqual(self.p.state.rows()[0]["stage"], "publishing")

    def test_restart_preserves_completed_asr(self):
        self.llm.side_effect = Retryable("codex_exit")
        self.source()
        self.ingest()
        self.p.tick(now=103)
        self.p.state.close()
        self.llm.side_effect = None
        self.p = Pipeline(self.cfg, self.asr, self.llm, self.notion)
        self.p.tick(now=self.p.state.rows()[0]["next_attempt"] + 1)
        self.asr.assert_called_once()
        self.assertEqual(self.p.state.rows()[0]["stage"], "done")

    def test_notion_rate_limit_returns_to_summarized_stage(self):
        self.notion.create.side_effect = Retryable("notion_rate_limit", delay=600)
        self.source()
        self.ingest()
        self.p.tick(now=103)
        row = self.p.state.rows()[0]
        self.assertEqual(row["stage"], "summarized")
        self.assertGreaterEqual(row["next_attempt"], 703)

    def test_malformed_marker_does_not_stop_other_ingestion(self):
        f = self.source("bad.wav")
        f.with_suffix(".wav.ready.json").write_text("[]")
        self.source("valid.wav", data=b"valid")
        self.ingest()
        self.assertEqual(len(self.p.state.rows()), 1)

    def test_private_intent_holds_normal_copy_while_private_is_settling(self):
        self.source()
        self.p.scan(now=100)
        self.source(private=True)
        self.p.scan(now=102)
        self.p.tick(now=103)
        self.llm.assert_not_called()
        self.notion.create.assert_not_called()

    def test_private_marker_before_audio_prevents_normal_copy_upload(self):
        self.source()
        private = self.source(private=True)
        private.unlink()
        self.ingest()
        self.p.tick(now=103)
        self.llm.assert_not_called()
        self.notion.create.assert_not_called()

    def test_private_intent_arriving_during_asr_prevents_cloud_upload(self):
        self.source()
        self.ingest()

        def asr(_):
            self.source(private=True)
            return {"text": "私的な会話", "segments": []}

        self.asr.side_effect = asr
        self.p.tick(now=103)
        self.llm.assert_not_called()
        self.notion.create.assert_not_called()


class BoundaryTests(unittest.TestCase):
    def test_invalid_summary_rejected(self):
        with self.assertRaises(Exception):
            validate_summary({"title": "incomplete"})

    def test_page_contains_only_summary_and_correct_data_source(self):
        body = page_payload(
            "source-1", "hash-1", "2026-10-23T19:00:00+09:00", summary()
        )
        self.assertEqual(
            body["parent"], {"type": "data_source_id", "data_source_id": "source-1"}
        )
        self.assertEqual(
            body["properties"]["処理ID"]["rich_text"][0]["text"]["content"], "hash-1"
        )
        self.assertLessEqual(len(body["children"]), 100)
        self.assertNotIn("transcript", json.dumps(body))

    def test_codex_has_no_shell_and_no_approval_bypass(self):
        cmd = codex_command(
            "codex", Path("/tmp/schema.json"), Path("/tmp/out.json"), Path("/tmp/work")
        )
        self.assertIn("read-only", cmd)
        self.assertIn("features.shell_tool=false", cmd)
        self.assertIn("--ephemeral", cmd)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", cmd)
        for name in [
            "apps",
            "plugins",
            "view_image",
            "image_generation",
            "computer_use",
            "browser_use",
            "hooks",
            "memories",
            "code_mode_host",
        ]:
            self.assertIn("features." + name + "=false", cmd)
        self.assertIn("features.skip_host_skill_discovery=true", cmd)
        self.assertIn("--strict-config", cmd)


if __name__ == "__main__":
    unittest.main()
