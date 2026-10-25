"""Small native Notion pages, with controls bound to immutable source versions."""

import copy
import json
import threading
import time
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import unquote

from .integrations import rich
from .memory_store import fingerprint
from .memory_types import FeedbackSnapshot
from .notion_memory import ROOT_TEXT, source_recordings, text
from .pipeline import Permanent, Retryable, Uncertain

NAME_PLACEHOLDER = "ここに名前・呼び名を入力"
ANSWER_PLACEHOLDER = "ここに回答を入力"
_UI_LOCK = threading.RLock()


def ui_locked(function):
    @wraps(function)
    def locked(*args, **kwargs):
        with _UI_LOCK:
            return function(*args, **kwargs)

    return locked


def block(kind, value="", *, children=None, control=None, field=None):
    result = {"object": "block", "type": kind, kind: {"rich_text": rich(value)}}
    if kind == "to_do":
        result[kind]["checked"] = False
    if children:
        result[kind]["children"] = children
    if control:
        result["_control"] = control
    if field:
        result["_field"] = field
    return result


def link(label, url):
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {
            "rich_text": [
                {"type": "text", "text": {"content": label, "link": {"url": url}}}
            ]
        },
    }


class SimpleMemoryUI:
    def __init__(self, memory):
        self.memory = memory
        self.store = memory.store

    def _request(self, *args, origins=(), **kwargs):
        return self.memory._request(*args, recording_ids=origins, **kwargs)

    def _children(self, parent, origins=()):
        result, cursor = [], None
        while True:
            path = f"blocks/{parent}/children?page_size=100"
            if cursor:
                path += "&start_cursor=" + cursor
            page = self._request("GET", path, origins=origins)
            result.extend(
                n
                for n in page["results"]
                if not n.get("archived") and not n.get("in_trash")
            )
            if not page.get("has_more"):
                return result
            following = page.get("next_cursor")
            if not following or following == cursor:
                raise Permanent("notion_ui_bad_cursor")
            cursor = following

    def _tree(self, nodes, origins):
        result = []
        for raw in nodes:
            node = copy.deepcopy(raw)
            if node.get("has_children"):
                node[node["type"]]["children"] = self._tree(
                    self._children(node["id"], origins), origins
                )
            result.append(node)
        return result

    def _normalize(self, nodes):
        values = []
        for node in nodes:
            kind = node["type"]
            value = node[kind]
            normalized = {"type": kind, "text": text(value)}
            if value.get("children"):
                normalized["children"] = self._normalize(value["children"])
            values.append(normalized)
        return values

    def _projection_matches(self, actual, expected, fields):
        # Users may answer a visible frame before a lost POST response is reconciled.
        # Checkbox values and dedicated input text are mutable; labels/quotes are not.
        actual, expected = self._normalize(actual), self._normalize(expected)

        def at(nodes, path):
            for offset, index in enumerate(path):
                node = nodes[index]
                if offset < len(path) - 1:
                    nodes = node.get("children", [])
            return node

        try:
            for path in fields.values():
                a, e = at(actual, path), at(expected, path)
                if a["type"] != "paragraph" or e["type"] != "paragraph":
                    return False
                a["text"] = e["text"]
        except (IndexError, KeyError):
            return False
        return actual == expected

    def _prepare(self, values):
        clean = copy.deepcopy(values)
        controls, fields, anchors = [], {}, []

        def walk(nodes, path=()):
            for index, node in enumerate(nodes):
                position = [*path, index]
                if control := node.pop("_control", None):
                    controls.append(
                        {**control, "path": position, "label": text(node[node["type"]])}
                    )
                if field := node.pop("_field", None):
                    fields[field] = position
                if node["type"] in ("quote", "heading_2"):
                    anchors.append(
                        {
                            "path": position,
                            "type": node["type"],
                            "label": text(node[node["type"]]),
                        }
                    )
                walk(node[node["type"]].get("children", []), tuple(position))

        walk(clean)
        return clean, controls, fields, anchors

    @staticmethod
    def _at(tree, path):
        node = None
        for offset, index in enumerate(path):
            node = tree[index]
            if offset != len(path) - 1:
                tree = node[node["type"]]["children"]
        return node

    def _sync(self, page_id, body, *, question=None, origins=(), profile_person=None):
        clean, controls, fields, anchors = self._prepare(body)
        origins = tuple(
            sorted(
                set(origins)
                | {rid for control in controls for rid in control.get("origins", [])}
            )
        )
        version = fingerprint(
            [
                clean,
                controls,
                fields,
                profile_person,
                question.get("id") if question else None,
                question.get("version") if question else None,
                question.get("state") if question else None,
            ]
        )
        old = self.store.mapping("ui_frame", page_id) or {}
        if old.get("digest") == version and old.get("phase") == "ready":
            return old
        current = self._children(page_id, origins)
        if old.get("digest") == version and old.get("phase") == "sending":
            nodes = [n for n in current if n["id"] not in old["baseline"]]
            tree = self._tree(nodes, origins)
            if not self._projection_matches(tree, clean, fields):
                raise Uncertain("notion_ui_append_unconfirmed", delay=60)
        else:
            owned = set(old.get("owned_ids", []))
            for node in current:
                if node["id"] in old.get("top_ids", []):
                    descendants = self._tree([node], origins)

                    def ids(values):
                        return {n["id"] for n in values} | {
                            i
                            for n in values
                            for i in ids(n[n["type"]].get("children", []))
                        }

                    # New, unrelated human blocks are never swept up by a display refresh.
                    if ids(descendants) <= owned:
                        self._request(
                            "PATCH",
                            "blocks/" + node["id"],
                            {"in_trash": True},
                            write=True,
                            origins=origins,
                        )
            baseline = [n["id"] for n in self._children(page_id, origins)]
            state = {
                "phase": "sending",
                "digest": version,
                "baseline": baseline,
                "origins": list(origins),
            }
            self.store.map("ui_frame", page_id, state)
            try:
                appended = self._request(
                    "PATCH",
                    f"blocks/{page_id}/children",
                    {"children": clean},
                    write=True,
                    origins=origins,
                )
            except Retryable as error:
                if not isinstance(error, Uncertain):
                    self.store.map("ui_frame", page_id, {**old, "phase": "prepared"})
                raise
            tree = self._tree(appended["results"], origins)
            if not self._projection_matches(tree, clean, fields):
                raise Uncertain("notion_ui_readback_failed", delay=60)
        owned_ids = []

        def collect(nodes):
            for node in nodes:
                owned_ids.append(node["id"])
                collect(node[node["type"]].get("children", []))

        collect(tree)
        for control in controls:
            control["id"] = self._at(tree, control.pop("path"))["id"]
        fields = {key: self._at(tree, path)["id"] for key, path in fields.items()}
        for anchor in anchors:
            anchor["id"] = self._at(tree, anchor.pop("path"))["id"]
        state = {
            "phase": "ready",
            "digest": version,
            "top_ids": [n["id"] for n in tree],
            "owned_ids": owned_ids,
            "controls": controls,
            "fields": fields,
            "anchors": anchors,
            "origins": list(origins),
        }
        metadata = self._request("GET", "pages/" + page_id, origins=origins)
        state["projected_edit"] = metadata.get("last_edited_time")
        state["projected_editor"] = metadata.get("last_edited_by", {}).get("id")
        if question:
            state.update(
                question_id=question["id"], question_version=question["version"]
            )
        if profile_person:
            state["profile_person"] = profile_person
        self.store.map("ui_frame", page_id, state)
        return state

    def _clear_intro(self, page_id):
        for node in self._children(page_id):
            if node["type"] == "paragraph" and text(node["paragraph"]) == ROOT_TEXT:
                self._request(
                    "PATCH", "blocks/" + node["id"], {"in_trash": True}, write=True
                )

    def _move_database(self, key, parent, title):
        mapping = self.memory._table(key)
        self._request(
            "PATCH",
            "databases/" + mapping["id"],
            {
                "parent": {"type": "page_id", "page_id": parent},
                "title": rich(title),
                "is_inline": False,
            },
            write=True,
        )
        obj = self._request("GET", "databases/" + mapping["id"])
        if obj.get("parent", {}).get("page_id", "").replace("-", "") != parent.replace(
            "-", ""
        ) or obj.get("is_inline"):
            raise Uncertain("notion_ui_move_unverified", delay=60)

    def configure_gallery(self, key):
        table = self.memory._table(key)
        ds = self._request("GET", "data_sources/" + table["data_source_id"])
        properties = ds["properties"]
        views = self.memory._list("views?database_id=" + table["id"])
        if not views:
            raise Permanent("notion_ui_view_missing")
        visible = {"名前", "声の登録"} if key == "people" else {"正式表記"}
        configuration = {
            "type": "gallery",
            "card_layout": "list",
            "cover": None,
            "cover_size": "medium",
            "properties": [
                {"property_id": p["id"], "visible": name in visible}
                for name, p in properties.items()
            ],
        }
        body = {
            "name": "人物" if key == "people" else "用語",
            "configuration": configuration,
        }
        if key == "people":
            body["filter"] = {"property": "確認状態", "select": {"equals": "確認済み"}}
        view = self._gallery_view(table, views, key, body, first=True)
        readback = self._request("GET", "views/" + view["id"])
        actual = readback.get("configuration", {})
        shown = {
            unquote(p["property_id"])
            for p in actual.get("properties", [])
            if p.get("visible", True)
        }
        expected = {unquote(properties[name]["id"]) for name in visible}
        if actual.get("type") != "gallery" or shown != expected:
            raise Uncertain("notion_ui_gallery_unverified", delay=60)
        if key == "people":
            self._gallery_view(
                table,
                views,
                "candidate_view",
                {
                    "name": "候補",
                    "configuration": configuration,
                    "filter": {"property": "確認状態", "select": {"equals": "候補"}},
                },
            )

    def _gallery_view(self, table, views, key, body, *, first=False):
        intent = self.store.mapping("ui_view", key) or {}
        view = next(
            (
                v
                for v in views
                if (v.get("type") or v.get("configuration", {}).get("type"))
                == "gallery"
                and (v["id"] == intent.get("id") or v.get("name") == body["name"])
            ),
            None,
        )
        if view:
            self._request("PATCH", "views/" + view["id"], body, write=True)
        else:
            if intent.get("phase") == "sending":
                raise Uncertain("notion_ui_view_create_unconfirmed", delay=60)
            self.store.map("ui_view", key, {"phase": "sending"})
            try:
                view = self._request(
                    "POST",
                    "views",
                    {
                        **body,
                        "database_id": table["id"],
                        "data_source_id": table["data_source_id"],
                        "type": "gallery",
                        "position": {"type": "start" if first else "end"},
                    },
                    write=True,
                )
            except Retryable as error:
                if not isinstance(error, Uncertain):
                    self.store.map("ui_view", key, {"phase": "prepared"})
                raise
        self.store.map("ui_view", key, {"phase": "ready", "id": view["id"]})
        return view

    @ui_locked
    def install(self):
        if self.store.scope != "normal":
            raise ValueError("local_notion_forbidden")
        root = self.store.mapping("bootstrap", "root")
        if not root:
            raise Permanent("notion_memory_setup_required")
        self.memory.project_pending()
        check = self.memory._ensure_container("ui_check", "確認する", root["id"])
        self._clear_intro(check["id"])
        setup = {
            "check_id": check["id"],
            "check_url": check["url"],
            "root_id": root["id"],
            "ready": False,
        }
        self.store.map("ui", "enabled", setup)
        self.refresh()
        # Moving existing objects preserves page IDs, relations, answers and history.
        children = self._children(root["id"])
        destinations = [
            n["id"] for n in children if n["type"] in ("child_page", "child_database")
        ]
        expected = [
            check["id"],
            self.memory._table("people")["id"],
            self.memory._table("terms")["id"],
        ]
        if destinations != expected:
            self._move_database("people", check["id"], "人物")
            self._move_database("terms", check["id"], "用語")
        self._move_database("pending", check["id"], "履歴")
        self._move_database("people", root["id"], "人物")
        self._move_database("terms", root["id"], "用語")
        for node in self._children(root["id"]):
            if node["type"] == "paragraph" and text(node["paragraph"]) == ROOT_TEXT:
                self._request(
                    "PATCH",
                    "blocks/" + node["id"],
                    {"paragraph": {"rich_text": rich("何をしますか？")}},
                    write=True,
                )
        self.configure_gallery("people")
        self.configure_gallery("terms")
        setup["ready"] = True
        self.store.map("ui", "enabled", setup)
        return setup

    def _safe(self, question):
        return all(self.store.allowed(r) for r in source_recordings(question))

    def _check_url(self):
        return (self.store.mapping("ui", "enabled") or {}).get("check_url", "")

    def _question_body(self, q):
        kind = q["kind"]
        suggested = q.get("suggested_name")
        title = (
            (f"この発言は、{suggested}？" if suggested else "誰の発言ですか？")
            if kind == "person"
            else "この表記で合っていますか？"
            if kind == "word"
            else "この情報は正しいですか？"
        )
        representatives = q.get("representatives", [])
        body = [block("heading_2", title)]
        if kind == "profile_name":
            title = "名前を変更しますか？"
            body = [
                block("heading_2", title),
                block("paragraph", "新しい名前：「" + q["new_name"] + "」"),
            ]
        if representatives and kind not in ("profile_name", "revoke"):
            body.append(block("quote", "\n\n".join(r["text"] for r in representatives)))
        if kind == "person":
            if suggested:
                body.append(
                    block(
                        "to_do",
                        suggested + "です",
                        control={
                            "kind": "answer",
                            "answer": suggested + "で合っています",
                        },
                    )
                )
            people = [
                p for p in self.store.people() if p["identity_state"] == "confirmed"
            ]
            choices = [
                block(
                    "to_do",
                    p["name"],
                    control={
                        "kind": "person",
                        "person_id": p["id"],
                        **(
                            {"origins": [p["origin_source"]["recording_id"]]}
                            if p.get("origin_source")
                            else {}
                        ),
                    },
                )
                for p in people
            ]
            choices.append(
                block(
                    "toggle",
                    "新しい人を追加",
                    children=[
                        block("paragraph", NAME_PLACEHOLDER, field="new_name"),
                        block(
                            "to_do", "追加して回答する", control={"kind": "new_person"}
                        ),
                    ],
                )
            )
            body.append(
                block(
                    "toggle",
                    "別の人です" if suggested else "人物を選ぶ",
                    children=choices,
                )
            )
        elif kind == "word":
            rule = q.get("rule", {})
            after = rule.get("after") or next(iter(q.get("candidates", [])), None)
            if after:
                body.append(
                    block(
                        "to_do",
                        "「" + after + "」です",
                        control={"kind": "answer", "answer": after},
                    )
                )
            body.append(
                block(
                    "toggle",
                    "別の表記を入力する",
                    children=[
                        block("paragraph", ANSWER_PLACEHOLDER, field="answer"),
                        block("to_do", "この表記で回答する", control={"kind": "input"}),
                    ],
                )
            )
            if rule.get("before"):
                body.append(
                    block(
                        "to_do",
                        "元の表記のまま",
                        control={"kind": "answer", "answer": rule["before"]},
                    )
                )
        elif kind in ("revoke", "profile_name"):
            answer = "取り消す" if kind == "revoke" else "変更する"
            if kind == "revoke":
                body.append(block("paragraph", q.get("reason", "")))
            body.append(
                block("to_do", answer, control={"kind": "answer", "answer": answer})
            )
        else:
            facts = q.get("facts", [q["fact"]] if q.get("fact") else [])
            for fact in facts:
                body.append(block("paragraph", fact.get("value", "")))
            body.extend(
                [
                    block(
                        "to_do",
                        "合っています",
                        control={"kind": "answer", "answer": "はい"},
                    ),
                    block(
                        "to_do",
                        "違います",
                        control={"kind": "answer", "answer": "いいえ"},
                    ),
                ]
            )
        body.append(
            block("to_do", "あとで確認する", control={"kind": "hold", "answer": "保留"})
        )
        detail = [block("paragraph", q.get("reason", ""))]
        for representative in representatives:
            for label, key in (
                ("前の発言：", "context_before"),
                ("次の発言：", "context_after"),
            ):
                if representative.get(key):
                    detail.append(block("paragraph", label + representative[key]))
        record = self.store.recording(q["source"]["recording_id"])
        if record and record.get("notion_url"):
            detail.append(link("元の会話ログを開く", record["notion_url"]))
        detail.append(
            block("paragraph", "反映先：選ばなければ、今回と今後の同じ文脈に使います。")
        )
        for label, target in (
            ("今回だけに反映", "current"),
            ("該当する過去にも反映", "matching_past"),
        ):
            detail.append(
                block("to_do", label, control={"kind": "target", "target": target})
            )
        body.append(block("toggle", "詳しく見る", children=detail))
        return body

    def _rows(self):
        return [q for q in self.store.questions() if self._safe(q)]

    @ui_locked
    def refresh(self):
        setup = self.store.mapping("ui", "enabled")
        if not setup:
            return
        pending = [q for q in self._rows() if q["state"] == "pending"]
        pending.sort(key=lambda q: 0 if q["kind"] in ("profile_name", "revoke") else 1)
        held = [q for q in self._rows() if q["state"] == "held"]
        page = setup["check_id"]
        if pending:
            q = pending[0]
            self._sync(
                page, self._question_body(q), question=q, origins=source_recordings(q)
            )
        else:
            body = [block("heading_2", "いまの確認は終わりです")]
            if held:
                body.append(
                    block(
                        "toggle",
                        "あとで確認するもの",
                        children=[
                            link(
                                "保留した確認を開く",
                                mapping.get("url")
                                or "https://www.notion.so/"
                                + mapping["id"].replace("-", ""),
                            )
                            for q in held
                            if (mapping := self.store.mapping("question", q["id"]))
                        ]
                        or [block("paragraph", "履歴から保留した確認を開けます。")],
                    )
                )
            self._sync(page, body)
        for q in self._rows():
            mapping = self.store.mapping("question", q["id"])
            if not mapping or mapping.get("version") != q["version"]:
                continue
            if q["state"] in ("pending", "held"):
                body = self._question_body(q)
            else:
                body = [
                    block("heading_2", "回答を受け付けました"),
                    block(
                        "paragraph",
                        "声の登録・会話への反映は、それぞれの処理後に表示します。",
                    ),
                    link("次の確認へ", self._check_url()),
                ]
            self._sync(mapping["id"], body, question=q, origins=source_recordings(q))

    def _frames(self):
        return [
            (row["local_key"], json.loads(row["data"]))
            for row in self.store.db.execute(
                "SELECT local_key,data FROM memory_mappings WHERE scope=? AND kind='ui_frame'",
                (self.store.scope,),
            )
        ]

    def _changed_pages(self, frames):
        setup = self.store.mapping("ui", "enabled") or {}
        metadata = []
        if setup.get("check_id") in frames:
            metadata.append(self._request("GET", "pages/" + setup["check_id"]))
        cursor = (self.store.mapping("ui", "poll_cursor") or {}).get("edit")
        query = {"page_size": 100}
        if cursor:
            try:
                overlap = (
                    (datetime.fromisoformat(cursor) - timedelta(seconds=120))
                    .isoformat(timespec="milliseconds")
                    .replace("+00:00", "Z")
                )
            except ValueError:
                overlap = cursor
            query["filter"] = {
                "timestamp": "last_edited_time",
                "last_edited_time": {"on_or_after": overlap},
            }
        table = self.memory._table("pending")
        metadata.extend(
            self.memory._list(
                "data_sources/" + table["data_source_id"] + "/query", query
            )
        )
        if any(frame.get("profile_person") for frame in frames.values()):
            people = self.memory._table("people")
            metadata.extend(
                self.memory._list(
                    "data_sources/" + people["data_source_id"] + "/query", query
                )
            )
        present = {obj["id"] for obj in metadata}
        for page in frames:
            poll = self.store.mapping("ui_poll", page) or {}
            if (poll.get("pending") or poll.get("settling")) and page not in present:
                metadata.append(self._request("GET", "pages/" + page))
        newest = max(
            [m.get("last_edited_time") or "" for m in metadata] + [cursor or ""]
        )
        changed = []
        for obj in metadata:
            page = obj["id"]
            if page not in frames:
                continue
            frame = frames[page]
            poll = self.store.mapping("ui_poll", page) or {}
            seen = poll.get("edit", frame.get("projected_edit"))
            editor = obj.get("last_edited_by", {}).get("id")
            seen_editor = poll.get(
                "editor",
                frame.get(
                    "projected_editor",
                    (self.store.mapping("ui", "creator") or {}).get("id"),
                ),
            )
            if (
                page == setup.get("check_id")
                or poll.get("pending")
                or poll.get("settling")
                or not obj.get("last_edited_time")
                or obj["last_edited_time"] != seen
                or editor != seen_editor
            ):
                edit = obj.get("last_edited_time")
                try:
                    settling = (
                        time.time() < datetime.fromisoformat(edit).timestamp() + 120
                    )
                except (ValueError, TypeError):
                    settling = True
                changed.append(
                    (
                        page,
                        frame,
                        {"edit": edit, "editor": editor, "settling": settling},
                    )
                )
        return changed, newest

    def _nodes(self, page, origins):
        tree = self._tree(self._children(page, origins), origins)
        result = {}

        def walk(nodes):
            for node in nodes:
                result[node["id"]] = node
                walk(node[node["type"]].get("children", []))

        walk(tree)
        return result

    @ui_locked
    def poll_answers(self):
        answers = {}
        answer_origins = {}
        frames = {
            page: frame
            for page, frame in self._frames()
            if frame.get("phase") == "ready"
            and (frame.get("question_id") or frame.get("profile_person"))
        }
        changed, newest = self._changed_pages(frames)
        for page, frame, edit in changed:
            if frame.get("profile_person"):
                self._poll_profile(page, frame, edit)
                continue
            if frame.get("phase") != "ready" or not frame.get("question_id"):
                continue
            q = self.store.get_question(frame["question_id"])
            if (
                not q
                or q["version"] != frame["question_version"]
                or q["state"] not in ("pending", "held")
                or not self._safe(q)
                or any(not self.store.allowed(rid) for rid in frame["origins"])
            ):
                self.store.map("ui_poll", page, {**edit, "pending": False})
                continue
            nodes = self._nodes(page, frame["origins"])
            checked, scopes = [], []
            valid = True
            for anchor in frame.get("anchors", []):
                obj = nodes.get(anchor["id"], {})
                if (
                    obj.get("archived")
                    or obj.get("in_trash")
                    or obj.get("type") != anchor["type"]
                    or text(obj.get(anchor["type"], {})) != anchor["label"]
                ):
                    valid = False
                    break
            if not valid:
                self.store.map("ui_poll", page, edit)
                continue
            for control in frame["controls"]:
                obj = nodes.get(control["id"], {})
                if (
                    obj.get("archived")
                    or obj.get("in_trash")
                    or obj.get("type") != "to_do"
                    or text(obj.get("to_do", {})) != control["label"]
                ):
                    valid = False
                    break
                if obj["to_do"].get("checked"):
                    (scopes if control["kind"] == "target" else checked).append(control)
            if not valid or len(checked) != 1 or len(scopes) > 1:
                self.store.map("ui_poll", page, edit)
                continue
            action = checked[0]
            person_id, new_person = (
                action.get("person_id"),
                action["kind"] == "new_person",
            )
            answer = action.get("answer", "")
            if person_id:
                person = next(
                    (
                        p
                        for p in self.store.people()
                        if p["id"] == person_id and p["identity_state"] == "confirmed"
                    ),
                    None,
                )
                if not person:
                    continue
                answer = person["name"]
            if action["kind"] in ("input", "new_person"):
                field = "new_name" if new_person else "answer"
                obj = nodes.get(frame["fields"][field], {})
                if (
                    obj.get("type") != "paragraph"
                    or obj.get("archived")
                    or obj.get("in_trash")
                ):
                    continue
                answer = text(obj["paragraph"]).strip()
                if not answer or answer in (NAME_PLACEHOLDER, ANSWER_PLACEHOLDER):
                    continue
            snapshot = FeedbackSnapshot(
                q["id"],
                q["version"],
                answer,
                scopes[0]["target"] if scopes else "current_future",
                True,
                person_id,
                new_person,
            )
            prior = answers.get(q["id"])
            # Conflicting answers on duplicate projections also fail closed.
            answers[q["id"]] = snapshot if prior is None or prior == snapshot else False
            answer_origins.setdefault(q["id"], set()).update(
                set(source_recordings(q)) | set(action.get("origins", []))
            )
            self.store.map("ui_poll", page, {**edit, "pending": True})
            # Checked answers remain pending until the store consumes them. A failed
            # downstream write must see the same action again on the next poll.
        self.store.map("ui", "poll_cursor", {"edit": newest})
        accepted = [value for value in answers.values() if value]
        for snapshot in accepted:
            self.store.map(
                "ui_submission",
                snapshot.question_id,
                {
                    "version": snapshot.question_version,
                    "answer": snapshot.answer,
                    "target": snapshot.target,
                    "origins": sorted(answer_origins[snapshot.question_id]),
                },
            )
        return accepted

    def _poll_profile(self, page, frame, edit):
        if any(not self.store.allowed(r) for r in frame.get("origins", [])):
            return
        nodes = self._nodes(page, frame["origins"])
        selected = []
        for control in frame["controls"]:
            obj = nodes.get(control["id"], {})
            if (
                obj.get("archived")
                or obj.get("in_trash")
                or obj.get("type") != "to_do"
                or text(obj["to_do"]) != control["label"]
            ):
                return
            if obj["to_do"].get("checked"):
                selected.append(control)
        if len(selected) != 1:
            self.store.map("ui_poll", page, edit)
            return
        person = next(
            (
                p
                for p in self.store.people()
                if p["id"] == frame["profile_person"]
                and p["identity_state"] == "confirmed"
            ),
            None,
        )
        if not person:
            return
        action = selected[0]
        name = None
        if action["kind"] == "rename":
            node = nodes.get(frame["fields"]["profile_name"], {})
            if (
                node.get("type") != "paragraph"
                or node.get("archived")
                or node.get("in_trash")
            ):
                return
            name = text(node["paragraph"]).strip()
            if (
                not name
                or name == NAME_PLACEHOLDER
                or len(name) > 80
                or any(c in name for c in "\n\r{}[]")
            ):
                return
        candidates = [
            person.get("identity_source"),
            (person.get("origin_source") or {}).get("recording_id"),
        ]
        candidates.extend(
            row[0]
            for row in self.store.db.execute(
                "SELECT id FROM memory_recordings WHERE scope=? ORDER BY rowid DESC",
                (self.store.scope,),
            )
        )
        record = next(
            (
                record
                for rid in candidates
                if rid
                and (record := self.store.recording(rid))
                and self.store.allowed(rid)
            ),
            None,
        )
        if not record:
            return
        units = self.store.units(record["id"], record["asr_hash"])
        if not units:
            return
        source = {
            "recording_id": record["id"],
            "asr_hash": record["asr_hash"],
            "source_ids": [u["id"] for u in units],
        }
        proposal = {
            "key": "ui-profile:"
            + fingerprint([person["id"], action["kind"], name, source]),
            "source": source,
            "person_id": person["id"],
            "representatives": [],
            "kind": "profile_name" if name else "revoke",
        }
        if name:
            proposal.update(new_name=name, reason="同じ人物の名前の表記を変更します。")
        else:
            proposal.update(
                revoke_samples=[
                    row[0]
                    for row in self.store.db.execute(
                        "SELECT sample_id FROM memory_voice_links WHERE scope=? AND person_id=? AND active=1",
                        (self.store.scope, person["id"]),
                    )
                ],
                revoke_rules=[],
                reason=person["name"] + "の声の登録を取り消します。",
            )
        self.store.freeze_question(proposal)
        self.memory.project_pending()
        self._request(
            "PATCH",
            "blocks/" + action["id"],
            {"to_do": {"checked": False}},
            write=True,
            origins=(record["id"],),
        )
        self.store.map("ui_poll", page, edit)

    def _remove_old_hint(self, page, origins):
        if self.store.mapping("ui_cleaned", page):
            return
        creator = self.store.mapping("ui", "creator")
        if not creator:
            creator = {"id": self._request("GET", "users/me")["id"]}
            self.store.map("ui", "creator", creator)
        for node in self._children(page, origins):
            if (
                node["type"] == "paragraph"
                and text(node["paragraph"]).startswith("訂正を依頼する")
                and node.get("created_by", {}).get("id") == creator["id"]
            ):
                self._request(
                    "PATCH",
                    "blocks/" + node["id"],
                    {"in_trash": True},
                    write=True,
                    origins=origins,
                )
        self.store.map("ui_cleaned", page, {"done": True})

    @ui_locked
    def project_person(self, person, page):
        origins = tuple(
            {f["source"]["recording_id"] for f in person.get("facts", [])}
            | (
                {person["origin_source"]["recording_id"]}
                if person.get("origin_source")
                else set()
            )
        )
        details = []
        labels = {
            "name": "名前",
            "alias": "呼び名",
            "relation": "関係",
            "company": "会社",
            "role": "役割",
            "occupation": "職業",
            "relationship": "関係",
            "job": "仕事",
            "affiliation": "所属",
            "preference": "好み",
            "interest": "関心",
            "situation": "状況",
            "event": "出来事",
            "wish": "希望",
        }
        for fact in person.get("facts", []):
            state = {"confirmed": "確認済み", "rejected": "不採用"}.get(
                fact["state"], "候補"
            )
            period = ""
            if fact.get("valid_from") or fact.get("valid_to"):
                period = (
                    "\n時期："
                    + str(fact.get("valid_from") or "開始時点不明")
                    + "〜"
                    + str(fact.get("valid_to") or "終了時点不明")
                )
            details.append(
                block(
                    "paragraph",
                    labels.get(fact["attribute"], fact["attribute"])
                    + "："
                    + fact["value"]
                    + "（"
                    + state
                    + "）"
                    + period,
                )
            )
            if fact.get("quote"):
                details.append(block("quote", fact["quote"]))
            record = self.store.recording(fact["source"]["recording_id"])
            if record and record.get("notion_url"):
                details.append(link("元の会話ログを開く", record["notion_url"]))
        if person["identity_state"] == "confirmed":
            details.append(
                block(
                    "toggle",
                    "名前を直す",
                    children=[
                        block("paragraph", NAME_PLACEHOLDER, field="profile_name"),
                        block(
                            "to_do",
                            "この名前で訂正を依頼する",
                            control={"kind": "rename", "person_id": person["id"]},
                        ),
                    ],
                )
            )
            if person["voice_state"] == "active":
                details.append(
                    block(
                        "to_do",
                        "声の登録の取り消しを依頼する",
                        control={"kind": "revoke_voice", "person_id": person["id"]},
                    )
                )
        body = []
        question = next(
            (
                q
                for q in self._rows()
                if q.get("person_id") == person["id"]
                and q["state"] in ("pending", "held")
            ),
            None,
        )
        mapping = self.store.mapping("question", question["id"]) if question else None
        if mapping:
            body.append(
                link(
                    "この人を確認する",
                    mapping.get(
                        "url", "https://www.notion.so/" + mapping["id"].replace("-", "")
                    ),
                )
            )
        body.append(
            block(
                "toggle",
                "詳しく見る",
                children=details or [block("paragraph", "まだ情報はありません。")],
            )
        )
        self._remove_old_hint(page["id"], origins)
        self._sync(page["id"], body, origins=origins, profile_person=person["id"])

    @ui_locked
    def project_term(self, rule, page):
        origins = (rule["source"]["recording_id"],) if rule.get("source") else ()
        detail = [
            block("paragraph", "誤認識された表記：" + rule["before"]),
            block("paragraph", self.memory._conditions(rule.get("conditions", {}))),
        ]
        detail.extend(self.memory._request_link())
        self._sync(
            page["id"],
            [block("toggle", "詳しく見る", children=detail)],
            origins=origins,
        )
