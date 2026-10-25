import dataclasses
import json
import sqlite3
import unittest

from voice_minutes.memory_types import FeedbackSnapshot, SourceRef

try:
    from voice_minutes.memory_store import MemoryStore
except ImportError:
    MemoryStore = None


class MemoryStoreTests(unittest.TestCase):
    def known_person(self, pid, name="田中"):
        self.db.execute(
            "INSERT INTO memory_people VALUES(?,?,?,NULL)",
            (
                "normal",
                pid,
                json.dumps(
                    {
                        "name": name,
                        "aliases": [],
                        "identity_state": "confirmed",
                        "voice_state": "unregistered",
                    }
                ),
            ),
        )

    def test_explicit_person_id_selects_one_of_same_named_people(self):
        store = self.store()
        qid = self.question(store)
        self.known_person("work-tanaka")
        self.known_person("friend-tanaka")
        snapshot = self.feedback(store, qid, "田中", person_id="friend-tanaka")
        first = store.accept_feedback(snapshot)
        self.assertEqual(
            store.accept_feedback(snapshot)["feedback_id"], first["feedback_id"]
        )
        self.assertEqual(
            store.decisions("recording-a", "asr-a")[0]["person_id"], "friend-tanaka"
        )
        self.assertEqual(len(store.pending_outbox(100)), 1)
        self.assertEqual(len(store.people()), 3)

    def test_explicit_person_id_rejects_unconfirmed_or_unknown_person(self):
        store = self.store()
        qid = self.question(store)
        candidate = store.get_question(qid)["person_id"]
        for pid in (candidate, "missing-person"):
            with (
                self.subTest(person=pid),
                self.assertRaisesRegex(ValueError, "invalid_person_selection"),
            ):
                store.accept_feedback(self.feedback(store, qid, "田中", person_id=pid))
        self.assertEqual(store.feedback_history(qid), [])
        self.assertEqual(store.pending_outbox(100), [])

    def test_explicit_new_person_does_not_merge_a_known_name(self):
        store = self.store()
        qid = self.question(store)
        self.known_person("existing-tanaka")
        snapshot = self.feedback(store, qid, "田中", new_person=True)
        first = store.accept_feedback(snapshot)
        again = store.accept_feedback(snapshot)
        pid = store.decisions("recording-a", "asr-a")[0]["person_id"]
        self.assertNotEqual(pid, "existing-tanaka")
        self.assertEqual(first["feedback_id"], again["feedback_id"])
        self.assertEqual(sum(p["name"] == "田中" for p in store.people()), 2)

    def test_legacy_snapshot_defaults_do_not_create_duplicate_feedback(self):
        store = self.store()
        qid = self.question(store)
        snapshot = self.feedback(store, qid)
        first = store.accept_feedback(snapshot)
        row = self.db.execute(
            "SELECT data FROM memory_feedback WHERE id=?", (first["feedback_id"],)
        ).fetchone()
        legacy = json.loads(row[0])
        legacy["snapshot"].pop("person_id", None)
        legacy["snapshot"].pop("new_person", None)
        self.db.execute(
            "UPDATE memory_feedback SET data=? WHERE id=?",
            (json.dumps(legacy), first["feedback_id"]),
        )
        self.assertEqual(
            store.accept_feedback(snapshot)["feedback_id"], first["feedback_id"]
        )
        self.assertEqual(len(store.pending_outbox(100)), 1)

    def test_a_human_self_identification_reuses_the_known_owner(self):
        store = self.store()
        owner = store.ensure_owner("緒方")
        qid = self.question(store)
        store.accept_feedback(self.feedback(store, qid, "自分です"))
        self.assertEqual(store.decisions("recording-a", "asr-a")[0]["person_id"], owner)
        self.assertEqual(
            sum(p["identity_state"] == "confirmed" for p in store.people()), 1
        )

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def store(self, scope="normal"):
        self.assertIsNotNone(MemoryStore, "scoped memory store is missing")
        return MemoryStore(self.db, scope=scope)

    def question(self, store, *, analysis="analysis-a", conditions=None):
        store.index_recording(
            "recording-a",
            "asr-a",
            [
                {
                    "id": "S000001",
                    "text": "来月から仕事を変えたい。",
                    "start": 0,
                    "end": 12,
                    "time_start": 2.0,
                    "time_end": 8.0,
                }
            ],
            analysis_hash=analysis,
        )
        person = store.put_person_candidate(
            SourceRef("recording-a", "asr-a", ("S000001",)),
            {"track_id": "track-a", "display_name": "会話の相手"},
        )
        return store.freeze_question(
            {
                "key": "person:recording-a:track-a",
                "kind": "person",
                "source": dataclasses.asdict(
                    SourceRef("recording-a", "asr-a", ("S000001",))
                ),
                "analysis_hash": analysis,
                "conditions": conditions or {},
                "person_id": person,
                "representatives": [
                    {"source_id": "S000001", "text": "来月から仕事を変えたい。"}
                ],
            }
        )

    def feedback(self, store, qid, answer="兄", **kwargs):
        question = store.get_question(qid)
        return FeedbackSnapshot(qid, question["version"], answer, apply=True, **kwargs)

    def test_answer_repoll_is_idempotent_and_changed_answer_has_new_version(self):
        store = self.store()
        qid = self.question(store)
        first = store.accept_feedback(self.feedback(store, qid))
        again = store.accept_feedback(self.feedback(store, qid))
        self.assertEqual(first["feedback_id"], again["feedback_id"])
        self.assertEqual(len(store.pending_outbox(100)), 1)
        changed = store.accept_feedback(self.feedback(store, qid, "友人"))
        self.assertNotEqual(first["feedback_id"], changed["feedback_id"])
        self.assertEqual(len(store.feedback_history(qid)), 2)
        self.assertEqual(
            len(store.revision_jobs()), 1
        )  # older queued revision superseded

    def test_old_analysis_or_conditions_are_not_applied_to_new_representatives(self):
        for change in ("analysis", "conditions"):
            with self.subTest(change=change):
                store = self.store()
                qid = self.question(store)
                old = self.feedback(store, qid)
                self.question(
                    store,
                    analysis="analysis-b" if change == "analysis" else "analysis-a",
                    conditions={"company": "changed"} if change == "conditions" else {},
                )
                result = store.accept_feedback(old)
                self.assertEqual(result["state"], "reconfirm")
                self.assertEqual(store.pending_outbox(100), [])
                self.db.executescript(
                    "DELETE FROM memory_questions; DELETE FROM memory_question_versions;"
                )

    def test_returning_to_an_older_answer_creates_a_new_feedback_generation(self):
        store = self.store()
        qid = self.question(store)
        first = store.accept_feedback(self.feedback(store, qid, "兄"))
        second = store.accept_feedback(self.feedback(store, qid, "友人"))
        third = store.accept_feedback(self.feedback(store, qid, "兄"))
        self.assertNotIn(
            third["feedback_id"], (first["feedback_id"], second["feedback_id"])
        )
        self.assertEqual(
            store.decisions("recording-a", "asr-a")[0]["display_name"], "兄"
        )
        self.assertEqual(len(store.feedback_history(qid)), 3)
        self.assertEqual(
            store.accept_feedback(self.feedback(store, qid, "兄"))["feedback_id"],
            third["feedback_id"],
        )

    def test_scopes_never_leak_people_rules_or_source_excerpts(self):
        normal = self.store()
        local = self.store("local")
        qid = self.question(local)
        local.accept_feedback(self.feedback(local, qid, "秘密の相手"))
        local.put_rule(
            {
                "id": "secret-rule",
                "before": "内緒",
                "after": "秘密",
                "confirmed": True,
                "conditions": {},
            }
        )
        self.assertEqual(normal.people(), [])
        self.assertEqual(normal.rules(), [])
        self.assertEqual(normal.search_sources("仕事"), [])
        self.assertIsNone(normal.get_question(qid))
        with self.assertRaises(ValueError):
            normal.freeze_question(
                {
                    "key": "leak",
                    "kind": "person",
                    "source": {
                        "recording_id": "recording-a",
                        "asr_hash": "asr-a",
                        "source_ids": ["S000001"],
                    },
                    "person_id": local.people()[0]["id"],
                }
            )

    def test_answer_and_knowledge_roll_back_if_outbox_write_fails(self):
        store = self.store()
        qid = self.question(store)
        self.db.execute(
            "CREATE TRIGGER fail_outbox BEFORE INSERT ON memory_outbox BEGIN SELECT RAISE(ABORT,'fixture failure'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            store.accept_feedback(self.feedback(store, qid))
        self.assertEqual(store.feedback_history(qid), [])
        self.assertNotEqual(store.people()[0]["name"], "兄")
        self.assertEqual(store.revision_jobs(), [])

    def test_revoke_schedules_automatic_dependencies_but_keeps_manual_identity(self):
        store = self.store()
        self.question(store)
        store.save_decision(
            "recording-a",
            "asr-a",
            "S000001",
            {"person_id": "a", "state": "confirmed"},
            ("voice:1",),
        )
        store.index_recording(
            "recording-b",
            "asr-b",
            [{"id": "S000001", "text": "別の録音", "start": 0, "end": 4}],
        )
        store.save_decision(
            "recording-b",
            "asr-b",
            "S000001",
            {"person_id": "a", "state": "matched"},
            ("voice:1",),
        )
        self.assertEqual(store.invalidate("voice:1"), ["recording-b"])
        self.assertEqual(
            store.decisions("recording-a", "asr-a")[0]["state"], "confirmed"
        )
        self.assertEqual(store.decisions("recording-b", "asr-b"), [])
        self.assertEqual(store.revision_jobs()[0]["recording_id"], "recording-b")

    def test_owner_has_known_spelling_without_an_assumed_voice(self):
        store = self.store()
        a = store.ensure_owner("緒方")
        b = store.ensure_owner("緒方")
        self.assertEqual(a, b)
        self.assertEqual(store.people()[0]["name"], "緒方")
        self.assertEqual(store.people()[0]["voice_state"], "unregistered")

    def test_profile_fact_requires_its_own_confirmation(self):
        store = self.store()
        qid = self.question(store)
        person = store.people()[0]["id"]
        source = store.get_question(qid)["source"]
        fact = {
            "attribute": "wish",
            "value": "仕事を変えたい",
            "quote": "来月から仕事を変えたい。",
            "source": source,
            "state": "candidate",
            "valid_from": None,
            "valid_to": None,
        }
        fact_id = store.add_fact(person, fact)
        fq = store.freeze_question(
            {
                "key": "fact:" + fact_id,
                "kind": "fact",
                "source": source,
                "person_id": person,
                "fact_id": fact_id,
                "fact": fact,
                "representatives": [{"text": fact["quote"], "source_id": "S000001"}],
            }
        )
        store.accept_feedback(self.feedback(store, fq, "はい"))
        self.assertEqual(store.people()[0]["facts"][0]["state"], "confirmed")
        self.assertEqual(store.people()[0]["identity_state"], "candidate")

    def test_explicit_rule_revocation_invalidates_automatic_corrections(self):
        store = self.store()
        qid = self.question(store)
        source = store.get_question(qid)["source"]
        store.put_rule(
            {
                "id": "rule-a",
                "before": "使用",
                "after": "仕様",
                "confirmed": True,
                "source": source,
            }
        )
        rq = store.freeze_question(
            {
                "key": "revoke:rule-a",
                "kind": "revoke",
                "source": source,
                "revoke_rules": ["rule-a"],
                "revoke_samples": [],
                "representatives": [{"text": "使用 → 仕様"}],
            }
        )
        store.accept_feedback(self.feedback(store, rq, "取り消す"))
        self.assertEqual(store.rules(), [])

    def test_a_human_identity_does_not_confirm_inferred_biography(self):
        store = self.store()
        qid = self.question(store)
        person = store.people()[0]["id"]
        store.add_fact(
            person,
            {
                "attribute": "company",
                "value": "ある会社",
                "valid_from": "2026-01",
                "source": {
                    "recording_id": "recording-a",
                    "asr_hash": "asr-a",
                    "source_ids": ["S000001"],
                },
                "state": "candidate",
            },
        )
        store.accept_feedback(self.feedback(store, qid))
        self.assertEqual(store.people()[0]["facts"][0]["state"], "candidate")
        self.assertEqual(store.people()[0]["identity_state"], "confirmed")

    def test_held_question_does_not_reappear_without_new_evidence(self):
        store = self.store()
        qid = self.question(store)
        result = store.accept_feedback(self.feedback(store, qid, "保留"))
        self.assertEqual(result["state"], "held")
        self.assertEqual(self.question(store), qid)
        self.assertEqual(store.get_question(qid)["state"], "held")
        self.assertEqual(store.pending_outbox(100), [])

    def test_candidate_payload_cannot_promote_itself_to_human_confirmation(self):
        store = self.store()
        self.question(store)
        source = SourceRef("recording-a", "asr-a", ("S000001",))
        pid = store.put_person_candidate(
            source,
            {
                "track_id": "new-track",
                "display_name": "候補",
                "identity_state": "confirmed",
                "voice_state": "active",
                "is_owner": True,
            },
        )
        person = next(p for p in store.people() if p["id"] == pid)
        self.assertEqual(person["identity_state"], "candidate")
        self.assertEqual(person["voice_state"], "unregistered")
        self.assertFalse(person.get("is_owner", False))

    def test_late_private_intent_hides_questions_people_and_sources(self):
        store = self.store()
        qid = self.question(store)
        self.db.execute("INSERT INTO private_intents VALUES(?)", ("recording-a",))
        self.db.commit()
        self.assertIsNone(store.get_question(qid))
        self.assertEqual(store.questions(), [])
        self.assertEqual(store.people(), [])
        self.assertEqual(store.search_sources("仕事"), [])

    def test_short_known_owner_answer_uses_the_existing_identity(self):
        store = self.store()
        owner = store.ensure_owner("緒方")
        qid = self.question(store)
        question = store.get_question(qid)
        question = {
            k: v for k, v in question.items() if k not in ("id", "version", "state")
        }
        question["choices"] = {"本人（緒方）": owner}
        store.freeze_question(question)
        store.accept_feedback(self.feedback(store, qid, "緒方"))
        self.assertEqual(store.decisions("recording-a", "asr-a")[0]["person_id"], owner)
