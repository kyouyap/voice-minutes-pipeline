"""Standard Notion tables as a projection and version-bound answer inbox."""

from urllib.parse import urlencode, unquote

from .integrations import rich
from .memory_types import FeedbackSnapshot
from .pipeline import Permanent, Retryable, Uncertain

STATES = ["未回答", "保留", "回答受付", "反映中", "反映済み", "一部保留", "再確認"]
TARGETS = {
    "今回と今後": "current_future",
    "今回のみ": "current",
    "該当する過去も": "matching_past",
}
ROOT_TEXT = "録音から育てる人物と用語の記憶。訂正は「確認待ち」で回答し、「反映する」をチェックしてください。人物や用語のページは会話からの情報と確認状態を表示します。"


def text(prop):
    return "".join(
        p.get("plain_text", p.get("text", {}).get("content", ""))
        for p in prop.get("rich_text", prop.get("title", []))
    )


def rt(value):
    return {"rich_text": rich(value)}


def select(value):
    return {"select": {"name": value}}


def options(values):
    return {"select": {"options": [{"name": s} for s in values]}}


def source_recordings(value):
    refs = set()

    def collect(item):
        if isinstance(item, dict):
            if isinstance(item.get("recording_id"), str):
                refs.add(item["recording_id"])
            refs.update(r for r in item.get("matching_past", []) if isinstance(r, str))
            for child in item.values():
                collect(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                collect(child)

    collect(value)
    return tuple(sorted(refs))


class NotionMemory:
    def __init__(self, client, store):
        self.client, self.store = client, store
        self.before_egress = lambda: None

    def ui_enabled(self):
        return bool((self.store.mapping("ui", "enabled") or {}).get("ready"))

    def _ui(self):
        from .notion_ui import SimpleMemoryUI

        return SimpleMemoryUI(self)

    def install_ui(self):
        result = self._ui().install()
        table = self._table("pending")
        source = self._request("GET", "data_sources/" + table["data_source_id"])
        self._configure_views(table, source["properties"])
        self.project_people_and_terms()
        self.refresh_ui()
        return result

    def refresh_ui(self):
        if self.ui_enabled():
            self._ui().refresh()

    def _request(self, *args, recording_ids=(), **kwargs):
        if self.store.scope != "normal":
            raise ValueError("local_notion_forbidden")

        def check():
            self.before_egress()
            if any(not self.store.allowed(r) for r in recording_ids):
                raise Retryable("memory_private_egress")

        return self.client.request(*args, guard=check, **kwargs)

    def _list(self, path, body=None):
        result = []
        cursor = None
        while True:
            if body is None:
                query = dict(start_cursor=cursor) if cursor else {}
                separator = "&" if "?" in path else "?"
                page = self._request(
                    "GET", path + (separator + urlencode(query) if query else "")
                )
            else:
                page = self._request(
                    "POST",
                    path,
                    {**body, **({"start_cursor": cursor} if cursor else {})},
                )
            result.extend(page["results"])
            if not page.get("has_more"):
                return result
            following = page.get("next_cursor")
            if not following or following == cursor:
                raise Permanent("notion_memory_bad_cursor")
            cursor = following

    def _ensure_container(self, key, title, parent, properties=None):
        saved = self.store.mapping("bootstrap", key)
        endpoint = "databases" if properties else "pages"
        if saved and saved.get("id"):
            obj = self._request("GET", endpoint + "/" + saved["id"])
            return self._container_mapping(key, obj, properties)
        children = self._list(f"blocks/{parent}/children")
        kind = "child_database" if properties else "child_page"
        matches = [
            c for c in children if c["type"] == kind and c[kind]["title"] == title
        ]
        if saved:
            matches = [c for c in matches if c["id"] not in saved["baseline"]]
            if len(matches) > 1:
                raise Permanent("notion_memory_ambiguous_create")
            if matches:
                obj = self._request("GET", endpoint + "/" + matches[0]["id"])
                if obj.get("created_by", {}).get("id") != saved["creator"]:
                    raise Permanent("notion_memory_unowned_create")
                return self._container_mapping(key, obj, properties)
            # A lost response is never permission to POST a duplicate after an empty read.
            if saved["phase"] == "sending":
                raise Uncertain("notion_memory_create_unconfirmed", delay=300)
        elif matches:
            raise Permanent("notion_memory_title_collision")
        creator = self._request("GET", "users/me")["id"]
        intent = {
            "phase": "prepared",
            "baseline": [c["id"] for c in children],
            "creator": creator,
            "parent": parent,
            "title": title,
        }
        self.store.map("bootstrap", key, intent)
        body = {"parent": {"type": "page_id", "page_id": parent}}
        if properties:
            body.update(
                title=rich(title),
                is_inline=True,
                initial_data_source={"properties": properties},
            )
        else:
            body.update(
                properties={"title": {"title": rich(title)}},
                children=[
                    {
                        "object": "block",
                        "type": "paragraph",
                        "paragraph": {"rich_text": rich(ROOT_TEXT)},
                    }
                ],
            )
        self.store.map("bootstrap", key, {**intent, "phase": "sending"})
        try:
            obj = self._request("POST", endpoint, body, write=True)
        except Retryable as error:
            if not isinstance(error, Uncertain):
                self.store.map("bootstrap", key, intent)
            raise
        # Persist its ID before any further request can fail.
        self.store.map(
            "bootstrap",
            key,
            {"id": obj["id"], "url": obj.get("url"), "phase": "created"},
        )
        obj = self._request("GET", endpoint + "/" + obj["id"])
        return self._container_mapping(key, obj, properties)

    def _container_mapping(self, key, obj, properties):
        mapping = {
            "id": obj["id"],
            "url": obj.get(
                "url", "https://www.notion.so/" + obj["id"].replace("-", "")
            ),
        }
        if properties:
            sources = obj.get("data_sources", [])
            if len(sources) != 1:
                raise Permanent("notion_memory_source_ambiguous")
            mapping["data_source_id"] = sources[0]["id"]
            ds = self._request("GET", "data_sources/" + sources[0]["id"])
            for name, expected in properties.items():
                actual = ds["properties"].get(name)
                expected_type = next(iter(expected))
                if not actual or actual.get("type") != expected_type:
                    raise Permanent("notion_memory_schema_mismatch")
            self.store.map("bootstrap", key, mapping)
            self._configure_views(mapping, ds["properties"])
        self.store.map("bootstrap", key, mapping)
        return mapping

    def _configure_views(self, mapping, properties):
        # Current public Notion view API; use property IDs returned by the data source.
        views = self._list("views?" + urlencode({"database_id": mapping["id"]}))
        for item in views:
            view = (
                item
                if "configuration" in item
                else self._request("GET", "views/" + item["id"])
            )
            if view.get("configuration", {}).get("type") != "table":
                continue
            priority = [
                "確認内容",
                "名前",
                "正式表記",
                "対象の会話",
                "抜粋",
                "候補",
                "理由",
                "回答",
                "反映する",
                "反映先",
                "状態",
                "結果",
            ]
            ordered = sorted(
                properties,
                key=lambda n: priority.index(n) if n in priority else len(priority),
            )
            visible = (
                {"確認内容", "状態", "対象の会話", "名前", "声の登録", "正式表記"}
                if self.ui_enabled()
                else set(properties) - {"管理キー", "質問版"}
            )
            configuration = {
                **view["configuration"],
                "wrap_cells": True,
                "properties": [
                    {
                        "property_id": p["id"],
                        "visible": name in visible,
                        "wrap": True,
                    }
                    for name in ordered
                    for p in [properties[name]]
                ],
            }
            self._request(
                "PATCH",
                "views/" + view["id"],
                {"configuration": configuration},
                write=True,
            )
            reread = self._request("GET", "views/" + view["id"])
            hidden = {
                unquote(p["id"]) for n, p in properties.items() if n not in visible
            }
            values = {
                unquote(p["property_id"]): p.get("visible", True)
                for p in reread["configuration"]["properties"]
            }
            if any(values.get(pid, True) for pid in hidden):
                raise Permanent("notion_memory_view_unverified")

    def bootstrap(self, parent_page_id):
        if not (self.store.mapping("bootstrap", "root") or {}).get("id"):
            self._request("GET", "pages/" + parent_page_id)
        conversation = self.client.cfg.data_source_id
        self._request("GET", "data_sources/" + conversation)
        root = self._ensure_container("root", "会話の記憶", parent_page_id)
        management = {"管理キー": {"rich_text": {}}}
        people = self._ensure_container(
            "people",
            "人物",
            root["id"],
            {
                "名前": {"title": {}},
                "プロフィール": {"rich_text": {}},
                "確認状態": options(["候補", "確認済み"]),
                "声の登録": options(["未登録", "採用済み", "品質待ち", "失効"]),
                **management,
            },
        )
        terms = self._ensure_container(
            "terms",
            "用語",
            root["id"],
            {
                "正式表記": {"title": {}},
                "誤認識": {"rich_text": {}},
                "適用条件": {"rich_text": {}},
                "確認状態": options(["候補", "確認済み", "失効"]),
                **management,
            },
        )

        def relation(ds):
            return {
                "relation": {
                    "data_source_id": ds,
                    "type": "single_property",
                    "single_property": {},
                }
            }

        pending = self._ensure_container(
            "pending",
            "確認待ち",
            root["id"],
            {
                "確認内容": {"title": {}},
                "種類": options(["人物", "用語", "人物情報", "訂正依頼"]),
                "対象の会話": relation(conversation),
                "人物": relation(people["data_source_id"]),
                "用語": relation(terms["data_source_id"]),
                "抜粋": {"rich_text": {}},
                "候補": {"rich_text": {}},
                "理由": {"rich_text": {}},
                "適用条件": {"rich_text": {}},
                "回答": {"rich_text": {}},
                "反映先": options(list(TARGETS)),
                "反映する": {"checkbox": {}},
                "状態": options(STATES),
                "人物の反映": options(["未処理", "確認済み", "保留"]),
                "声の採用": options(["未処理", "採用済み", "品質待ち", "不要", "失効"]),
                "ページ反映": options(["未処理", "反映中", "反映済み", "保留"]),
                "結果": {"rich_text": {}},
                "質問版": {"rich_text": {}},
                **management,
            },
        )
        return {"root": root, "pending": pending, "people": people, "terms": terms}

    def _table(self, kind):
        value = self.store.mapping("bootstrap", kind)
        if not value or "data_source_id" not in value:
            raise Permanent("notion_memory_setup_required")
        return value

    def _row(self, table, key, properties, children=None, *, recording_ids=()):
        ds = self._table(table)["data_source_id"]
        rows = self._list(
            f"data_sources/{ds}/query",
            {
                "filter": {"property": "管理キー", "rich_text": {"equals": key}},
                "page_size": 100,
            },
        )
        if len(rows) > 1:
            raise Permanent("notion_memory_duplicate_row")
        if rows:
            return rows[0], False
        prior = self.store.mapping("row_intent", key)
        if prior and prior.get("id"):
            row = self._request("GET", "pages/" + prior["id"])
            if (
                row.get("in_trash")
                or row.get("archived")
                or text(row["properties"].get("管理キー", {})) != key
            ):
                raise Permanent("notion_memory_row_changed")
            return row, False
        if prior and prior["phase"] == "sending":
            raise Uncertain("notion_memory_row_unconfirmed", delay=300)
        self.store.map("row_intent", key, {"phase": "sending", "table": table})
        try:
            row = self._request(
                "POST",
                "pages",
                {
                    "parent": {"type": "data_source_id", "data_source_id": ds},
                    "properties": {**properties, "管理キー": rt(key)},
                    **({"children": children} if children else {}),
                },
                write=True,
                recording_ids=recording_ids,
            )
        except Retryable as error:
            if not isinstance(error, Uncertain):
                self.store.map("row_intent", key, {"phase": "prepared", "table": table})
            raise
        self.store.map(
            "row_intent", key, {"phase": "created", "id": row["id"], "table": table}
        )
        reread = self._request("GET", "pages/" + row["id"])
        if text(reread["properties"]["管理キー"]) != key:
            raise Permanent("notion_memory_row_unverified")
        return reread, True

    def _request_link(self):
        table = self._table("pending")
        return [
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [
                        {
                            "type": "text",
                            "text": {
                                "content": "訂正を依頼する",
                                "link": {"url": table["url"]},
                            },
                        },
                        {
                            "type": "text",
                            "text": {
                                "content": "：確認待ちで新しい行を作り、種類を訂正依頼にして、対象の会話と訂正内容を入力してください。"
                            },
                        },
                    ]
                },
            }
        ]

    def project_pending(self, limit=100):
        if self.store.scope != "normal":
            return {"projected": 0}
        projected = 0
        processed = 0
        for question in self.store.questions():
            origins = source_recordings(question)
            if any(not self.store.allowed(r) for r in origins):
                continue
            key = question["id"] + ":" + question["version"]
            record = self.store.recording(question["source"]["recording_id"])
            known = self.store.mapping("question", question["id"]) or {}
            person = self.store.mapping("person", question.get("person_id", ""))
            person_page = person["id"] if person else None
            if (
                known.get("version") == question["version"]
                and "projected_source_page" in known
                and known["projected_source_page"] == record.get("notion_id")
                and known.get("projected_person") == person_page
            ):
                continue
            if processed >= limit:
                break
            processed += 1
            kind = question["kind"]
            before = question.get("rule", {}).get("before", "")
            title = {
                "person": "この発言をした人を確認したい",
                "fact": "人物の情報を確認したい",
                "profile_name": "人物の名前の表記を変更したい",
                "revoke": "登録した情報を取り消したい",
            }.get(kind, f"「{before}」の表記・意味を確認したい")
            facts = question.get(
                "facts", [question["fact"]] if question.get("fact") else []
            )
            candidates = question.get("candidates", []) or question.get("choices", {})
            if facts:
                candidates = [f["value"] for f in facts]
            properties = {
                "確認内容": {"title": rich(title)},
                "種類": select(
                    {"person": "人物", "word": "用語"}.get(kind, "人物情報")
                ),
                "抜粋": rt(
                    "\n\n".join(
                        (
                            "前の発言（参考）：" + r["context_before"] + "\n"
                            if r.get("context_before")
                            else ""
                        )
                        + ("確認対象：" if kind == "person" else "")
                        + r["text"]
                        + (
                            "\n次の発言（参考）：" + r["context_after"]
                            if r.get("context_after")
                            else ""
                        )
                        for r in question.get("representatives", [])
                    )
                ),
                "候補": rt(" / ".join(candidates)),
                "理由": rt(question.get("reason", "")),
                "適用条件": rt(
                    self._conditions(question.get("conditions", {}))
                    + (
                        "\n過去の対象："
                        + str(len(question["matching_past"]))
                        + "件。対象の抜粋：\n"
                        + "\n".join(
                            e["text"][:160]
                            for e in question.get("matching_past_evidence", [])[:10]
                        )
                        if question.get("matching_past")
                        else ""
                    )
                ),
                "回答": rt(""),
                "反映先": select("今回と今後"),
                "反映する": {"checkbox": False},
                "状態": select("保留" if question["state"] == "held" else "未回答"),
                "質問版": rt(question["version"]),
            }
            if record.get("notion_id"):
                properties["対象の会話"] = {"relation": [{"id": record["notion_id"]}]}
            if person:
                properties["人物"] = {"relation": [{"id": person["id"]}]}
            row, created = self._row(
                "pending",
                key,
                properties,
                recording_ids=origins,
            )
            missing_relations = {
                name: properties[name]
                for name in ("対象の会話", "人物")
                if name in properties
                and not row["properties"].get(name, {}).get("relation")
            }
            if not created and missing_relations:
                self._request(
                    "PATCH",
                    "pages/" + row["id"],
                    {"properties": missing_relations},
                    write=True,
                    recording_ids=origins,
                )
            mapping = self.store.mapping("question", question["id"]) or {"versions": {}}
            mapping["versions"][question["version"]] = row["id"]
            mapping["id"] = row["id"]
            mapping["url"] = row["url"]
            mapping["version"] = question["version"]
            mapping.pop("projected_source_page", None)
            self.store.map("question", question["id"], mapping)
            # Each displayed version keeps its quotes permanently; a stale answer cannot drift to new audio.
            for old_version, old_id in mapping["versions"].items():
                if old_version != question["version"]:
                    self._request(
                        "PATCH",
                        "pages/" + old_id,
                        {
                            "properties": {
                                "状態": select("再確認"),
                                "結果": rt(
                                    "解析や適用条件が更新されました。この行の回答は新しい発言へ自動反映しません。最新の確認行を使ってください。"
                                ),
                            }
                        },
                        write=True,
                        recording_ids=origins,
                    )
            mapping["projected_source_page"] = record.get("notion_id")
            mapping["projected_person"] = person_page
            self.store.map("question", question["id"], mapping)
            projected += int(created)
        return {"projected": projected}

    def _conditions(self, value):
        labels = {
            "contains": "この文脈を含む発言",
            "company_id": "対象の会社",
            "person_id": "対象の人物",
            "meaning": "確認した意味",
        }
        people = {p["id"]: p["name"] for p in self.store.people()}
        human = []
        for key, item in value.items():
            if key not in labels:
                continue
            if key == "person_id":
                item = people.get(item, "今回確認した人物")
            if key == "company_id":
                item = "今回確認した会社で使われる場合"
            human.append(labels[key] + "：" + str(item))
        return "\n".join(human) or "今回の抜粋と同じ意味で使われる場合。"

    def poll_answers(self, now):
        self.requests = []
        if self.store.scope != "normal":
            return []
        ui_answers = self._ui().poll_answers() if self.ui_enabled() else []
        last = self.store.mapping("poll", "last")
        interval = getattr(self.client.cfg, "memory_poll_seconds", 300)
        if last and now < last["at"] + interval:
            return ui_answers
        ds = self._table("pending")["data_source_id"]
        rows = self._list(
            f"data_sources/{ds}/query",
            {
                "filter": {"property": "反映する", "checkbox": {"equals": True}},
                "page_size": 100,
            },
        )
        snapshots = []
        for row in rows:
            props = row["properties"]
            key = text(props.get("管理キー", {}))
            version = text(props.get("質問版", {}))
            if ":" not in key:
                if props.get("種類", {}).get("select", {}).get("name") == "訂正依頼":
                    self.requests.append(row)
                continue
            qid, key_version = key.rsplit(":", 1)
            question = self.store.get_question(qid, version=version)
            mapping = self.store.mapping("question", qid)
            if (
                not question
                or key_version != version
                or not mapping
                or mapping["versions"].get(version) != row["id"]
            ):
                continue
            target = TARGETS.get(
                props.get("反映先", {}).get("select", {}).get("name", "今回と今後")
            )
            if target is None:
                continue
            snapshots.append(
                FeedbackSnapshot(
                    qid, version, text(props.get("回答", {})), target, True
                )
            )
        self.store.map("poll", "last", {"at": now})
        ui_ids = {s.question_id for s in ui_answers}
        return ui_answers + [s for s in snapshots if s.question_id not in ui_ids]

    def request_result(self, row, message):
        # Only machine-owned fields; leave the user's request and scope untouched.
        self._request(
            "PATCH",
            "pages/" + row["id"],
            {"properties": {"状態": select("再確認"), "結果": rt(message)}},
            write=True,
        )

    def project_people_and_terms(self, refs=()):
        if self.store.scope != "normal":
            return {"people": 0, "terms": 0}
        count = {"people": 0, "terms": 0}
        for person in self.store.people():
            if (
                refs
                and person["id"] not in refs
                and "person:" + person["id"] not in refs
            ):
                continue
            labels = {
                "name": "名前",
                "alias": "呼び名",
                "relation": "関係",
                "relationship": "関係",
                "company": "会社",
                "job": "仕事",
                "role": "役割",
                "occupation": "職業",
                "preference": "好み",
                "interest": "関心",
                "situation": "状況",
                "event": "出来事",
                "wish": "希望",
            }
            profile = []
            for fact in person["facts"]:
                state = {"confirmed": "確認済み", "rejected": "不採用"}.get(
                    fact["state"], "候補"
                )
                period = (
                    (
                        "\n時期："
                        + str(fact.get("valid_from") or "開始時点不明")
                        + "〜"
                        + str(fact.get("valid_to") or "終了時点不明")
                    )
                    if fact.get("valid_from") or fact.get("valid_to")
                    else ""
                )
                quote = "\n根拠：「" + fact["quote"] + "」" if fact.get("quote") else ""
                profile.extend(
                    rich(
                        f"{labels.get(fact['attribute'], fact['attribute'])}：{fact['value']}（{state}）{period}{quote}\n"
                    )
                )
                source = self.store.recording(fact["source"]["recording_id"])
                if source and source.get("notion_url"):
                    profile.append(
                        {
                            "type": "text",
                            "text": {
                                "content": "元の会話を開く",
                                "link": {"url": source["notion_url"]},
                            },
                        }
                    )
                profile.extend(rich("\n\n"))
            if not profile:
                profile = rich("会話から分かる情報を少しずつ追加します。")
            properties = {
                "名前": {"title": rich(person["name"])},
                "プロフィール": {"rich_text": [] if self.ui_enabled() else profile},
                "確認状態": select(
                    "確認済み" if person["identity_state"] == "confirmed" else "候補"
                ),
                "声の登録": select(
                    {
                        "active": "採用済み",
                        "rejected": "品質待ち",
                        "revoked": "失効",
                    }.get(person["voice_state"], "未登録")
                ),
            }
            origin = (
                person.get("identity_source")
                or self.store.db.execute(
                    "SELECT origin FROM memory_people WHERE scope=? AND id=?",
                    ("normal", person["id"]),
                ).fetchone()[0]
            )
            if person.get("is_owner"):
                origin = None
            origins = tuple(
                {f["source"]["recording_id"] for f in person["facts"]}
                | ({origin} if origin else set())
            )
            row, created = self._row(
                "people",
                "person:" + person["id"],
                properties,
                self._request_link(),
                recording_ids=origins,
            )
            if not created:
                self._request(
                    "PATCH",
                    "pages/" + row["id"],
                    {"properties": properties},
                    write=True,
                    recording_ids=origins,
                )
            self.store.map("person", person["id"], {"id": row["id"], "url": row["url"]})
            if self.ui_enabled():
                self._ui().project_person(person, row)
            count["people"] += 1
        for rule in self.store.rules():
            if refs and rule["id"] not in refs and "rule:" + rule["id"] not in refs:
                continue
            props = {
                "正式表記": {"title": rich(rule["after"])},
                "誤認識": rt(rule["before"]),
                "適用条件": rt(self._conditions(rule.get("conditions", {}))),
                "確認状態": select("確認済み" if rule.get("confirmed") else "候補"),
            }
            origins = (rule["source"]["recording_id"],) if rule.get("source") else ()
            row, created = self._row(
                "terms",
                "rule:" + rule["id"],
                props,
                self._request_link(),
                recording_ids=origins,
            )
            if not created:
                self._request(
                    "PATCH",
                    "pages/" + row["id"],
                    {"properties": props},
                    write=True,
                    recording_ids=origins,
                )
            self.store.map("rule", rule["id"], {"id": row["id"], "url": row["url"]})
            if self.ui_enabled():
                self._ui().project_term(rule, row)
            count["terms"] += 1
        return count

    def set_result(self, question_id, result):
        question = self.store.get_question(question_id)
        if not question:
            return
        version = result["question_version"]
        mapping = self.store.mapping("question", question_id)
        if not mapping or version not in mapping["versions"]:
            return
        page_id = mapping["versions"][version]
        row = self._request("GET", "pages/" + page_id)
        props = row["properties"]
        submission = self.store.mapping("ui_submission", question_id) or {}
        mirror = self.store.mapping("ui_mirror", page_id) or {}
        remote_answer = text(props.get("回答", {}))
        remote_target = TARGETS.get(
            props.get("反映先", {}).get("select", {}).get("name")
        )
        unchanged_mirror = (
            remote_answer == mirror.get("answer")
            and remote_target == mirror.get("target")
            if mirror.get("version") == version
            else not remote_answer and remote_target == "current_future"
        )
        submission_matches = (
            self.ui_enabled()
            and submission.get("version") == version
            and "answer" in result
            and submission.get("answer") == result["answer"]
            and submission.get("target") == result.get("target")
        )
        native = submission_matches and unchanged_mirror
        if text(props.get("質問版", {})) != version or (
            "answer" in result
            and text(props.get("回答", {})) != result["answer"]
            and not native
        ):
            return
        if (
            "target" in result
            and TARGETS.get(props.get("反映先", {}).get("select", {}).get("name"))
            != result["target"]
            and not native
        ):
            return
        state = {
            "accepted": "回答受付",
            "working": "反映中",
            "applied": "反映済み",
            "partial": "一部保留",
            "held": "保留",
            "reconfirm": "再確認",
        }.get(result["state"], "一部保留")
        machine = {"状態": select(state), "結果": rt(result.get("message", ""))}
        if native:
            machine.update(
                {
                    "回答": rt(submission["answer"]),
                    "反映先": select(
                        next(
                            label
                            for label, target in TARGETS.items()
                            if target == submission["target"]
                        )
                    ),
                }
            )
        if result.get("person_state"):
            machine["人物の反映"] = select(
                "確認済み" if result["person_state"] == "confirmed" else "保留"
            )
        if result.get("voice_state"):
            machine["声の採用"] = select(
                {
                    "active": "採用済み",
                    "rejected": "品質待ち",
                    "revoked": "失効",
                    "unneeded": "不要",
                }.get(result["voice_state"], "未処理")
            )
        if result.get("page_state"):
            machine["ページ反映"] = select(
                {"applied": "反映済み", "working": "反映中"}.get(
                    result["page_state"], "保留"
                )
            )
        self._request(
            "PATCH",
            "pages/" + page_id,
            {"properties": machine},
            write=True,
            recording_ids=tuple(
                set(source_recordings(question))
                | (set(submission.get("origins", [])) if submission_matches else set())
            ),
        )
        reread = self._request("GET", "pages/" + page_id)
        if any(
            reread["properties"][name]["select"]["name"] != value["select"]["name"]
            for name, value in machine.items()
            if "select" in value
        ):
            raise Uncertain("notion_memory_result_unverified")
        if submission_matches:
            actual_answer = text(reread["properties"].get("回答", {}))
            actual_target = TARGETS.get(
                reread["properties"].get("反映先", {}).get("select", {}).get("name")
            )
            if (
                actual_answer != submission["answer"]
                or actual_target != submission["target"]
            ):
                raise Uncertain("notion_memory_native_mirror_unverified")
            self.store.map("ui_mirror", page_id, submission)
