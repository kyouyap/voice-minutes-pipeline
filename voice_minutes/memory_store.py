"""Scoped SQLite truth for people, raw evidence, answers and replayable work.

Notion and the native voice database are projections/side effects, never part
of this database transaction. Immutable question versions bind human answers.
"""

import contextlib
import dataclasses
import hashlib
import json
import sqlite3
import time
import uuid

from .memory_types import FeedbackSnapshot, SourceRef, check_scope


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def migrate(db):
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='memory_questions'"
    ).fetchone():
        return
    if db.in_transaction:
        raise RuntimeError("memory_migration_requires_idle_connection")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS private_intents(id TEXT PRIMARY KEY);
    CREATE TABLE memory_people(scope TEXT NOT NULL,id TEXT NOT NULL,data TEXT NOT NULL,
        origin TEXT,PRIMARY KEY(scope,id));
    CREATE TABLE memory_facts(scope TEXT NOT NULL,id TEXT NOT NULL,person_id TEXT NOT NULL,
        data TEXT NOT NULL,origin TEXT NOT NULL,PRIMARY KEY(scope,id));
    CREATE TABLE memory_recordings(scope TEXT NOT NULL,id TEXT NOT NULL,asr_hash TEXT NOT NULL,
        analysis_hash TEXT NOT NULL DEFAULT '',data TEXT NOT NULL,PRIMARY KEY(scope,id));
    CREATE TABLE memory_sources(scope TEXT NOT NULL,recording_id TEXT NOT NULL,asr_hash TEXT NOT NULL,
        source_id TEXT NOT NULL,data TEXT NOT NULL,text TEXT NOT NULL,
        PRIMARY KEY(scope,recording_id,asr_hash,source_id));
    CREATE TABLE memory_questions(scope TEXT NOT NULL,id TEXT NOT NULL,logical_key TEXT NOT NULL,
        version TEXT NOT NULL,state TEXT NOT NULL,recording_id TEXT NOT NULL,
        PRIMARY KEY(scope,id),UNIQUE(scope,logical_key));
    CREATE TABLE memory_question_versions(scope TEXT NOT NULL,question_id TEXT NOT NULL,
        version TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(scope,question_id,version));
    CREATE TABLE memory_feedback(scope TEXT NOT NULL,id TEXT NOT NULL,question_id TEXT NOT NULL,
        question_version TEXT NOT NULL,data TEXT NOT NULL,created_at REAL NOT NULL,
        PRIMARY KEY(scope,id));
    CREATE TABLE memory_outbox(scope TEXT NOT NULL,id TEXT NOT NULL,kind TEXT NOT NULL,
        state TEXT NOT NULL,payload TEXT NOT NULL,result TEXT NOT NULL DEFAULT '{}',
        next_attempt REAL NOT NULL DEFAULT 0,attempts INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(scope,id));
    CREATE TABLE memory_revisions(scope TEXT NOT NULL,id TEXT NOT NULL,recording_id TEXT NOT NULL,
        state TEXT NOT NULL,data TEXT NOT NULL,result TEXT NOT NULL DEFAULT '{}',
        next_attempt REAL NOT NULL DEFAULT 0,PRIMARY KEY(scope,id));
    CREATE TABLE memory_decisions(scope TEXT NOT NULL,recording_id TEXT NOT NULL,
        asr_hash TEXT NOT NULL,source_id TEXT NOT NULL,data TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY(scope,recording_id,asr_hash,source_id));
    CREATE TABLE memory_rules(scope TEXT NOT NULL,id TEXT NOT NULL,data TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(scope,id));
    CREATE TABLE memory_edits(scope TEXT NOT NULL,recording_id TEXT NOT NULL,asr_hash TEXT NOT NULL,
        id TEXT NOT NULL,data TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY(scope,recording_id,asr_hash,id));
    CREATE TABLE memory_dependencies(scope TEXT NOT NULL,ref TEXT NOT NULL,recording_id TEXT NOT NULL,
        artifact TEXT NOT NULL,manual INTEGER NOT NULL,active INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY(scope,ref,recording_id,artifact));
    CREATE TABLE memory_mappings(scope TEXT NOT NULL,kind TEXT NOT NULL,local_key TEXT NOT NULL,
        data TEXT NOT NULL,PRIMARY KEY(scope,kind,local_key));
    CREATE TABLE memory_voice_links(scope TEXT NOT NULL,feedback_id TEXT NOT NULL,sample_id TEXT NOT NULL,
        person_id TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY(scope,feedback_id,sample_id));
    CREATE INDEX memory_sources_text ON memory_sources(scope,recording_id,asr_hash);
    CREATE INDEX memory_dependencies_ref ON memory_dependencies(scope,ref,active);
    """)


class MemoryStore:
    def __init__(self, db: sqlite3.Connection, *, scope):
        self.scope = check_scope(scope)
        self.db = db
        migrate(db)
        self.db.row_factory = sqlite3.Row

    @contextlib.contextmanager
    def transaction(self):
        name = "memory_" + uuid.uuid4().hex
        self.db.execute("SAVEPOINT " + name)
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK TO " + name)
            self.db.execute("RELEASE " + name)
            raise
        else:
            self.db.execute("RELEASE " + name)

    def allowed(self, recording_id):
        return (
            self.scope == "local"
            or not self.db.execute(
                "SELECT 1 FROM private_intents WHERE id=?", (recording_id,)
            ).fetchone()
        )

    def index_recording(
        self, recording_id, asr_hash, units, *, analysis_hash="", **data
    ):
        if not self.allowed(recording_id):
            raise ValueError("private_memory_recording")
        with self.transaction():
            self.db.execute(
                "INSERT INTO memory_recordings VALUES(?,?,?,?,?) ON CONFLICT(scope,id) "
                "DO UPDATE SET asr_hash=excluded.asr_hash,analysis_hash=excluded.analysis_hash,data=excluded.data",
                (self.scope, recording_id, asr_hash, analysis_hash, encoded(data)),
            )
            for unit in units:
                existing = self.db.execute(
                    "SELECT data FROM memory_sources WHERE scope=? AND recording_id=? "
                    "AND asr_hash=? AND source_id=?",
                    (self.scope, recording_id, asr_hash, unit["id"]),
                ).fetchone()
                if existing and existing[0] != encoded(unit):
                    raise ValueError("immutable_source_conflict")
                self.db.execute(
                    "INSERT OR IGNORE INTO memory_sources VALUES(?,?,?,?,?,?)",
                    (
                        self.scope,
                        recording_id,
                        asr_hash,
                        unit["id"],
                        encoded(unit),
                        unit["text"],
                    ),
                )

    def recording(self, recording_id):
        if not self.allowed(recording_id):
            return None
        row = self.db.execute(
            "SELECT * FROM memory_recordings WHERE scope=? AND id=?",
            (self.scope, recording_id),
        ).fetchone()
        return {**dict(row), **json.loads(row["data"])} if row else None

    def units(self, recording_id, asr_hash):
        if not self.allowed(recording_id):
            return []
        return [
            json.loads(r[0])
            for r in self.db.execute(
                "SELECT data FROM memory_sources WHERE scope=? "
                "AND recording_id=? AND asr_hash=? ORDER BY source_id",
                (self.scope, recording_id, asr_hash),
            )
        ]

    def _source(self, source):
        source = dataclasses.asdict(source) if isinstance(source, SourceRef) else source
        row = self.recording(source["recording_id"])
        known = {
            u["id"] for u in self.units(source["recording_id"], source["asr_hash"])
        }
        if (
            not row
            or row["asr_hash"] != source["asr_hash"]
            or not source["source_ids"]
            or not set(source["source_ids"]) <= known
        ):
            raise ValueError("unknown_or_stale_memory_source")
        return source

    def ensure_owner(self, name):
        pid = "owner-" + fingerprint(self.scope)[:24]
        if not self.db.execute(
            "SELECT 1 FROM memory_people WHERE scope=? AND id=?", (self.scope, pid)
        ).fetchone():
            with self.transaction():
                self.db.execute(
                    "INSERT INTO memory_people VALUES(?,?,?,NULL)",
                    (
                        self.scope,
                        pid,
                        encoded(
                            {
                                "name": name,
                                "aliases": [],
                                "is_owner": True,
                                "identity_state": "confirmed",
                                "voice_state": "unregistered",
                            }
                        ),
                    ),
                )
        return pid

    def put_person_candidate(self, source: SourceRef, data: dict):
        source = self._source(source)
        pid = "person-" + fingerprint([self.scope, source, data.get("track_id")])[:24]
        value = {
            k: v
            for k, v in data.items()
            if k in ("track_id", "display_name", "candidate_names", "reason")
        }
        value.update(
            name=data.get("display_name", "会話の相手"),
            aliases=[],
            identity_state="candidate",
            voice_state="unregistered",
        )
        # Never merge people by name or let an extraction override a confirmed identity.
        with self.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO memory_people VALUES(?,?,?,?)",
                (self.scope, pid, encoded(value), source["recording_id"]),
            )
        return pid

    def people(self):
        result = []
        for row in self.db.execute(
            "SELECT * FROM memory_people WHERE scope=? ORDER BY rowid", (self.scope,)
        ):
            value = json.loads(row["data"])
            origin = value.get("identity_source") or row["origin"]
            if origin and not value.get("is_owner") and not self.allowed(origin):
                continue
            facts = [
                json.loads(f["data"])
                for f in self.db.execute(
                    "SELECT * FROM memory_facts WHERE scope=? "
                    "AND person_id=? ORDER BY rowid",
                    (self.scope, row["id"]),
                )
                if self.allowed(f["origin"])
            ]
            result.append(
                {
                    "id": row["id"],
                    **value,
                    "facts": facts,
                    "origin_source": {"recording_id": origin}
                    if origin and not value.get("is_owner")
                    else None,
                }
            )
        return result

    def add_fact(self, person_id, data):
        if person_id not in {p["id"] for p in self.people()}:
            raise ValueError("unknown_person")
        source = self._source(data["source"])
        if data.get("state", "candidate") not in ("candidate", "confirmed"):
            raise ValueError("invalid_fact_state")
        value = {**data, "state": data.get("state", "candidate")}
        fact_id = "fact-" + fingerprint([person_id, value])[:24]
        with self.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO memory_facts VALUES(?,?,?,?,?)",
                (
                    self.scope,
                    fact_id,
                    person_id,
                    encoded(value),
                    source["recording_id"],
                ),
            )
        return fact_id

    def freeze_question(self, data):
        source = self._source(data["source"])
        pid = data.get("person_id")
        if pid and pid not in {p["id"] for p in self.people()}:
            raise ValueError("unknown_person")
        key = data["key"]
        version = fingerprint(data)
        qid = "question-" + fingerprint([self.scope, key])[:24]
        with self.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO memory_question_versions VALUES(?,?,?,?)",
                (self.scope, qid, version, encoded(data)),
            )
            self.db.execute(
                "INSERT INTO memory_questions VALUES(?,?,?,?,?,?) ON CONFLICT(scope,id) "
                "DO UPDATE SET version=excluded.version,state=CASE WHEN memory_questions.version=excluded.version "
                "THEN memory_questions.state ELSE 'pending' END",
                (self.scope, qid, key, version, "pending", source["recording_id"]),
            )
        return qid

    def get_question(self, qid, *, version=None):
        row = self.db.execute(
            "SELECT * FROM memory_questions WHERE scope=? AND id=?", (self.scope, qid)
        ).fetchone()
        if not row or not self.allowed(row["recording_id"]):
            return None
        value = self.db.execute(
            "SELECT data FROM memory_question_versions WHERE scope=? AND question_id=? "
            "AND version=?",
            (self.scope, qid, version or row["version"]),
        ).fetchone()
        return (
            {
                **json.loads(value[0]),
                "id": qid,
                "version": version or row["version"],
                "state": row["state"],
            }
            if value
            else None
        )

    def questions(self):
        return [
            q
            for row in self.db.execute(
                "SELECT id FROM memory_questions WHERE scope=? ORDER BY rowid",
                (self.scope,),
            )
            if (q := self.get_question(row[0])) is not None
        ]

    def _resolve_answer(
        self, question, answer, feedback_id, *, person_id=None, new_person=False
    ):
        people = {p["id"]: p for p in self.people()}
        if person_id is not None:
            selected = people.get(person_id)
            if new_person or not selected or selected["identity_state"] != "confirmed":
                raise ValueError("invalid_person_selection")
            return person_id, selected["name"]
        explicit_new = new_person or answer in question.get("new_person_answers", {})
        if answer in question.get("new_person_answers", {}):
            answer = question["new_person_answers"][answer]
        owners = [p for p in people.values() if p.get("is_owner")]
        if (
            not explicit_new
            and answer
            in (
                "自分",
                "自分です",
                "本人",
                "本人です",
                "私",
                "私です",
                "僕",
                "僕です",
                "俺",
                "俺です",
            )
            and len(owners) == 1
        ):
            return owners[0]["id"], owners[0]["name"]
        choices = question.get("choices", {})
        if not explicit_new and answer in choices:
            pid = choices[answer]
            if pid not in people:
                raise ValueError("stale_person_choice")
            return pid, people[pid]["name"]
        exact = [
            p
            for p in people.values()
            if not explicit_new and p["id"] in choices.values() and p["name"] == answer
        ]
        if len(exact) == 1:
            return exact[0]["id"], exact[0]["name"]
        original = people[question["person_id"]]
        suggestion = question.get("suggested_name")
        if suggestion and answer in (
            "はい",
            "合っている",
            "合っています",
            suggestion + "で合っている",
            suggestion + "で合っています",
        ):
            answer = suggestion
        if not answer or len(answer) > 80 or any(c in answer for c in "\n\r{}[]"):
            raise ValueError("person_answer_requires_short_name")
        if (
            not explicit_new
            and original["identity_state"] == "confirmed"
            and original["name"] == answer
        ):
            return original["id"], answer
        if not explicit_new and any(
            p["identity_state"] == "confirmed" and p["name"] == answer
            for p in people.values()
        ):
            raise ValueError("person_choice_refresh_required")
        if original["identity_state"] == "confirmed" and (
            original["name"] != answer or explicit_new
        ):
            pid = "person-" + feedback_id[-24:]
            self.db.execute(
                "INSERT OR IGNORE INTO memory_people VALUES(?,?,?,?)",
                (
                    self.scope,
                    pid,
                    encoded(
                        {
                            "name": answer,
                            "aliases": [],
                            "identity_state": "candidate",
                            "voice_state": "unregistered",
                        }
                    ),
                    question["source"]["recording_id"],
                ),
            )
        else:
            pid = original["id"]
        return pid, answer

    def accept_feedback(self, snapshot: FeedbackSnapshot):
        with self.transaction():
            return self._accept_feedback(snapshot)

    def _accept_feedback(self, snapshot: FeedbackSnapshot):
        question = self.get_question(snapshot.question_id)
        if not snapshot.apply:
            return {"state": "ignored"}
        if snapshot.target not in ("current_future", "current", "matching_past"):
            raise ValueError("invalid_feedback_target")
        if not question or question["version"] != snapshot.question_version:
            return {"state": "reconfirm"}
        source = question["source"]
        current = self.recording(source["recording_id"])
        if current["asr_hash"] != source["asr_hash"] or (
            question.get("analysis_hash")
            and current["analysis_hash"] != question["analysis_hash"]
        ):
            return {"state": "reconfirm"}
        history = self.feedback_history(question["id"])
        latest = history[-1] if history else None
        if latest and dataclasses.asdict(
            FeedbackSnapshot(**latest["snapshot"])
        ) == dataclasses.asdict(snapshot):
            work = self.db.execute(
                "SELECT result FROM memory_outbox WHERE scope=? AND id=?",
                (self.scope, latest["id"]),
            ).fetchone()
            current = json.loads(work[0]) if work else {}
            return current if current.get("state") else latest["result"]
        fid = "feedback-" + fingerprint(
            [self.scope, dataclasses.asdict(snapshot), latest["id"] if latest else None]
        )
        answer = snapshot.answer.strip()
        if not answer:
            return {"state": "unanswered"}
        result = {
            "state": "held"
            if not (snapshot.person_id or snapshot.new_person)
            and answer in ("保留", "わからない", "分からない", "判断できない")
            else "accepted",
            "feedback_id": fid,
            "question_id": question["id"],
            "question_version": question["version"],
        }
        with self.transaction():
            payload = {
                "question": question,
                "snapshot": dataclasses.asdict(snapshot),
                "feedback_id": fid,
            }
            if result["state"] == "accepted":
                revoke = []
                for old in self.feedback_history(question["id"]):
                    for voice in self.db.execute(
                        "SELECT sample_id FROM memory_voice_links WHERE scope=? AND feedback_id=? AND active=1",
                        (self.scope, old["id"]),
                    ).fetchall():
                        revoke.append(voice[0])
                    self.db.execute(
                        "UPDATE memory_edits SET active=0 WHERE scope=? AND instr(data,?)>0",
                        (self.scope, old["id"]),
                    )
                    old_rules = [
                        r["id"]
                        for r in self.rules()
                        if r.get("feedback_id") == old["id"]
                    ]
                    for rid in old_rules:
                        self.invalidate("rule:" + rid)
                payload["revoke_samples"] = list(dict.fromkeys(revoke))
                if question["kind"] == "person":
                    pid, name = self._resolve_answer(
                        question,
                        answer,
                        fid,
                        person_id=snapshot.person_id,
                        new_person=snapshot.new_person,
                    )
                    person = next(p for p in self.people() if p["id"] == pid)
                    person.pop("id", None)
                    person.pop("facts", None)
                    person.update(
                        name=name,
                        identity_state="confirmed",
                        identity_source=source["recording_id"],
                    )
                    self.db.execute(
                        "UPDATE memory_people SET data=? WHERE scope=? AND id=?",
                        (encoded(person), self.scope, pid),
                    )
                    payload["person_id"] = pid
                    payload["name"] = name
                    for sid in source["source_ids"]:
                        self.save_decision(
                            source["recording_id"],
                            source["asr_hash"],
                            sid,
                            {
                                "source_id": sid,
                                "person_id": pid,
                                "display_name": name,
                                "state": "confirmed",
                                "evidence_refs": [fid],
                            },
                            (fid,),
                        )
                    old_people = []
                    for prior in self.db.execute(
                        "SELECT payload FROM memory_outbox WHERE scope=? AND instr(payload,?)>0",
                        (self.scope, question["id"]),
                    ):
                        old = json.loads(prior[0]).get("person_id")
                        if old and old != pid:
                            old_people.append(old)
                    for old in set(old_people):
                        person = next(
                            (p for p in self.people() if p["id"] == old), None
                        )
                        confirmed = any(
                            json.loads(d["data"]).get("person_id") == old
                            and json.loads(d["data"]).get("state") == "confirmed"
                            and self.allowed(d["recording_id"])
                            for d in self.db.execute(
                                "SELECT data,recording_id FROM memory_decisions WHERE scope=? AND active=1",
                                (self.scope,),
                            )
                        )
                        if person and not person.get("is_owner") and not confirmed:
                            person = {
                                k: v
                                for k, v in person.items()
                                if k not in ("id", "facts")
                            }
                            person["identity_state"] = "candidate"
                            self.db.execute(
                                "UPDATE memory_people SET data=? WHERE scope=? AND id=?",
                                (encoded(person), self.scope, old),
                            )
                elif question["kind"] == "word":
                    rid = "rule-" + fid[-24:]
                    rule = {
                        **question["rule"],
                        "id": rid,
                        "after": answer,
                        "confirmed": True,
                        "feedback_id": fid,
                        "source": source,
                        "current_only": snapshot.target == "current",
                    }
                    self.put_rule(rule)
                    payload["rule_id"] = rid
                    for edit in question.get("edits", []):
                        value = {
                            **edit,
                            "after": answer,
                            "rule_id": rid,
                            "feedback_id": fid,
                        }
                        self.db.execute(
                            "INSERT INTO memory_edits VALUES(?,?,?,?,?,1)",
                            (
                                self.scope,
                                source["recording_id"],
                                source["asr_hash"],
                                fid + ":" + str(edit["start"]),
                                encoded(value),
                            ),
                        )
                elif question["kind"] == "fact":
                    if answer not in (
                        "はい",
                        "正しい",
                        "合っています",
                        "確認済み",
                        "いいえ",
                        "違います",
                    ):
                        raise ValueError("fact_answer_requires_confirmation")
                    ids = question.get("fact_ids", [question.get("fact_id")])
                    for fact_id in ids:
                        row = self.db.execute(
                            "SELECT data FROM memory_facts WHERE scope=? AND id=? AND person_id=?",
                            (self.scope, fact_id, question["person_id"]),
                        ).fetchone()
                        if not row:
                            raise ValueError("fact_missing")
                        value = json.loads(row[0])
                        self._source(value["source"])
                        value.update(
                            state="rejected"
                            if answer in ("いいえ", "違います")
                            else "confirmed",
                            feedback_id=fid,
                        )
                        self.db.execute(
                            "UPDATE memory_facts SET data=? WHERE scope=? AND id=?",
                            (encoded(value), self.scope, fact_id),
                        )
                    payload["person_id"] = question["person_id"]
                elif question["kind"] == "profile_name":
                    if answer not in ("はい", "変更する", question["new_name"]):
                        raise ValueError("name_change_requires_confirmation")
                    pid = question["person_id"]
                    person = next(p for p in self.people() if p["id"] == pid)
                    value = {
                        k: v for k, v in person.items() if k not in ("id", "facts")
                    }
                    value["aliases"] = list(
                        dict.fromkeys([*value.get("aliases", []), value["name"]])
                    )
                    value["name"] = question["new_name"]
                    payload["person_id"] = pid
                    self.db.execute(
                        "UPDATE memory_people SET data=? WHERE scope=? AND id=?",
                        (encoded(value), self.scope, pid),
                    )
                elif question["kind"] == "revoke":
                    if answer not in ("取り消す", "取消", "はい"):
                        raise ValueError("revocation_requires_confirmation")
                    payload["revoke_samples"] = list(
                        dict.fromkeys([*revoke, *question.get("revoke_samples", [])])
                    )
                    for rid in question.get("revoke_rules", []):
                        self.invalidate("rule:" + rid)
                    payload["person_id"] = question.get("person_id")
                else:
                    raise ValueError("unknown_question_kind")
                # Supersede queued work, not in-flight publications or immutable history.
                for old in self.feedback_history(question["id"]):
                    self.db.execute(
                        "UPDATE memory_outbox SET state='superseded' WHERE scope=? AND id=? AND state='queued'",
                        (self.scope, old["id"]),
                    )
                self.db.execute(
                    "INSERT INTO memory_outbox(scope,id,kind,state,payload) VALUES(?,?,?,?,?)",
                    (self.scope, fid, "feedback", "queued", encoded(payload)),
                )
                targets = [source["recording_id"]]
                if snapshot.target == "matching_past":
                    # Explicit frozen target list only; never all historic recordings.
                    targets += question.get("matching_past", [])
                for recording_id in dict.fromkeys(targets):
                    if not self.recording(recording_id):
                        continue
                    self.queue_revision(
                        recording_id,
                        fid,
                        "attribution" if question["kind"] == "person" else "correction",
                        (fid,),
                    )
            self.db.execute(
                "INSERT INTO memory_feedback VALUES(?,?,?,?,?,?)",
                (
                    self.scope,
                    fid,
                    question["id"],
                    question["version"],
                    encoded(
                        {"snapshot": dataclasses.asdict(snapshot), "result": result}
                    ),
                    time.time(),
                ),
            )
            self.db.execute(
                "UPDATE memory_questions SET state=? WHERE scope=? AND id=?",
                (result["state"], self.scope, question["id"]),
            )
        return result

    def feedback_history(self, qid):
        return [
            {"id": r["id"], **json.loads(r["data"])}
            for r in self.db.execute(
                "SELECT * FROM memory_feedback WHERE scope=? AND question_id=? ORDER BY rowid",
                (self.scope, qid),
            )
        ]

    def pending_outbox(self, now):
        result = []
        for r in self.db.execute(
            "SELECT * FROM memory_outbox WHERE scope=? AND state='queued' AND next_attempt<=? ORDER BY rowid",
            (self.scope, now),
        ):
            payload = json.loads(r["payload"])
            if self.allowed(payload["question"]["source"]["recording_id"]):
                result.append(
                    {**dict(r), "payload": payload, "result": json.loads(r["result"])}
                )
        return result

    def finish_outbox(self, outbox_id, result):
        with self.transaction():
            self.db.execute(
                "UPDATE memory_outbox SET state='done',result=? WHERE scope=? AND id=?",
                (encoded(result), self.scope, outbox_id),
            )

    def queue_revision(self, recording_id, reason, from_stage, refs=()):
        if not self.recording(recording_id):
            raise ValueError("unknown_revision_recording")
        revision_id = (
            "revision-"
            + fingerprint([self.scope, recording_id, reason, from_stage, refs])[:32]
        )
        value = {
            "recording_id": recording_id,
            "revision_id": revision_id,
            "reason": reason,
            "from_stage": from_stage,
            "dependency_refs": list(refs),
        }
        with self.transaction():
            self.db.execute(
                "UPDATE memory_revisions SET state='superseded' WHERE scope=? AND recording_id=? AND state='queued' AND id!=?",
                (self.scope, recording_id, revision_id),
            )
            self.db.execute(
                "INSERT OR IGNORE INTO memory_revisions(scope,id,recording_id,state,data) VALUES(?,?,?,'queued',?)",
                (self.scope, revision_id, recording_id, encoded(value)),
            )
        return revision_id

    def revision_jobs(self, *, state="queued"):
        return [
            {**dict(r), **json.loads(r["data"])}
            for r in self.db.execute(
                "SELECT * FROM memory_revisions WHERE scope=? AND state=? ORDER BY rowid",
                (self.scope, state),
            )
            if self.allowed(r["recording_id"])
        ]

    def save_decision(self, recording_id, asr_hash, source_id, data, refs):
        self._source(
            {
                "recording_id": recording_id,
                "asr_hash": asr_hash,
                "source_ids": [source_id],
            }
        )
        artifact = "speaker:" + asr_hash + ":" + source_id
        with self.transaction():
            self.db.execute(
                "INSERT INTO memory_decisions VALUES(?,?,?,?,?,1) ON CONFLICT(scope,recording_id,asr_hash,source_id) "
                "DO UPDATE SET data=excluded.data,active=1",
                (self.scope, recording_id, asr_hash, source_id, encoded(data)),
            )
            self.db.execute(
                "DELETE FROM memory_dependencies WHERE scope=? AND recording_id=? AND artifact=?",
                (self.scope, recording_id, artifact),
            )
            for ref in refs:
                self.db.execute(
                    "INSERT INTO memory_dependencies VALUES(?,?,?,?,?,1)",
                    (
                        self.scope,
                        ref,
                        recording_id,
                        artifact,
                        int(data["state"] == "confirmed"),
                    ),
                )

    def decisions(self, recording_id, asr_hash):
        if not self.allowed(recording_id):
            return []
        return [
            json.loads(r[0])
            for r in self.db.execute(
                "SELECT data FROM memory_decisions WHERE scope=? "
                "AND recording_id=? AND asr_hash=? AND active=1 ORDER BY source_id",
                (self.scope, recording_id, asr_hash),
            )
        ]

    def put_rule(self, data):
        value = {**data, "id": data.get("id") or "rule-" + uuid.uuid4().hex}
        if value.get("source"):
            self._source(value["source"])
        with self.transaction():
            self.db.execute(
                "INSERT INTO memory_rules VALUES(?,?,?,1) ON CONFLICT(scope,id) "
                "DO UPDATE SET data=excluded.data,active=1",
                (self.scope, value["id"], encoded(value)),
            )
        return value["id"]

    def rules(self):
        return [
            value
            for r in self.db.execute(
                "SELECT data FROM memory_rules WHERE scope=? AND active=1 ORDER BY rowid",
                (self.scope,),
            )
            if not (value := json.loads(r[0])).get("source")
            or self.allowed(value["source"]["recording_id"])
        ]

    def search_sources(self, text):
        return [
            {
                "recording_id": r["recording_id"],
                "asr_hash": r["asr_hash"],
                **json.loads(r["data"]),
            }
            for r in self.db.execute(
                "SELECT s.* FROM memory_sources s JOIN memory_recordings r ON "
                "s.scope=r.scope AND s.recording_id=r.id AND s.asr_hash=r.asr_hash "
                "WHERE s.scope=? AND instr(s.text,?)>0 ORDER BY s.recording_id,s.source_id",
                (self.scope, text),
            )
            if self.allowed(r["recording_id"])
        ]

    def dependent_recordings(self, refs):
        if not refs:
            return []
        return [
            r[0]
            for r in self.db.execute(
                "SELECT DISTINCT recording_id FROM memory_dependencies WHERE scope=? "
                "AND active=1 AND manual=0 AND ref IN ("
                + ",".join("?" for _ in refs)
                + ") ORDER BY recording_id",
                (self.scope, *refs),
            )
            if self.allowed(r[0])
        ]

    def invalidate(self, ref):
        affected = self.dependent_recordings((ref,))
        with self.transaction():
            for row in self.db.execute(
                "SELECT * FROM memory_dependencies WHERE scope=? AND ref=? AND manual=0 AND active=1",
                (self.scope, ref),
            ).fetchall():
                if row["artifact"].startswith("speaker:"):
                    _, asr, sid = row["artifact"].split(":", 2)
                    self.db.execute(
                        "UPDATE memory_decisions SET active=0 WHERE scope=? AND recording_id=? AND asr_hash=? AND source_id=?",
                        (self.scope, row["recording_id"], asr, sid),
                    )
            self.db.execute(
                "UPDATE memory_dependencies SET active=0 WHERE scope=? AND ref=? AND manual=0",
                (self.scope, ref),
            )
            if ref.startswith("rule:"):
                self.db.execute(
                    "UPDATE memory_rules SET active=0 WHERE scope=? AND id=?",
                    (self.scope, ref[5:]),
                )
            for recording_id in affected:
                self.queue_revision(
                    recording_id, "invalidated:" + ref, "attribution", (ref,)
                )
        return affected

    def mapping(self, kind, key):
        row = self.db.execute(
            "SELECT data FROM memory_mappings WHERE scope=? AND kind=? AND local_key=?",
            (self.scope, kind, key),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def person_context(self, person_ids, *, limit=12):
        result = []
        fact_keys = {
            "attribute",
            "value",
            "quote",
            "valid_from",
            "valid_to",
            "state",
            "source",
        }
        for person in self.people():
            if person["id"] not in person_ids:
                continue
            facts = [
                {k: v for k, v in fact.items() if k in fact_keys}
                for fact in person["facts"][-5:]
            ]
            quotes = []
            for row in self.db.execute(
                "SELECT * FROM memory_decisions WHERE scope=? AND active=1 ORDER BY rowid DESC",
                (self.scope,),
            ):
                decision = json.loads(row["data"])
                if (
                    decision.get("person_id") != person["id"]
                    or decision.get("state") not in ("confirmed", "matched")
                    or not self.allowed(row["recording_id"])
                ):
                    continue
                unit = next(
                    (
                        u
                        for u in self.units(row["recording_id"], row["asr_hash"])
                        if u["id"] == row["source_id"]
                    ),
                    None,
                )
                if unit:
                    quotes.append(
                        {
                            "text": unit["text"][:240],
                            "recording_id": row["recording_id"],
                            "source_id": row["source_id"],
                            "state": decision["state"],
                        }
                    )
                if len(quotes) >= 3:
                    break
            result.append(
                {
                    "person_id": person["id"],
                    "name": person["name"],
                    "facts": facts,
                    "past_utterances": quotes,
                }
            )
            if len(result) >= limit:
                break
        return result

    def map(self, kind, key, data):
        with self.transaction():
            self.db.execute(
                "INSERT INTO memory_mappings VALUES(?,?,?,?) ON CONFLICT(scope,kind,local_key) "
                "DO UPDATE SET data=excluded.data",
                (self.scope, kind, key, encoded(data)),
            )
