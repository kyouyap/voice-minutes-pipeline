import copy
import dataclasses
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import urllib.parse
from voice_minutes.integrations import NotionClient
from voice_minutes.memory_types import RevisionRequest
from voice_minutes.pipeline import Config, State, atomic_json, Uncertain, Permanent
from test_publishing import FakeNotion
from test_records import record_fixture

try:
    from voice_minutes.revisions import publish_revision
except ImportError:
    publish_revision = None


class RevisionHTTP(FakeNotion):
    def __init__(self):
        super().__init__()
        self.fail_after_archive = False
        self.property_mismatch = False
        self.on_append = None

    def __call__(self, req, timeout):
        parsed = urllib.parse.urlparse(req.full_url)
        path = parsed.path.removeprefix("/v1/")
        method = req.get_method()
        body = json.loads(req.data) if req.data else None
        if path.startswith("pages/"):
            self.requests.append((method, path, body))
            page = next(p for p in self.pages if p["id"] == path.split("/")[1])
            if method == "PATCH":
                page["properties"].update(copy.deepcopy(body["properties"]))
            result = copy.deepcopy(page)
            if self.property_mismatch:
                result["properties"]["タイトル"] = {
                    "title": [{"type": "text", "text": {"content": "不一致"}}]
                }
            return io.BytesIO(json.dumps(result, ensure_ascii=False).encode())
        if (
            method == "GET"
            and path.startswith("blocks/")
            and not path.endswith("/children")
        ):
            self.requests.append((method, path, body))
            result = self.read(path.split("/")[1])
            return io.BytesIO(json.dumps(result).encode())
        reply = super().__call__(req, timeout)
        if method == "POST" and path == "pages":
            self.pages[-1]["properties"] = copy.deepcopy(body["properties"])
        if method == "PATCH" and path.endswith("/children") and self.on_append:
            callback = self.on_append
            self.on_append = None
            callback()
        if (
            method == "PATCH"
            and path.startswith("blocks/")
            and not path.endswith("/children")
            and self.fail_after_archive
        ):
            self.fail_after_archive = False
            raise TimeoutError()
        return reply


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.cfg = Config(
            root / "inbox", root / "data", root / "logs", data_source_id="ds"
        )
        self.fake = RevisionHTTP()
        self.client = NotionClient(self.cfg, "token", self.fake)
        self.sleep = patch("voice_minutes.integrations.time.sleep", return_value=None)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)
        self.old = record_fixture()
        self.page = self.client.publish("job", "2026-10-24T18:00:00+09:00", self.old)
        atomic_json(self.cfg.data / "summaries/job.json", self.old)
        self.state = State(self.cfg.data / "state.sqlite3")
        self.addCleanup(self.state.close)
        self.state.db.execute(
            "INSERT INTO jobs(id,audio,recorded_at,visibility,stage,notion_id,notion_url) VALUES(?,?,?,?,?,?,?)",
            (
                "job",
                "unused.wav",
                "2026-10-24T18:00:00+09:00",
                "normal",
                "done",
                self.page["id"],
                self.page["url"],
            ),
        )
        self.state.db.commit()
        self.new = record_fixture("費用の上限は4万円です。承認はまだです。")
        self.new["summary"]["overview"] = "費用の上限は4万円。承認はまだ。"
        self.request = RevisionRequest(
            "job", "revision-one", "word correction", "correction", ("feedback-one",)
        )
        self.original_roots = (
            [n["id"] for n in self.fake.children_for(self.page["id"])]
            if hasattr(self.fake, "children_for")
            else [
                i
                for i in self.fake.children[self.page["id"]]
                if not self.fake.blocks[i]["in_trash"]
            ]
        )
        self.fake.requests.clear()

    def revise(self, *, resume=False):
        self.assertIsNotNone(
            publish_revision, "same-page revision publisher is missing"
        )
        return publish_revision(self.client, self.request, self.new, resume=resume)

    def test_revision_keeps_page_url_and_unowned_notes_without_creating_a_page(self):
        from voice_minutes.rendering import block

        self.fake.add(self.page["id"], [block("paragraph", "私が追加したメモ")])
        result = self.revise()
        self.assertEqual(result["id"], self.page["id"])
        self.assertEqual(result["url"], self.page["url"])
        self.assertTrue(result["complete"])
        self.assertEqual(
            sum(m == "POST" and p == "pages" for m, p, b in self.fake.requests), 0
        )
        text = " ".join(self.fake.text(self.page["id"]))
        self.assertIn("4万円", text)
        self.assertNotIn("3万円", text)
        self.assertIn("私が追加したメモ", text)

    def test_append_response_loss_reconciles_without_duplicate_or_early_old_archive(
        self,
    ):
        self.fake.fail_after_append = True
        with self.assertRaises(Uncertain):
            self.revise()
        self.assertTrue(
            all(not self.fake.blocks[i]["in_trash"] for i in self.original_roots)
        )
        result = self.revise(resume=True)
        self.assertTrue(result["complete"])
        self.assertEqual(
            "\n".join(self.fake.text(self.page["id"])).count("費用の上限は4万円です。"),
            1,
        )

    def test_archive_response_loss_resumes_same_revision(self):
        self.fake.fail_after_archive = True
        with self.assertRaises(Uncertain):
            self.revise()
        self.assertTrue(self.revise(resume=True)["complete"])
        self.assertEqual(len(self.fake.pages), 1)

    def test_generated_human_edit_is_preserved_and_revision_does_not_claim_completion(
        self,
    ):
        root = self.original_roots[0]
        node = self.fake.blocks[root]
        node[node["type"]]["rich_text"][0]["text"]["content"] = "人が変更した生成部分"
        with self.assertRaises(Permanent):
            self.revise()
        self.assertFalse(self.fake.blocks[root]["in_trash"])

    def test_human_edit_during_staging_is_detected_again_before_old_archive(self):
        def edit():
            root = self.original_roots[-1]
            node = self.fake.blocks[root]
            node[node["type"]]["rich_text"][0]["text"]["content"] = (
                "更新中に人が変更した部分"
            )

        self.fake.on_append = edit
        with self.assertRaises(Permanent):
            self.revise()
        self.assertTrue(
            all(not self.fake.blocks[i]["in_trash"] for i in self.original_roots)
        )

    def test_property_readback_mismatch_does_not_archive_old_content(self):
        self.fake.property_mismatch = True
        with self.assertRaises((Permanent, Uncertain)):
            self.revise()
        self.assertTrue(
            all(not self.fake.blocks[i]["in_trash"] for i in self.original_roots)
        )

    def test_unfinished_first_publication_cannot_be_revised(self):
        path = self.cfg.data / "summaries/job.publish.json"
        manifest = json.loads(path.read_text())
        manifest["complete"] = False
        atomic_json(path, manifest)
        with self.assertRaises(Permanent):
            self.revise()
        self.assertEqual(self.fake.append_count, 1)  # original publication only

    def test_second_revision_uses_the_last_verified_generated_roots(self):
        self.revise()
        self.request = RevisionRequest(
            "job", "revision-two", "new answer", "display", ("feedback-two",)
        )
        self.new = record_fixture("費用の上限は5万円です。承認はまだです。")
        self.new["summary"]["overview"] = "上限5万円、未承認。"
        self.assertTrue(self.revise()["complete"])
        body = " ".join(self.fake.text(self.page["id"]))
        self.assertIn("5万円", body)
        self.assertNotIn("4万円", body)

    def test_large_nested_revision_preserves_api_limits_and_pagination(self):
        self.new = record_fixture("".join(f"項目{i}です。" for i in range(210)))
        self.new["sections"][0]["entries"][1]["reply_to"] = "E000001"
        self.assertTrue(self.revise()["complete"])
        self.assertGreater(len(self.fake.read_cursors), 20)

    def test_newer_answer_before_archive_keeps_old_generated_roots(self):
        from voice_minutes.memory_store import MemoryStore

        store = MemoryStore(self.state.db, scope="normal")
        store.index_recording(
            "job", "asr", [{"id": "S1", "text": "原文", "start": 0, "end": 2}]
        )
        rid = store.queue_revision("job", "first", "display", ("feedback-one",))
        self.request = dataclasses.replace(self.request, revision_id=rid)
        self.fake.on_append = lambda: store.queue_revision(
            "job", "second", "display", ("feedback-two",)
        )
        with self.assertRaises((Uncertain, Permanent)):
            self.revise()
        self.assertTrue(
            all(not self.fake.blocks[i]["in_trash"] for i in self.original_roots)
        )

    def test_existing_completed_record_without_a_manifest_is_adopted_only_by_full_content_match(
        self,
    ):
        (self.cfg.data / "summaries/job.publish.json").unlink()
        from voice_minutes.rendering import block

        self.fake.add(self.page["id"], [block("paragraph", "私が追加したメモ")])
        self.assertTrue(self.revise()["complete"])
        self.assertIn("私が追加したメモ", self.fake.text(self.page["id"]))

    def test_real_api_date_null_fields_are_normalized_for_readback(self):
        self.fake.pages[0]["properties"]["録音日時"]["date"].update(
            end=None, time_zone=None
        )
        self.assertTrue(self.revise()["complete"])

    def test_superseded_staging_is_removed_without_touching_old_content_or_manual_notes(
        self,
    ):
        import voice_minutes.revisions as revisions

        self.assertTrue(
            hasattr(revisions, "discard_staged_revision"),
            "superseded staging cleanup is missing",
        )
        from voice_minutes.memory_store import MemoryStore
        from voice_minutes.rendering import block

        store = MemoryStore(self.state.db, scope="normal")
        store.index_recording(
            "job", "asr", [{"id": "S1", "text": "原文", "start": 0, "end": 2}]
        )
        rid = store.queue_revision("job", "first", "display", ("feedback-one",))
        self.request = dataclasses.replace(self.request, revision_id=rid)
        self.fake.add(self.page["id"], [block("paragraph", "手入力のメモ")])
        self.fake.on_append = lambda: store.queue_revision(
            "job", "second", "display", ("feedback-two",)
        )
        with self.assertRaises(Permanent):
            self.revise()
        revisions.discard_staged_revision(self.client, self.request)
        text = "\n".join(self.fake.text(self.page["id"]))
        self.assertIn("3万円", text)
        self.assertIn("手入力のメモ", text)
        self.assertNotIn("4万円", text)
        self.assertTrue(
            all(not self.fake.blocks[i]["in_trash"] for i in self.original_roots)
        )

    def test_superseded_cleanup_itself_can_resume_after_a_lost_archive_response(self):
        import voice_minutes.revisions as revisions
        from voice_minutes.memory_store import MemoryStore

        store = MemoryStore(self.state.db, scope="normal")
        store.index_recording(
            "job", "asr", [{"id": "S1", "text": "原文", "start": 0, "end": 2}]
        )
        rid = store.queue_revision("job", "first", "display", ("feedback-one",))
        self.request = dataclasses.replace(self.request, revision_id=rid)
        self.fake.on_append = lambda: store.queue_revision(
            "job", "second", "display", ("feedback-two",)
        )
        with self.assertRaises(Permanent):
            self.revise()
        self.fake.fail_after_archive = True
        with self.assertRaises(Uncertain):
            revisions.discard_staged_revision(self.client, self.request)
        self.assertTrue(
            revisions.discard_staged_revision(self.client, self.request)["abandoned"]
        )
