"""Real API client and durable store, against a stateful HTTP boundary."""

import copy
import dataclasses
import io
import json
import sqlite3
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest.mock import patch
from voice_minutes.integrations import NotionClient
from voice_minutes.memory_store import MemoryStore
from voice_minutes.memory_types import SourceRef
from voice_minutes.pipeline import Config, Retryable, Uncertain, Permanent

try:
    from voice_minutes.notion_memory import NotionMemory
except ImportError:
    NotionMemory = None


def content(value):
    return "".join(
        t.get("plain_text", t.get("text", {}).get("content", "")) for t in value
    )


class MemoryHTTP:
    def __init__(self):
        self.pages = {
            "parent": {
                "object": "page",
                "id": "parent",
                "properties": {},
                "url": "https://notion.test/parent",
            }
        }
        self.databases = {}
        self.sources = {}
        self.rows = {}
        self.children = {"parent": []}
        self.views = {}
        self.requests = []
        self.fail_after_database = False
        self.denied = False
        self.rate_limit = False
        self.deny_next_create = False
        self.empty_queries = False

    def __call__(self, req, timeout):
        u = urllib.parse.urlparse(req.full_url)
        path = u.path.removeprefix("/v1/")
        q = urllib.parse.parse_qs(u.query)
        body = json.loads(req.data) if req.data else None
        method = req.get_method()
        self.requests.append((method, path, body))
        if self.denied:
            raise urllib.error.HTTPError(req.full_url, 403, "denied", {}, None)
        if self.rate_limit:
            self.rate_limit = False
            raise urllib.error.HTTPError(
                req.full_url, 429, "limited", {"Retry-After": "12"}, None
            )
        if method == "GET" and path == "users/me":
            result = {"object": "user", "id": "integration", "type": "bot"}
        elif method == "GET" and path.startswith("pages/"):
            result = self.pages[path.split("/")[1]]
        elif method == "GET" and path.startswith("data_sources/"):
            sid = path.split("/")[1]
            result = self.sources.get(sid, {"id": sid, "properties": {}})
        elif method == "GET" and path.startswith("databases/"):
            result = self.databases[path.split("/")[1]]
        elif (
            method == "GET"
            and path.startswith("blocks/")
            and path.endswith("/children")
        ):
            parent = path.split("/")[1]
            start = int(q.get("start_cursor", ["0"])[0])
            nodes = self.children.get(parent, [])
            result = {
                "results": copy.deepcopy(nodes[start : start + 2]),
                "has_more": len(nodes) > start + 2,
                "next_cursor": str(start + 2) if len(nodes) > start + 2 else None,
            }
        elif method == "POST" and path == "pages":
            if self.deny_next_create:
                self.deny_next_create = False
                raise urllib.error.HTTPError(req.full_url, 403, "denied", {}, None)
            pid = "memory-page-" + str(len(self.pages))
            page = {
                "object": "page",
                "id": pid,
                "url": "https://notion.test/" + pid,
                "parent": body["parent"],
                "properties": copy.deepcopy(body["properties"]),
                "created_by": {"id": "integration"},
                "last_edited_time": "2026-10-25T00:00:00Z",
            }
            self.pages[pid] = page
            self.children[pid] = copy.deepcopy(body.get("children", []))
            for i, node in enumerate(self.children[pid]):
                node.update(id=pid + "-block-" + str(i), has_children=False)
            parent = body["parent"]
            if parent.get("type") == "data_source_id" or "data_source_id" in parent:
                self.rows.setdefault(parent["data_source_id"], []).append(pid)
            else:
                self.children.setdefault(parent["page_id"], []).append(
                    {
                        "id": pid,
                        "type": "child_page",
                        "child_page": {
                            "title": content(body["properties"]["title"]["title"])
                        },
                    }
                )
            result = page
        elif method == "POST" and path == "databases":
            did = "database-" + str(len(self.databases))
            sid = "source-" + str(len(self.sources))
            props = copy.deepcopy(body["initial_data_source"]["properties"])
            for i, (name, value) in enumerate(props.items()):
                value.update(
                    id="p" + str(i),
                    name=name,
                    type=next(k for k in value if k != "name"),
                )
            ds = {
                "object": "data_source",
                "id": sid,
                "parent": {"database_id": did},
                "properties": props,
            }
            result = {
                "object": "database",
                "id": did,
                "url": "https://notion.test/" + did,
                "title": body["title"],
                "parent": body["parent"],
                "data_sources": [{"id": sid, "name": content(body["title"])}],
                "created_by": {"id": "integration"},
            }
            self.databases[did] = result
            self.sources[sid] = ds
            self.rows[sid] = []
            self.children.setdefault(body["parent"]["page_id"], []).append(
                {
                    "id": did,
                    "type": "child_database",
                    "child_database": {"title": content(body["title"])},
                }
            )
            vid = "view-" + str(len(self.views))
            self.views[vid] = {
                "object": "view",
                "id": vid,
                "database_id": did,
                "data_source_id": sid,
                "name": "Table",
                "configuration": {
                    "type": "table",
                    "properties": [
                        {"property_id": p["id"], "visible": True}
                        for p in props.values()
                    ],
                },
            }
            if self.fail_after_database:
                self.fail_after_database = False
                raise TimeoutError()
        elif method == "POST" and path.endswith("/query"):
            sid = path.split("/")[1]
            rows = [self.pages[p] for p in self.rows.get(sid, [])]
            if self.empty_queries:
                rows = []
            f = body.get("filter", {})
            if "rich_text" in f:
                rows = [
                    p
                    for p in rows
                    if content(
                        p["properties"].get(f["property"], {}).get("rich_text", [])
                    )
                    == f["rich_text"]["equals"]
                ]
            elif "checkbox" in f:
                rows = [
                    p
                    for p in rows
                    if p["properties"].get(f["property"], {}).get("checkbox")
                    == f["checkbox"]["equals"]
                ]
            start = int(body.get("start_cursor", "0"))
            result = {
                "results": rows[start : start + 2],
                "has_more": len(rows) > start + 2,
                "next_cursor": str(start + 2) if len(rows) > start + 2 else None,
            }
        elif method == "PATCH" and path.startswith("pages/"):
            pid = path.split("/")[1]
            self.pages[pid]["properties"].update(
                copy.deepcopy(body.get("properties", {}))
            )
            result = self.pages[pid]
        elif method == "GET" and path == "views":
            result = {
                "results": [
                    v
                    for v in self.views.values()
                    if v["database_id"] == q["database_id"][0]
                ],
                "has_more": False,
                "next_cursor": None,
            }
        elif method == "GET" and path.startswith("views/"):
            result = copy.deepcopy(self.views[path.split("/")[1]])
            for prop in result["configuration"]["properties"]:
                prop["property_id"] = urllib.parse.unquote(prop["property_id"])
        elif method == "PATCH" and path.startswith("views/"):
            self.views[path.split("/")[1]].update(copy.deepcopy(body))
            result = self.views[path.split("/")[1]]
        else:
            raise AssertionError((method, path, body))
        return io.BytesIO(json.dumps(result, ensure_ascii=False).encode())


class NotionMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = Path(self.tmp.name)
        self.cfg = Config(
            p / "inbox", p / "data", p / "logs", data_source_id="conversation-source"
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = MemoryStore(self.db, scope="normal")
        self.fake = MemoryHTTP()
        self.client = NotionClient(self.cfg, "test-token", self.fake)
        self.sleep = patch("voice_minutes.integrations.time.sleep", return_value=None)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def memory(self, store=None):
        self.assertIsNotNone(NotionMemory, "Notion memory adapter is missing")
        return NotionMemory(self.client, store or self.store)

    def test_existing_root_does_not_require_access_to_its_parent(self):
        first = self.memory().bootstrap("parent")
        del self.fake.pages["parent"]
        self.fake.requests.clear()
        self.assertEqual(
            self.memory().bootstrap("parent")["root"]["id"], first["root"]["id"]
        )
        self.assertFalse(
            any(path == "pages/parent" for _, path, _ in self.fake.requests)
        )

    def test_projection_limit_does_not_starve_later_questions(self):
        memory = self.memory()
        memory.bootstrap("parent")
        self.store.index_recording(
            "r",
            "asr",
            [{"id": "S1", "text": "発言", "start": 0, "end": 2}],
            notion_id="original-page",
        )
        for i in range(3):
            self.store.freeze_question(
                {
                    "key": "word-" + str(i),
                    "kind": "word",
                    "source": {
                        "recording_id": "r",
                        "asr_hash": "asr",
                        "source_ids": ["S1"],
                    },
                    "rule": {"before": "発言", "conditions": {}},
                    "representatives": [{"source_id": "S1", "text": "発言"}],
                }
            )
        for _ in range(3):
            self.assertEqual(memory.project_pending(limit=1)["projected"], 1)
        self.assertEqual(memory.project_pending(limit=1)["projected"], 0)

    def test_view_readback_normalizes_percent_encoded_property_ids(self):
        first = self.memory().bootstrap("parent")
        sid = first["people"]["data_source_id"]
        self.fake.sources[sid]["properties"]["管理キー"]["id"] = "D%3Anh"
        self.memory().bootstrap("parent")
        properties = next(
            v["configuration"]["properties"]
            for v in self.fake.views.values()
            if v["data_source_id"] == sid
        )
        self.assertFalse(
            next(
                p["visible"]
                for p in properties
                if urllib.parse.unquote(p["property_id"]) == "D:nh"
            )
        )

    def test_past_evidence_is_checked_at_the_final_notion_boundary(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        question = self.store.get_question(qid)
        self.store.index_recording(
            "past",
            "past-asr",
            [{"id": "P1", "text": "非公開の根拠", "start": 0, "end": 1}],
        )
        question = {
            k: v for k, v in question.items() if k not in ("id", "version", "state")
        }
        question.update(
            matching_past=["past"],
            matching_past_evidence=[{"recording_id": "past", "text": "非公開の根拠"}],
        )
        self.store.freeze_question(question)
        checks = []

        def private_during_rate_wait():
            checks.append(True)
            if len(checks) == 2:
                self.db.execute("INSERT INTO private_intents VALUES('past')")

        memory.before_egress = private_during_rate_wait
        before = len(self.fake.requests)
        with self.assertRaises(Retryable) as error:
            memory.project_pending()
        self.assertEqual(error.exception.code, "memory_private_egress")
        self.assertFalse(
            any(m == "POST" and p == "pages" for m, p, _ in self.fake.requests[before:])
        )

    def test_late_person_projection_fills_only_the_empty_relation(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        memory.project_pending()
        row = self.remote_row(qid)
        self.assertFalse(row["properties"].get("人物", {}).get("relation"))
        memory.project_people_and_terms()
        memory.project_pending()
        expected = self.store.mapping(
            "person", self.store.get_question(qid)["person_id"]
        )["id"]
        self.assertEqual(row["properties"]["人物"]["relation"], [{"id": expected}])
        row["properties"]["人物"]["relation"] = [{"id": "human-selection"}]
        self.store.map(
            "question",
            qid,
            {**self.store.mapping("question", qid), "projected_person": None},
        )
        memory.project_pending()
        self.assertEqual(
            row["properties"]["人物"]["relation"], [{"id": "human-selection"}]
        )

    def question(self, key="one"):
        self.store.index_recording(
            "r",
            "asr",
            [{"id": "S1", "text": "来月から仕事を変えたい。", "start": 0, "end": 12}],
            notion_id="conversation-page",
            notion_url="https://notion.test/conversation",
        )
        pid = self.store.put_person_candidate(
            SourceRef("r", "asr", ("S1",)), {"track_id": key}
        )
        return self.store.freeze_question(
            {
                "key": key,
                "kind": "person",
                "person_id": pid,
                "source": dataclasses.asdict(SourceRef("r", "asr", ("S1",))),
                "representatives": [
                    {"source_id": "S1", "text": "来月から仕事を変えたい。"}
                ],
                "reason": "人物の確認",
            }
        )

    def remote_row(self, qid):
        return next(
            p
            for p in self.fake.pages.values()
            if qid in content(p["properties"].get("管理キー", {}).get("rich_text", []))
        )

    def answer(self, row, text="兄", apply=True):
        row["properties"]["回答"] = {
            "rich_text": [{"type": "text", "text": {"content": text}}]
        }
        row["properties"]["反映する"] = {"checkbox": apply}

    def test_bootstrap_recovers_a_database_created_before_a_lost_response(self):
        memory = self.memory()
        self.fake.fail_after_database = True
        with self.assertRaises(Uncertain):
            memory.bootstrap("parent")
        result = memory.bootstrap("parent")
        self.assertEqual(len(self.fake.databases), 3)
        self.assertEqual(set(result), {"root", "pending", "people", "terms"})
        memory.bootstrap("parent")
        self.assertEqual(len(self.fake.databases), 3)
        for mapping in (result["pending"], result["people"], result["terms"]):
            ds = self.fake.sources[mapping["data_source_id"]]
            internal = {
                p["id"]
                for name, p in ds["properties"].items()
                if name in ("管理キー", "質問版")
            }
            view = next(
                v for v in self.fake.views.values() if v["database_id"] == mapping["id"]
            )
            self.assertTrue(
                all(
                    not p["visible"]
                    for p in view["configuration"]["properties"]
                    if p["property_id"] in internal
                )
            )

    def test_permission_failure_happens_before_any_creation(self):
        memory = self.memory()
        self.fake.denied = True
        with self.assertRaises(Permanent):
            memory.bootstrap("parent")
        self.assertEqual(len(self.fake.pages), 1)
        self.assertEqual(len(self.fake.databases), 0)

    def test_question_retry_keeps_same_row_and_unchecked_answer_is_not_ingested(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        memory.project_pending()
        row = self.remote_row(qid)
        pid = row["id"]
        self.answer(row, apply=False)
        memory.project_pending()
        self.assertEqual(self.remote_row(qid)["id"], pid)
        self.assertEqual(memory.poll_answers(1000), [])
        self.assertEqual(
            len([p for p in self.fake.pages.values() if "回答" in p["properties"]]), 1
        )

    def test_poll_preserves_snapshot_and_skips_empty_poll_within_five_minutes(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        memory.project_pending()
        self.answer(self.remote_row(qid))
        answers = memory.poll_answers(1000)
        self.assertEqual(len(answers), 1)
        self.assertEqual(
            answers[0].question_version, self.store.get_question(qid)["version"]
        )
        before = len(self.fake.requests)
        self.assertEqual(memory.poll_answers(1100), [])
        self.assertEqual(len(self.fake.requests), before)

    def test_poll_reads_all_pages_and_retries_a_rate_limit_without_losing_answers(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qids = [self.question(str(i)) for i in range(5)]
        memory.project_pending()
        for qid in qids:
            self.answer(self.remote_row(qid))
        self.fake.rate_limit = True
        with self.assertRaises(Retryable):
            memory.poll_answers(1000)
        self.assertEqual(len(memory.poll_answers(1001)), 5)

    def test_old_version_remains_bound_to_old_quotes_and_requires_reconfirmation(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        memory.project_pending()
        row = self.remote_row(qid)
        old_version = self.store.get_question(qid)["version"]
        self.answer(row)
        data = self.store.get_question(qid)
        data = {k: v for k, v in data.items() if k not in ("id", "version", "state")}
        data["conditions"] = {"changed": True}
        self.store.freeze_question(data)
        memory.project_pending()
        snapshots = memory.poll_answers(1000)
        self.assertEqual(snapshots[0].question_version, old_version)
        self.assertEqual(self.store.accept_feedback(snapshots[0])["state"], "reconfirm")

    def test_result_of_previous_answer_does_not_erase_or_relabel_new_human_answer(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        memory.project_pending()
        row = self.remote_row(qid)
        self.answer(row)
        snapshot = memory.poll_answers(1000)[0]
        result = self.store.accept_feedback(snapshot)
        self.answer(row, "友人")
        memory.set_result(
            qid,
            {
                **result,
                "state": "applied",
                "answer": snapshot.answer,
                "target": snapshot.target,
                "person_state": "confirmed",
                "voice_state": "rejected",
                "page_state": "applied",
            },
        )
        self.assertEqual(content(row["properties"]["回答"]["rich_text"]), "友人")
        self.assertNotEqual(row["properties"]["状態"]["select"]["name"], "反映済み")

    def test_local_never_projects_or_polls(self):
        local = MemoryStore(self.db, scope="local")
        memory = self.memory(local)
        self.assertEqual(memory.project_pending()["projected"], 0)
        self.assertEqual(memory.poll_answers(1000), [])
        self.assertEqual(self.fake.requests, [])

    def test_configured_poll_interval_survives_loading_the_config(self):
        path = Path(self.tmp.name) / "config.toml"
        path.write_text(
            "[paths]\ninbox="
            + json.dumps(str(self.cfg.inbox))
            + "\ndata="
            + json.dumps(str(self.cfg.data))
            + "\nlogs="
            + json.dumps(str(self.cfg.logs))
            + '\n[memory]\npoll_seconds=600\n[notion]\ndata_source_id="conversation-source"\n'
        )
        cfg = Config.load(path)
        self.client.cfg = cfg
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        memory.project_pending()
        self.assertEqual(memory.poll_answers(1000), [])
        self.answer(self.remote_row(qid))
        self.assertEqual(memory.poll_answers(1400), [])
        self.assertEqual(len(memory.poll_answers(1600)), 1)

    def test_explicitly_denied_create_can_retry_after_permissions_are_fixed(self):
        memory = self.memory()
        self.fake.deny_next_create = True
        with self.assertRaises(Permanent):
            memory.bootstrap("parent")
        memory.bootstrap("parent")
        self.assertEqual(len(self.fake.databases), 3)

    def test_a_known_row_is_not_recreated_after_an_empty_query(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        memory.project_pending()
        original = self.remote_row(qid)["id"]
        self.fake.empty_queries = True
        memory.project_pending()
        self.assertEqual(self.remote_row(qid)["id"], original)
        self.assertEqual(
            len([p for p in self.fake.pages.values() if "回答" in p["properties"]]), 1
        )

    def test_identity_voice_and_page_outcomes_are_separate(self):
        memory = self.memory()
        memory.bootstrap("parent")
        qid = self.question()
        memory.project_pending()
        row = self.remote_row(qid)
        self.answer(row)
        snapshot = memory.poll_answers(1000)[0]
        accepted = self.store.accept_feedback(snapshot)
        memory.set_result(
            qid,
            {
                **accepted,
                "state": "partial",
                "answer": "兄",
                "target": "current_future",
                "person_state": "confirmed",
                "voice_state": "rejected",
                "page_state": "applied",
            },
        )
        props = row["properties"]
        self.assertEqual(props["人物の反映"]["select"]["name"], "確認済み")
        self.assertEqual(props["声の採用"]["select"]["name"], "品質待ち")
        self.assertEqual(props["ページ反映"]["select"]["name"], "反映済み")
        self.assertEqual(props["状態"]["select"]["name"], "一部保留")
