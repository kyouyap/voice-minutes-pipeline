"""Native UI actions exercise the real client, source-bound store and HTTP boundary."""

import copy
import dataclasses
import io
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import test_notion_memory as legacy
from voice_minutes.integrations import NotionClient, rich
from voice_minutes.memory_store import MemoryStore
from voice_minutes.memory_types import SourceRef, FeedbackSnapshot
from voice_minutes.notion_memory import NotionMemory
from voice_minutes.pipeline import Config, State, Uncertain, Retryable
from voice_minutes.memory_worker import MemoryWorker

try:
    from voice_minutes.notion_ui import SimpleMemoryUI
except ImportError:
    SimpleMemoryUI = None


class UIHTTP(legacy.MemoryHTTP):
    def __init__(self):
        super().__init__()
        self.blocks = {}
        self.counter = 0
        self.lose_append = False

    def add(self, parent, values):
        result = []
        for value in values:
            node = copy.deepcopy(value)
            self.counter += 1
            node.update(
                id=f"block-{self.counter}",
                created_by={"id": "integration"},
                archived=False,
            )
            node["parent"] = {
                "type": "page_id" if parent in self.pages else "block_id",
                "page_id" if parent in self.pages else "block_id": parent,
            }
            children = node[node["type"]].pop("children", [])
            node["has_children"] = bool(children)
            self.blocks[node["id"]] = node
            self.children.setdefault(parent, []).append(node)
            if children:
                self.add(node["id"], children)
            result.append(node)
        return result

    def edit(self, bid, body, editor="human"):
        node = self.blocks[bid]
        if "archived" in body or "in_trash" in body:
            node["archived"] = body.get("archived", body.get("in_trash"))
        if node["type"] in body:
            node[node["type"]].update(copy.deepcopy(body[node["type"]]))
        self.counter += 1
        parent = node.get("parent", {})
        while parent.get("type") == "block_id":
            parent = self.blocks[parent["block_id"]].get("parent", {})
        if parent.get("page_id") in self.pages:
            self.pages[parent["page_id"]]["last_edited_by"] = {"id": editor}
            self.pages[parent["page_id"]]["last_edited_time"] = (
                f"2026-10-25T02:{self.counter // 60 % 60:02}:{self.counter % 60:02}.000Z"
            )

    def __call__(self, req, timeout):
        url = urllib.parse.urlparse(req.full_url)
        path = url.path.removeprefix("/v1/")
        method = req.get_method()
        body = json.loads(req.data) if req.data else None
        if (
            path.startswith("blocks/")
            and method == "GET"
            and not path.endswith("/children")
        ):
            result = copy.deepcopy(self.blocks[path.split("/")[1]])
        elif (
            path.startswith("blocks/")
            and method == "PATCH"
            and not path.endswith("/children")
        ):
            self.edit(path.split("/")[1], body, editor="integration")
            result = copy.deepcopy(self.blocks[path.split("/")[1]])
        elif (
            path.startswith("blocks/")
            and path.endswith("/children")
            and method == "PATCH"
        ):
            result = {"results": self.add(path.split("/")[1], body["children"])}
            if self.lose_append:
                self.lose_append = False
                raise TimeoutError()
        elif (
            path.startswith("blocks/")
            and path.endswith("/children")
            and method == "GET"
        ):
            parent = path.split("/")[1]
            nodes = [n for n in self.children.get(parent, []) if not n.get("archived")]
            start = int(urllib.parse.parse_qs(url.query).get("start_cursor", [0])[0])
            result = {
                "results": copy.deepcopy(nodes[start : start + 100]),
                "has_more": len(nodes) > start + 100,
                "next_cursor": str(start + 100) if len(nodes) > start + 100 else None,
            }
        elif (
            path.startswith("data_sources/")
            and method == "POST"
            and body.get("filter", {}).get("timestamp") == "last_edited_time"
        ):
            sid = path.split("/")[1]
            floor = body["filter"]["last_edited_time"]["on_or_after"]
            rows = [
                copy.deepcopy(self.pages[p])
                for p in self.rows.get(sid, [])
                if self.pages[p].get("last_edited_time", "") >= floor
            ]
            start = int(body.get("start_cursor", "0"))
            result = {
                "results": rows[start : start + 100],
                "has_more": len(rows) > start + 100,
                "next_cursor": str(start + 100) if len(rows) > start + 100 else None,
            }
        elif path.startswith("databases/") and method == "PATCH":
            did = path.split("/")[1]
            obj = self.databases[did]
            old = obj["parent"]["page_id"]
            new = body.get("parent", obj["parent"])["page_id"]
            node = next(n for n in self.children[old] if n["id"] == did)
            if new != old:
                self.children[old].remove(node)
                self.children.setdefault(new, []).append(node)
            if "title" in body:
                node["child_database"]["title"] = legacy.content(body["title"])
            obj.update(copy.deepcopy(body))
            result = copy.deepcopy(obj)
        elif path == "views" and method == "POST":
            vid = "view-" + str(len(self.views))
            result = {"id": vid, "object": "view", **copy.deepcopy(body)}
            self.views[vid] = result
        else:
            result = super().__call__(req, timeout)
            if method == "POST" and path == "pages":
                page = json.loads(result.getvalue())
                pid = page["id"]
                raw = self.children.pop(pid, [])
                for node in raw:
                    node.pop("id", None)
                self.add(pid, raw)
                result.seek(0)
            return result
        self.requests.append((method, path, body))
        return io.BytesIO(json.dumps(result, ensure_ascii=False).encode())


class NotionUITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name)
        self.cfg = Config(
            path / "inbox",
            path / "data",
            path / "logs",
            data_source_id="conversation-source",
        )
        self.state = State(path / "state.sqlite3")
        self.addCleanup(self.state.close)
        self.db = self.state.db
        self.store = MemoryStore(self.db, scope="normal")
        self.http = UIHTTP()
        self.client = NotionClient(self.cfg, "test-token", self.http)
        self.memory = NotionMemory(self.client, self.store)
        self.sleep = patch("voice_minutes.integrations.time.sleep", return_value=None)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)
        self.memory.bootstrap("parent")

    def question(self, key="a"):
        rid = "recording-" + key
        self.store.index_recording(
            rid,
            "asr",
            [{"id": "S1", "text": "働きながら仕事を探したい。", "start": 0, "end": 15}],
        )
        source = SourceRef(rid, "asr", ("S1",))
        pid = self.store.put_person_candidate(
            source, {"track_id": key, "display_name": "会話の相手"}
        )
        return self.store.freeze_question(
            {
                "key": key,
                "kind": "person",
                "source": dataclasses.asdict(source),
                "person_id": pid,
                "suggested_name": "兄",
                "representatives": [
                    {
                        "source_id": "S1",
                        "text": "働きながら仕事を探したい。",
                        "context_before": "これから仕事はどうする？",
                    }
                ],
            }
        )

    def ui(self):
        self.assertIsNotNone(SimpleMemoryUI, "native focused UI is missing")
        return SimpleMemoryUI(self.memory)

    def frame(self, page):
        return self.store.mapping("ui_frame", page)

    def check(self, frame, kind, **match):
        action = next(
            a
            for a in frame["controls"]
            if a["kind"] == kind and all(a.get(k) == v for k, v in match.items())
        )
        self.http.edit(action["id"], {"to_do": {"checked": True}})
        return action

    def test_home_has_three_destinations_and_preserves_database_ids(self):
        tables = {
            k: self.store.mapping("bootstrap", k)["id"]
            for k in ("people", "terms", "pending")
        }
        self.question()
        ui = self.ui()
        result = ui.install()
        root = self.store.mapping("bootstrap", "root")["id"]
        nodes = [n for n in self.http.children[root] if not n.get("archived")]
        destinations = [
            n[n["type"]]["title"]
            for n in nodes
            if n["type"] in ("child_database", "child_page")
        ]
        self.assertEqual(destinations, ["確認する", "人物", "用語"])
        self.assertEqual(
            {k: self.store.mapping("bootstrap", k)["id"] for k in tables}, tables
        )
        self.assertEqual(
            self.http.databases[tables["pending"]]["parent"]["page_id"],
            result["check_id"],
        )
        self.assertEqual(
            self.frame(result["check_id"])["question_id"],
            self.store.questions()[0]["id"],
        )

    def test_registered_person_choice_uses_id_without_name_entry(self):
        qid = self.question()
        owner = self.store.ensure_owner("緒方")
        ui = self.ui()
        setup = ui.install()
        frame = self.frame(setup["check_id"])
        self.check(frame, "person", person_id=owner)
        answers = ui.poll_answers()
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0].person_id, owner)
        self.assertFalse(answers[0].new_person)
        self.store.accept_feedback(answers[0])
        ui.refresh()
        self.assertNotEqual(self.frame(setup["check_id"]).get("question_id"), qid)
        self.assertEqual(ui.poll_answers(), [])

    def test_gallery_is_created_at_start_without_changing_the_existing_view_type(self):
        people = self.store.mapping("bootstrap", "people")["id"]
        original = next(
            v for v in self.http.views.values() if v["database_id"] == people
        )
        self.ui().install()
        self.assertEqual(
            self.http.views[original["id"]]["configuration"]["type"], "table"
        )
        galleries = [
            v
            for v in self.http.views.values()
            if v.get("database_id") == people and v.get("name") == "人物"
        ]
        self.assertEqual(len(galleries), 1)
        self.assertEqual(galleries[0].get("position"), {"type": "start"})
        self.ui().install()
        self.assertEqual(
            len(
                [
                    v
                    for v in self.http.views.values()
                    if v.get("database_id") == people and v.get("name") == "人物"
                ]
            ),
            1,
        )

    def test_new_name_is_used_only_for_explicit_new_person_action(self):
        self.question()
        self.store.ensure_owner("緒方")
        ui = self.ui()
        setup = ui.install()
        frame = self.frame(setup["check_id"])
        name_id = frame["fields"]["new_name"]
        self.http.edit(name_id, {"paragraph": {"rich_text": rich("田中さん")}})
        self.assertEqual(ui.poll_answers(), [])
        self.check(frame, "new_person")
        answers = ui.poll_answers()
        self.assertTrue(answers[0].new_person)
        self.assertEqual(answers[0].answer, "田中さん")

    def test_multiple_choices_are_not_arbitrarily_accepted(self):
        self.question()
        owner = self.store.ensure_owner("緒方")
        ui = self.ui()
        setup = ui.install()
        frame = self.frame(setup["check_id"])
        self.check(frame, "person", person_id=owner)
        self.check(frame, "hold")
        self.assertEqual(ui.poll_answers(), [])
        self.assertEqual(
            self.store.feedback_history(self.store.questions()[0]["id"]), []
        )

    def test_refresh_preserves_a_checked_answer_until_it_is_consumed(self):
        self.question()
        ui = self.ui()
        setup = ui.install()
        original = self.frame(setup["check_id"])
        action = self.check(original, "answer")
        ui.refresh()
        self.assertTrue(self.http.blocks[action["id"]]["to_do"]["checked"])
        self.assertEqual(
            self.frame(setup["check_id"])["controls"], original["controls"]
        )

    def test_stale_question_version_does_not_apply_to_revised_source(self):
        qid = self.question()
        ui = self.ui()
        setup = ui.install()
        old = self.frame(setup["check_id"])
        self.check(old, "answer")
        q = {
            k: v
            for k, v in self.store.get_question(qid).items()
            if k not in ("id", "version", "state")
        }
        q["conditions"] = {"contains": "changed"}
        self.store.freeze_question(q)
        self.assertEqual(ui.poll_answers(), [])

    def test_missing_or_edited_action_is_not_treated_as_confirmation(self):
        self.question()
        ui = self.ui()
        setup = ui.install()
        frame = self.frame(setup["check_id"])
        action = self.check(frame, "answer")
        self.http.edit(action["id"], {"to_do": {"rich_text": rich("別の内容に変更")}})
        self.assertEqual(ui.poll_answers(), [])

    def test_lost_append_recovers_existing_blocks_without_duplicate_actions(self):
        self.question()
        ui = self.ui()
        self.http.lose_append = True
        with self.assertRaises(Uncertain):
            ui.install()
        ui.install()
        setup = self.store.mapping("ui", "enabled")
        frame = self.frame(setup["check_id"])
        nodes = [
            n for n in self.http.children[setup["check_id"]] if not n.get("archived")
        ]
        self.assertEqual(sum(n["type"] == "quote" for n in nodes), 1)
        self.assertEqual(
            len({a["id"] for a in frame["controls"]}), len(frame["controls"])
        )

    def test_lost_append_recovers_a_name_and_checked_control_entered_before_readback(
        self,
    ):
        self.question()
        ui = self.ui()
        self.http.lose_append = True
        with self.assertRaises(Uncertain):
            ui.install()
        name = next(
            n
            for n in self.http.blocks.values()
            if n["type"] == "paragraph"
            and legacy.content(n["paragraph"]["rich_text"])
            == "ここに名前・呼び名を入力"
        )
        action = next(
            n
            for n in self.http.blocks.values()
            if n["type"] == "to_do"
            and legacy.content(n["to_do"]["rich_text"]) == "追加して回答する"
        )
        self.http.edit(name["id"], {"paragraph": {"rich_text": rich("田中")}})
        self.http.edit(action["id"], {"to_do": {"checked": True}})
        ui.install()
        ui.install()
        snapshot = ui.poll_answers()[0]
        self.assertTrue(snapshot.new_person)
        self.assertEqual(snapshot.answer, "田中")
        setup = self.store.mapping("ui", "enabled")
        self.assertEqual(
            sum(n["type"] == "quote" for n in ui._children(setup["check_id"])), 1
        )
        self.assertEqual(
            next(
                c["id"]
                for c in self.frame(setup["check_id"])["controls"]
                if c["kind"] == "new_person"
            ),
            action["id"],
        )

    def test_lost_append_still_rejects_an_edited_immutable_quote(self):
        self.question()
        ui = self.ui()
        self.http.lose_append = True
        with self.assertRaises(Uncertain):
            ui.install()
        quote = next(n for n in self.http.blocks.values() if n["type"] == "quote")
        self.http.edit(quote["id"], {"quote": {"rich_text": rich("別の発言")}})
        with self.assertRaises(Uncertain):
            ui.install()

    def test_only_one_pending_question_is_shown_and_user_content_is_preserved(self):
        first, second = self.question("a"), self.question("b")
        ui = self.ui()
        setup = ui.install()
        self.http.add(
            setup["check_id"],
            [
                {
                    "object": "block",
                    "type": "paragraph",
                    "paragraph": {"rich_text": rich("自分で書いたメモ")},
                }
            ],
        )
        frame = self.frame(setup["check_id"])
        self.assertEqual(frame["question_id"], first)
        snapshot = ui.poll_answers()
        self.assertEqual(snapshot, [])
        self.check(frame, "answer")
        self.store.accept_feedback(ui.poll_answers()[0])
        ui.refresh()
        self.assertEqual(self.frame(setup["check_id"])["question_id"], second)
        visible = [
            n for n in self.http.children[setup["check_id"]] if not n.get("archived")
        ]
        self.assertEqual(sum(n["type"] == "quote" for n in visible), 1)
        self.assertIn(
            "自分で書いたメモ",
            [
                legacy.content(n["paragraph"]["rich_text"])
                for n in visible
                if n["type"] == "paragraph"
            ],
        )

    def test_idle_poll_does_not_reread_every_action_on_every_question(self):
        for key in ("a", "b", "c"):
            self.question(key)
        ui = self.ui()
        ui.install()
        ui.poll_answers()
        before = len(self.http.requests)
        self.assertEqual(ui.poll_answers(), [])
        self.assertLessEqual(len(self.http.requests) - before, 8)

    def test_check_on_the_current_page_is_detected_within_the_same_timestamp_minute(
        self,
    ):
        qid = self.question()
        ui = self.ui()
        setup = ui.install()
        ui.poll_answers()
        frame = self.frame(setup["check_id"])
        self.check(frame, "answer")
        self.http.pages[setup["check_id"]]["last_edited_time"] = frame["projected_edit"]
        self.http.pages[setup["check_id"]].pop("last_edited_by", None)
        self.assertEqual([s.question_id for s in ui.poll_answers()], [qid])

    def test_history_changes_with_the_same_minute_and_editor_are_not_lost(self):
        from datetime import datetime

        qid = self.question()
        ui = self.ui()
        ui.install()
        row = self.store.mapping("question", qid)["id"]
        frame = self.frame(row)
        self.http.pages[row]["last_edited_by"] = {"id": "human"}
        stamp = self.http.pages[row]["last_edited_time"]
        with patch(
            "voice_minutes.notion_ui.time.time",
            return_value=datetime.fromisoformat(stamp).timestamp() + 30,
        ):
            self.assertEqual(ui.poll_answers(), [])
            self.check(frame, "answer")
            self.http.pages[row]["last_edited_time"] = stamp
            self.assertEqual([s.question_id for s in ui.poll_answers()], [qid])

    def test_a_changed_displayed_quote_is_not_confirmed_as_original_audio(self):
        self.question()
        ui = self.ui()
        setup = ui.install()
        frame = self.frame(setup["check_id"])
        anchor = next(a for a in frame["anchors"] if a["type"] == "quote")
        self.http.edit(
            anchor["id"], {"quote": {"rich_text": rich("表示を別の発言に変更")}}
        )
        self.check(frame, "answer")
        self.assertEqual(ui.poll_answers(), [])

    def test_unconsumed_history_answer_survives_a_newer_cursor(self):
        first, second = self.question("a"), self.question("b")
        ui = self.ui()
        ui.install()
        row_a = self.store.mapping("question", first)["id"]
        row_b = self.store.mapping("question", second)["id"]
        self.check(self.frame(row_a), "answer")
        self.assertIn(first, [a.question_id for a in ui.poll_answers()])
        self.check(self.frame(row_b), "hold")
        ui.poll_answers()
        self.assertIn(first, [a.question_id for a in ui.poll_answers()])

    def test_adapter_does_not_install_ui_until_explicitly_requested(self):
        self.question()
        before = len(self.http.requests)
        self.memory.refresh_ui()
        self.assertEqual(len(self.http.requests), before)
        self.assertIsNone(self.store.mapping("ui", "enabled"))

    def test_history_view_stays_compact_after_bootstrap_is_repeated(self):
        self.memory.install_ui()
        self.memory.bootstrap("parent")
        table = self.store.mapping("bootstrap", "pending")
        view = next(
            v for v in self.http.views.values() if v["database_id"] == table["id"]
        )
        props = self.http.sources[table["data_source_id"]]["properties"]
        ids = {p["id"]: name for name, p in props.items()}
        shown = {
            ids[p["property_id"]]
            for p in view["configuration"]["properties"]
            if p.get("visible", True)
        }
        self.assertEqual(shown, {"確認内容", "状態", "対象の会話"})

    def test_managed_block_removal_uses_the_current_notion_api_field(self):
        self.question()
        self.ui().install()
        removals = [
            body
            for method, path, body in self.http.requests
            if method == "PATCH"
            and path.startswith("blocks/")
            and (body.get("archived") or body.get("in_trash"))
        ]
        self.assertTrue(removals)
        self.assertTrue(all(body == {"in_trash": True} for body in removals))

    def test_worker_consumes_choice_and_advances_without_repeating_answer(self):
        first, second = self.question("a"), self.question("b")
        owner = self.store.ensure_owner("緒方")
        setup = self.memory.install_ui()
        frame = self.frame(setup["check_id"])
        self.check(frame, "person", person_id=owner)
        cfg = dataclasses.replace(self.cfg, cloud_enabled=True)
        worker = MemoryWorker(cfg, self.state, object(), object(), self.memory)
        worker.poll_feedback(1000)
        self.assertEqual(
            self.store.decisions("recording-a", "asr")[0]["person_id"], owner
        )
        self.assertEqual(self.frame(setup["check_id"])["question_id"], second)
        row = self.http.pages[self.store.mapping("question", first)["id"]]
        self.assertEqual(row["properties"]["状態"]["select"]["name"], "回答受付")
        self.assertEqual(legacy.content(row["properties"]["回答"]["rich_text"]), "緒方")
        worker.poll_feedback(1001)
        self.assertEqual(len(self.store.feedback_history(first)), 1)

    def test_a_held_question_can_be_reopened_from_history(self):
        qid = self.question()
        owner = self.store.ensure_owner("緒方")
        ui = self.ui()
        setup = ui.install()
        self.check(self.frame(setup["check_id"]), "hold")
        self.store.accept_feedback(ui.poll_answers()[0])
        ui.refresh()
        row = self.store.mapping("question", qid)["id"]
        frame = self.frame(row)
        self.assertTrue(
            all(
                not self.http.blocks[a["id"]]["to_do"]["checked"]
                for a in frame["controls"]
            )
        )
        self.check(frame, "person", person_id=owner)
        self.store.accept_feedback(ui.poll_answers()[0])
        self.assertEqual(len(self.store.feedback_history(qid)), 2)
        self.assertEqual(self.store.get_question(qid)["state"], "accepted")

    def test_worker_hold_resume_updates_machine_mirrored_history_and_scope(self):
        qid = self.question()
        owner = self.store.ensure_owner("緒方")
        setup = self.memory.install_ui()
        worker = MemoryWorker(
            dataclasses.replace(self.cfg, cloud_enabled=True),
            self.state,
            object(),
            object(),
            self.memory,
        )
        frame = self.frame(setup["check_id"])
        self.check(frame, "target", target="current")
        self.check(frame, "hold")
        worker.poll_feedback(1000)
        row_id = self.store.mapping("question", qid)["id"]
        self.assertEqual(
            self.http.pages[row_id]["properties"]["状態"]["select"]["name"], "保留"
        )
        self.check(self.frame(row_id), "person", person_id=owner)
        worker.poll_feedback(1001)
        props = self.http.pages[row_id]["properties"]
        self.assertEqual(props["状態"]["select"]["name"], "回答受付")
        self.assertEqual(legacy.content(props["回答"]["rich_text"]), "緒方")
        self.assertEqual(props["反映先"]["select"]["name"], "今回と今後")

    def test_native_resume_preserves_a_legacy_answer_edited_by_the_user(self):
        qid = self.question()
        owner = self.store.ensure_owner("緒方")
        setup = self.memory.install_ui()
        worker = MemoryWorker(
            dataclasses.replace(self.cfg, cloud_enabled=True),
            self.state,
            object(),
            object(),
            self.memory,
        )
        self.check(self.frame(setup["check_id"]), "hold")
        worker.poll_feedback(1000)
        row_id = self.store.mapping("question", qid)["id"]
        self.http.pages[row_id]["properties"]["回答"] = {
            "rich_text": rich("自分で修正した回答")
        }
        self.check(self.frame(row_id), "person", person_id=owner)
        worker.poll_feedback(1001)
        self.assertEqual(
            legacy.content(self.http.pages[row_id]["properties"]["回答"]["rich_text"]),
            "自分で修正した回答",
        )

    def test_held_links_also_work_for_rows_projected_before_the_ui_upgrade(self):
        qid = self.question()
        ui = self.ui()
        setup = ui.install()
        mapping = self.store.mapping("question", qid)
        mapping.pop("url", None)
        self.store.map("question", qid, mapping)
        self.check(self.frame(setup["check_id"]), "hold")
        self.store.accept_feedback(ui.poll_answers()[0])
        ui.refresh()
        tree = ui._tree(ui._children(setup["check_id"]), ())
        content = json.dumps(tree, ensure_ascii=False)
        self.assertIn(
            "https://www.notion.so/" + mapping["id"].replace("-", ""), content
        )

    def test_profile_details_preserve_fact_labels_period_and_rejection(self):
        qid = self.question()
        owner = self.store.ensure_owner("緒方")
        fact_id = self.store.add_fact(
            owner,
            {
                "attribute": "situation",
                "value": "以前の仕事",
                "state": "candidate",
                "valid_from": "2025-01",
                "valid_to": "2025-12",
                "quote": "その頃は別の仕事でした",
                "source": self.store.get_question(qid)["source"],
            },
        )
        self.db.execute(
            "UPDATE memory_facts SET data=json_set(data, '$.state', 'rejected') WHERE id=?",
            (fact_id,),
        )
        self.memory.install_ui()
        page = self.store.mapping("person", owner)["id"]
        ui = self.ui()
        content = json.dumps(ui._tree(ui._children(page), ()), ensure_ascii=False)
        for value in ("状況：以前の仕事（不採用）", "2025-01", "2025-12"):
            self.assertIn(value, content)

    def test_migration_reentry_keeps_existing_question_and_control_ids(self):
        qid = self.question()
        ui = self.ui()
        setup = ui.install()
        row_id = self.store.mapping("question", qid)["id"]
        frame = self.frame(setup["check_id"])
        action = self.check(frame, "answer")
        resumed = SimpleMemoryUI(
            NotionMemory(self.client, MemoryStore(self.db, scope="normal"))
        )
        resumed.install()
        self.assertEqual(self.store.mapping("question", qid)["id"], row_id)
        self.assertTrue(self.http.blocks[action["id"]]["to_do"]["checked"])
        self.assertEqual(self.frame(setup["check_id"])["controls"], frame["controls"])

    def test_privacy_change_at_the_final_ui_boundary_stops_projection(self):
        qid = self.question()
        ui = self.ui()
        ui.install()
        q = {
            k: v
            for k, v in self.store.get_question(qid).items()
            if k not in ("id", "version", "state")
        }
        q["reason"] = "新しい根拠"
        self.store.freeze_question(q)
        self.memory.before_egress = lambda: self.db.execute(
            "INSERT OR IGNORE INTO private_intents VALUES(?)", ("recording-a",)
        )
        with self.assertRaises(Retryable):
            ui.refresh()

    def test_picker_names_are_guarded_by_their_own_recording_provenance(self):
        qid = self.question()
        self.store.index_recording(
            "roster-b",
            "asr-b",
            [{"id": "S1", "text": "名乗ります。", "start": 0, "end": 5}],
        )
        pid = self.store.put_person_candidate(
            SourceRef("roster-b", "asr-b", ("S1",)),
            {"track_id": "b", "display_name": "別録音の人物名"},
        )
        self.db.execute(
            "UPDATE memory_people SET data=json_set(data, '$.identity_state', 'confirmed') WHERE id=?",
            (pid,),
        )
        ui = self.ui()
        setup = ui.install()
        q = {
            k: v
            for k, v in self.store.get_question(qid).items()
            if k not in ("id", "version", "state")
        }
        q["reason"] = "新しい説明"
        self.store.freeze_question(q)
        self.memory.before_egress = lambda: self.db.execute(
            "INSERT OR IGNORE INTO private_intents VALUES(?)", ("roster-b",)
        )
        before = len(self.http.requests)
        with self.assertRaises(Retryable):
            ui.refresh()
        for method, path, body in self.http.requests[before:]:
            if method in ("POST", "PATCH"):
                self.assertNotIn("別録音の人物名", json.dumps(body, ensure_ascii=False))
        ui.refresh()
        self.assertFalse(
            any(
                c.get("person_id") == pid
                for c in self.frame(setup["check_id"])["controls"]
            )
        )

    def test_native_answer_mirror_guards_the_selected_persons_provenance(self):
        qid = self.question()
        other = self.question("b")
        self.store.accept_feedback(
            FeedbackSnapshot(
                other,
                self.store.get_question(other)["version"],
                "別録音の人物名",
                apply=True,
            )
        )
        person = next(p for p in self.store.people() if p["name"] == "別録音の人物名")
        setup = self.memory.install_ui()
        self.check(self.frame(setup["check_id"]), "person", person_id=person["id"])
        worker = MemoryWorker(
            dataclasses.replace(self.cfg, cloud_enabled=True),
            self.state,
            object(),
            object(),
            self.memory,
        )

        def privatize_after_receipt():
            if self.store.get_question(qid)["state"] == "accepted":
                self.db.execute(
                    "INSERT OR IGNORE INTO private_intents VALUES(?)", ("recording-b",)
                )

        self.memory.before_egress = privatize_after_receipt
        before = len(self.http.requests)
        with self.assertRaises(Retryable):
            worker.poll_feedback(1000)
        for method, path, body in self.http.requests[before:]:
            if method in ("POST", "PATCH"):
                self.assertNotIn("別録音の人物名", json.dumps(body, ensure_ascii=False))

    def test_person_page_keeps_profile_details_out_of_the_initial_properties(self):
        self.question()
        owner = self.store.ensure_owner("緒方")
        self.memory.install_ui()
        self.memory.project_people_and_terms()
        page = self.store.mapping("person", owner)["id"]
        props = self.http.pages[page]["properties"]
        self.assertEqual(legacy.content(props["プロフィール"]["rich_text"]), "")
        frame = self.frame(page)
        self.assertIsNotNone(frame)
        body = [self.http.blocks[bid] for bid in frame["top_ids"]]
        self.assertTrue(any(n["type"] == "toggle" for n in body))

    def test_profile_name_edit_creates_a_bound_confirmation_without_manual_metadata(
        self,
    ):
        self.question()
        owner = self.store.ensure_owner("緒方")
        self.memory.install_ui()
        page = self.store.mapping("person", owner)["id"]
        frame = self.frame(page)
        self.http.edit(
            frame["fields"]["profile_name"], {"paragraph": {"rich_text": rich("佐藤")}}
        )
        self.check(frame, "rename")
        self.memory.poll_answers(1000)
        proposals = [q for q in self.store.questions() if q["kind"] == "profile_name"]
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["person_id"], owner)
        self.assertEqual(proposals[0]["new_name"], "佐藤")
        self.assertEqual(
            next(p for p in self.store.people() if p["id"] == owner)["name"], "緒方"
        )
        self.memory.poll_answers(1001)
        self.assertEqual(
            len([q for q in self.store.questions() if q["kind"] == "profile_name"]), 1
        )

    def test_same_named_roster_replacement_rebinds_to_the_current_person_id(self):
        self.question()
        for pid in ("old-id",):
            self.db.execute(
                "INSERT INTO memory_people VALUES(?,?,?,NULL)",
                (
                    "normal",
                    pid,
                    json.dumps(
                        {
                            "name": "田中",
                            "aliases": [],
                            "identity_state": "confirmed",
                            "voice_state": "unregistered",
                        }
                    ),
                ),
            )
        ui = self.ui()
        setup = ui.install()
        self.db.execute("DELETE FROM memory_people WHERE id=?", ("old-id",))
        self.db.execute(
            "INSERT INTO memory_people VALUES(?,?,?,NULL)",
            (
                "normal",
                "new-id",
                json.dumps(
                    {
                        "name": "田中",
                        "aliases": [],
                        "identity_state": "confirmed",
                        "voice_state": "unregistered",
                    }
                ),
            ),
        )
        ui.refresh()
        frame = self.frame(setup["check_id"])
        self.check(frame, "person", person_id="new-id")
        self.assertEqual(ui.poll_answers()[0].person_id, "new-id")

    def test_word_candidate_can_be_chosen_without_typing_it_again(self):
        self.store.index_recording(
            "word-record",
            "word-asr",
            [
                {
                    "id": "S1",
                    "text": "この機能の使用を確認します。",
                    "start": 0,
                    "end": 15,
                }
            ],
        )
        self.store.freeze_question(
            {
                "key": "word",
                "kind": "word",
                "source": {
                    "recording_id": "word-record",
                    "asr_hash": "word-asr",
                    "source_ids": ["S1"],
                },
                "rule": {"before": "使用", "conditions": {}},
                "candidates": ["仕様"],
                "representatives": [
                    {"source_id": "S1", "text": "この機能の使用を確認します。"}
                ],
            }
        )
        ui = self.ui()
        setup = ui.install()
        self.check(self.frame(setup["check_id"]), "answer", answer="仕様")
        self.assertEqual(ui.poll_answers()[0].answer, "仕様")
