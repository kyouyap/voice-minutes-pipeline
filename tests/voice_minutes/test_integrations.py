import io
import json
import os
import sys
import threading
import time
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

from voice_minutes.integrations import (
    NotionClient,
    run_private,
)
from voice_minutes.pipeline import Config, Retryable, Uncertain
from voice_minutes.components.notion_publishing import find_page
from voice_minutes.components.legacy_records import page_payload
from tests.voice_minutes.services.test_pipeline import summary


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = Config(
            root / "inbox", root / "data", root / "logs", data_source_id="ds-id"
        )
        self.cfg.data.mkdir()
        (self.cfg.data / "audio").mkdir()
        (self.cfg.data / "transcripts").mkdir()
        (self.cfg.data / "summaries").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_notion_contract_uses_data_source_and_2026_version(self):
        requests = []

        def opener(req, timeout):
            requests.append(req)
            return io.BytesIO(
                json.dumps(
                    {"results": []}
                    if req.full_url.endswith("/query")
                    else {"id": "new"}
                ).encode()
            )

        client = NotionClient(self.cfg, "fake-test-secret", opener)
        self.assertIsNone(find_page(client, "hash"))
        client.request(
            "POST",
            "pages",
            page_payload("ds-id", "hash", "2026-10-23T18:00:00+09:00", summary()),
            write=True,
        )
        self.assertTrue(requests[0].full_url.endswith("data_sources/ds-id/query"))
        self.assertEqual(requests[0].get_header("Notion-version"), "2026-03-11")
        self.assertEqual(
            json.loads(requests[1].data)["parent"]["data_source_id"], "ds-id"
        )

    def test_rate_limit_preserves_retry_after(self):
        error = urllib.error.HTTPError(
            "https://api.notion.com", 429, "throttled", {"Retry-After": "900"}, None
        )
        c = NotionClient(self.cfg, "fake", Mock(side_effect=error))
        with self.assertRaises(Retryable) as cm:
            find_page(c, "hash")
        self.assertEqual(cm.exception.delay, 900)

    def test_server_error_on_create_is_uncertain(self):
        error = urllib.error.HTTPError(
            "https://api.notion.com", 503, "unavailable", {}, None
        )
        c = NotionClient(self.cfg, "fake", Mock(side_effect=error))
        with self.assertRaises(Uncertain):
            c.request("POST", "pages", {}, write=True)

    def test_transport_failure_on_query_does_not_turn_into_missing_page(self):
        c = NotionClient(self.cfg, "fake", Mock(side_effect=TimeoutError()))
        with self.assertRaises(Retryable):
            find_page(c, "hash")

    @patch("voice_minutes.clients.processes.subprocess.Popen")
    def test_child_error_does_not_expose_raw_stderr(self, run):
        run.return_value = Mock(returncode=1, pid=99999999)
        run.return_value.communicate.return_value = ("conversation", "fake-secret")
        with self.assertRaises(Retryable) as cm:
            run_private(["false"], timeout=1)
        self.assertNotIn("fake-secret", str(cm.exception))
        self.assertNotIn("conversation", str(cm.exception))

    def test_timeout_kills_entire_child_process_group(self):
        with patch(
            "voice_minutes.clients.processes.os.killpg", wraps=os.killpg
        ) as kill:
            with self.assertRaises(Retryable):
                run_private(
                    [sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.05
                )
            kill.assert_called_once()

    def test_stop_cancels_the_active_child_group(self):
        from voice_minutes.clients import processes as integrations

        errors = []

        def task():
            try:
                run_private(
                    [sys.executable, "-c", "import time;time.sleep(10)"], timeout=12
                )
            except Retryable as e:
                errors.append(e)

        thread = threading.Thread(target=task, daemon=True)
        thread.start()
        deadline = time.monotonic() + 2
        while (
            getattr(integrations, "ACTIVE_CHILD", None) is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        integrations.cancel_active_child()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()


def test_legacy_and_new_exception_identity_is_preserved():
    """Given 旧入口と新公開例外、When 捕捉、Then 同じclassで判定できる。"""
    from voice_minutes.models import job
    from voice_minutes import pipeline

    assert pipeline.Retryable is job.Retryable
    assert pipeline.Uncertain is job.Uncertain
    assert pipeline.Permanent is job.Permanent
