import copy
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from tests.voice_minutes.components.test_records import record_fixture
from voice_minutes.clients.notion import NotionClient as HTTPClient
from voice_minutes.components.notion_publishing import (
    find_page,
    publish_record,
    reset_missing_root,
)
from voice_minutes.pipeline import Config, Permanent, Retryable, Uncertain


class NotionClient(HTTPClient):
    """旧公開契約だけを試験するadapter。"""

    def find(self, job_id):
        return find_page(self, job_id)

    def create(self, job_id, recorded_at, summary):
        from voice_minutes.components.legacy_records import page_payload

        return self.request(
            "POST",
            "pages",
            page_payload(self.cfg.data_source_id, job_id, recorded_at, summary),
            write=True,
        )

    def publish(self, job_id, recorded_at, record, *, resume=False):
        return publish_record(self, job_id, recorded_at, record, resume=resume)

    def reset_missing(self, job_id):
        return reset_missing_root(self, job_id)


class FakeNotion:
    """Stateful REST boundary, including writes that save then lose their reply."""

    def __init__(self):
        self.pages, self.children, self.blocks, self.requests = [], {}, {}, []
        self.append_count = 0
        self.read_cursors = []
        self.fail_after_append = self.fail_before_append = self.fail_after_create = (
            False
        )
        self.rate_limit = False
        self.fail_before_create = False
        self.fail_before_finish = False

    def add(self, parent, blocks):
        created = []
        for value in blocks:
            node = copy.deepcopy(value)
            node_id = f"block-{len(self.blocks) + 1}"
            node.update(id=node_id, in_trash=False)
            self.blocks[node_id] = node
            self.children.setdefault(parent, []).append(node_id)
            self.children[node_id] = []
            created.append(self.read(node_id))
        return created

    def read(self, block_id):
        node = copy.deepcopy(self.blocks[block_id])
        node["has_children"] = bool(self.children[block_id])
        return node

    def __call__(self, req, timeout):
        parsed = urllib.parse.urlparse(req.full_url)
        path = parsed.path.removeprefix("/v1/")
        query = urllib.parse.parse_qs(parsed.query)
        body = json.loads(req.data) if req.data else None
        method = req.get_method()
        self.requests.append((method, path, body))
        if method == "POST" and path.endswith("/query"):
            job_id = body["filter"]["rich_text"]["equals"]
            result = {"results": [p for p in self.pages if p["job_id"] == job_id]}
        elif method == "POST" and path == "pages":
            if self.fail_before_create:
                self.fail_before_create = False
                raise TimeoutError()
            page = {
                "id": f"page-{len(self.pages) + 1}",
                "url": "https://example.test/page",
                "job_id": body["properties"]["処理ID"]["rich_text"][0]["text"][
                    "content"
                ],
            }
            page["properties"] = copy.deepcopy(body["properties"])
            self.pages.append(page)
            self.children[page["id"]] = []
            self.add(page["id"], body["children"])
            if self.fail_after_create:
                self.fail_after_create = False
                raise TimeoutError()
            result = page
        elif method == "GET" and path.startswith("pages/"):
            result = next(p for p in self.pages if p["id"] == path.split("/")[1])
        elif method == "GET" and path.endswith("/children"):
            parent = path.split("/")[1]
            nodes = [i for i in self.children[parent] if not self.blocks[i]["in_trash"]]
            start = int(query.get("start_cursor", ["0"])[0])
            self.read_cursors.append(start)
            end = min(start + 7, len(nodes))
            result = {
                "results": [self.read(i) for i in nodes[start:end]],
                "has_more": end < len(nodes),
                "next_cursor": str(end) if end < len(nodes) else None,
            }
        elif method == "PATCH" and path.endswith("/children"):
            self.append_count += 1
            if self.rate_limit:
                self.rate_limit = False
                raise urllib.error.HTTPError(
                    req.full_url, 429, "limited", {"Retry-After": "12"}, None
                )
            if self.fail_before_append:
                self.fail_before_append = False
                raise TimeoutError()
            self.assert_request_limits(body)
            result = {
                "results": self.add(path.split("/")[1], body["children"]),
                "has_more": False,
                "next_cursor": None,
            }
            if self.fail_after_append:
                self.fail_after_append = False
                raise TimeoutError()
        elif method == "PATCH" and path.startswith("blocks/"):
            if self.fail_before_finish or "archived" in body:
                self.fail_before_finish = False
                raise urllib.error.HTTPError(
                    req.full_url, 400, "validation_error", {}, None
                )
            node = self.blocks[path.split("/")[1]]
            node["in_trash"] = body["in_trash"]
            result = self.read(node["id"])
        else:
            raise AssertionError((method, path))
        return io.BytesIO(json.dumps(result, ensure_ascii=False).encode())

    @staticmethod
    def assert_request_limits(body):
        assert len(body["children"]) <= 100
        assert len(json.dumps(body, ensure_ascii=False).encode()) < 450000
        for child in body["children"]:
            content = child[child["type"]]
            assert "children" not in content
            assert len(content["rich_text"]) <= 100
            assert all(len(t["text"]["content"]) <= 2000 for t in content["rich_text"])

    def text(self, parent):
        result = []
        for node_id in self.children[parent]:
            node = self.blocks[node_id]
            if node["in_trash"]:
                continue
            result.append(
                "".join(t["text"]["content"] for t in node[node["type"]]["rich_text"])
            )
            result.extend(self.text(node_id))
        return result


class PublishingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = Config(
            root / "inbox", root / "data", root / "logs", data_source_id="ds"
        )
        self.fake = FakeNotion()
        self.sleep = patch("voice_minutes.clients.notion.time.sleep", return_value=None)
        self.sleep.start()
        self.client = NotionClient(self.cfg, "test-token", self.fake)

    def tearDown(self):
        self.sleep.stop()
        self.tmp.cleanup()

    def publish(self, record, resume=False):
        return self.client.publish(
            "job", "2026-10-24T18:00:00+09:00", record, resume=resume
        )

    def publish_component(self, record, resume=False):
        """架空の旧v2を新公開Componentへ渡す。"""
        from datetime import datetime
        from voice_minutes.components.notion_publishing import NotionPublishing
        from voice_minutes.models.minutes import ArtifactRef
        from voice_minutes.models.recording import Recording

        path = self.cfg.data / "summaries/job.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record))
        transcript = self.cfg.data / "transcripts/job.json"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text(
            json.dumps({"text": "".join(u["text"] for u in record["sources"])})
        )
        component = NotionPublishing(self.cfg)
        component.client._token = "test-token"
        component.client.opener = self.fake
        recording = Recording(
            "job",
            self.cfg.data / "audio.wav",
            datetime.fromisoformat("2026-10-24T18:00:00+09:00"),
        )
        return component.publish(
            recording, ArtifactRef("job", path, "legacy_record"), resume=resume
        )

    def test_large_nested_record_is_saved_and_verified_with_pagination(self):
        record = record_fixture("".join(f"項目{i:03}です。" for i in range(230)))
        entries = record["sections"][0]["entries"]
        entries[1]["reply_to"] = "E000001"
        entries[2]["reply_to"] = "E000002"
        page = self.publish(record)
        text = "\n".join(self.fake.text(page["id"]))
        for i in range(230):
            self.assertEqual(text.count(f"項目{i:03}です。"), 1)
        self.assertNotIn("記録を整理中", text)
        self.assertEqual(len(self.fake.pages), 1)
        self.assertGreater(self.fake.append_count, 3)
        self.assertTrue(any(cursor > 0 for cursor in self.fake.read_cursors))
        manifest = json.loads(
            (self.cfg.data / "summaries/job.publish.json").read_text()
        )
        self.assertTrue(manifest["complete"])

    def test_large_japanese_payload_is_bounded_by_bytes(self):
        record = record_fixture()
        record["summary"]["highlights"] = [
            {"kind": "ideas", "text": "あ" * 2900 + str(i), "entry_ids": ["E000001"]}
            for i in range(100)
        ]
        self.publish(record)
        self.assertGreaterEqual(self.fake.append_count, 2)
        for method, path, body in self.fake.requests:
            if method == "PATCH" and path.endswith("/children"):
                self.fake.assert_request_limits(body)

    def test_rejected_finalization_resumes_without_reappending_body(self):
        self.fake.fail_before_finish = True
        record = record_fixture()
        with self.assertRaises(Permanent):
            self.publish(record)
        append_count = self.fake.append_count
        page = self.publish(record, resume=True)
        self.assertEqual(self.fake.append_count, append_count)
        self.assertEqual(len(self.fake.pages), 1)
        self.assertNotIn("記録を整理中", "\n".join(self.fake.text(page["id"])))
        manifest = json.loads(
            (self.cfg.data / "summaries/job.publish.json").read_text()
        )
        self.assertTrue(manifest["complete"])

    def test_saved_append_with_lost_response_is_not_repeated(self):
        record = record_fixture("".join(f"項目{i:03}です。" for i in range(150)))
        self.fake.fail_after_append = True
        self.assertEqual(self.publish_component(record).status, "reconcile")
        first_saved = len(self.fake.children["page-1"])
        page = self.publish_component(record, resume=True)
        text = "\n".join(self.fake.text(page.page_id))
        self.assertGreater(first_saved, 1)
        self.assertEqual(text.count("項目000です。"), 1)
        self.assertEqual(text.count("項目149です。"), 1)
        self.assertEqual(len(self.fake.pages), 1)

    def test_unsaved_sent_append_remains_uncertain_without_retry(self):
        record = record_fixture()
        self.fake.fail_before_append = True
        self.assertEqual(self.publish_component(record).status, "reconcile")
        for _ in range(2):
            self.assertEqual(
                self.publish_component(record, resume=True).status, "reconcile"
            )
        self.assertEqual(self.fake.append_count, 1)

    def test_created_page_with_lost_response_is_recovered(self):
        self.fake.fail_after_create = True
        with self.assertRaises(Uncertain):
            self.publish(record_fixture())
        self.publish(record_fixture(), resume=True)
        self.assertEqual(len(self.fake.pages), 1)

    def test_rate_limited_append_is_safe_to_retry(self):
        self.fake.rate_limit = True
        with self.assertRaises(Retryable) as error:
            self.publish(record_fixture())
        self.assertEqual(error.exception.delay, 12)
        self.publish(record_fixture(), resume=True)
        self.assertEqual(len(self.fake.pages), 1)

    def test_changed_content_or_lost_manifest_is_not_adopted(self):
        record = record_fixture()
        self.fake.fail_after_append = True
        self.assertEqual(self.publish_component(record).status, "reconcile")
        changed = copy.deepcopy(record)
        changed["summary"]["overview"] = "内容を変えた。"
        self.assertEqual(self.publish_component(changed, resume=True).status, "blocked")
        (self.cfg.data / "summaries/job.publish.json").unlink()
        self.assertEqual(
            self.publish_component(record, resume=True).status, "reconcile"
        )
        self.assertEqual(len(self.fake.pages), 1)

    def test_mismatching_remote_content_is_not_overwritten(self):
        self.fake.fail_after_append = True
        record = record_fixture()
        self.assertEqual(self.publish_component(record).status, "reconcile")
        node = self.fake.blocks[self.fake.children["page-1"][1]]
        node[node["type"]]["rich_text"][0]["text"]["content"] = "人間の変更"
        self.assertEqual(self.publish_component(record, resume=True).status, "blocked")
        self.assertEqual(self.fake.append_count, 1)

    def test_corrupted_manifest_cannot_publish_different_blocks(self):
        record = record_fixture()
        self.fake.rate_limit = True
        with self.assertRaises(Retryable):
            self.publish(record)
        path = self.cfg.data / "summaries/job.publish.json"
        manifest = json.loads(path.read_text())
        node = manifest["operations"][0]["blocks"][0]
        node[node["type"]]["rich_text"][0]["text"]["content"] = "壊れた保存内容"
        path.write_text(json.dumps(manifest))
        with self.assertRaises(Permanent):
            self.publish(record, resume=True)
        self.assertEqual(self.fake.append_count, 1)

    def test_existing_page_without_manifest_is_not_adopted_as_new_record(self):
        record = record_fixture()
        self.publish(record)
        (self.cfg.data / "summaries/job.publish.json").unlink()
        with self.assertRaises(Permanent):
            self.publish(record)
        self.assertEqual(len(self.fake.pages), 1)

    def test_manual_missing_confirmation_resets_only_an_absent_root(self):
        self.fake.fail_before_create = True
        record = record_fixture()
        with self.assertRaises(Uncertain):
            self.publish(record)
        with self.assertRaises(Uncertain):
            self.publish(record, resume=True)
        self.assertEqual(len(self.fake.pages), 0)
        self.client.reset_missing("job")
        self.publish(record, resume=True)
        self.assertEqual(len(self.fake.pages), 1)
        with self.assertRaises(Permanent):
            self.client.reset_missing("job")


if __name__ == "__main__":
    unittest.main()
