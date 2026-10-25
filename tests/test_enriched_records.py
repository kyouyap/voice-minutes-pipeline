import dataclasses
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from voice_minutes.pipeline import Config, Retryable
from voice_minutes.memory_types import Enrichment, SpeakerDecision, TextCorrection
from voice_minutes.records import RecordBuilder, validate_record
from voice_minutes.integrations import validate_summary
from voice_minutes.rendering import record_blocks
from test_records import fake_generation


class EnrichedRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        p = Path(self.temp.name)
        self.cfg = Config(p / "inbox", p / "data", p / "logs")
        self.text = "機能の使用を確認する。まだ担当は決めていない。"
        self.enrichment = Enrichment(
            hashlib.sha256(self.text.encode()).hexdigest(),
            (
                SpeakerDecision(
                    "S000001", "brother", "兄", "confirmed", ("feedback-one",)
                ),
                SpeakerDecision(
                    "S000002", None, "別の話し手", "candidate", ("track:recording:b",)
                ),
            ),
            (TextCorrection("S000001", 3, 5, "使用", "仕様", "rule-spec"),),
            ("rule:rule-spec",),
        )

    def build(self, generate=fake_generation, **kwargs):
        try:
            return RecordBuilder(self.cfg, generate)(
                {"text": self.text, **kwargs}, enrichment=self.enrichment
            )
        except TypeError as e:
            self.fail("optional enrichment is not implemented: " + str(e))

    def test_names_and_corrections_render_while_raw_sources_and_hash_stay_unchanged(
        self,
    ):
        record = self.build()
        self.assertEqual(record["version"], 3)
        self.assertEqual("".join(u["text"] for u in record["sources"]), self.text)
        self.assertEqual(
            record["provenance"]["source_hash"],
            hashlib.sha256(self.text.encode()).hexdigest(),
        )
        self.assertEqual(
            [e["source_ids"] for s in record["sections"] for e in s["entries"]],
            [["S000001"], ["S000002"]],
        )
        body = json.dumps(record_blocks(record), ensure_ascii=False)
        self.assertIn("機能の仕様", body)
        self.assertIn("兄: ", body)
        self.assertIn("別の話し手: ", body)
        for forbidden in ("S000001", "feedback-one", "rule-spec", "SPEAKER", "00:00"):
            self.assertNotIn(forbidden, body)
        validate_record(record)
        validate_summary(record)

    def test_other_known_name_cannot_be_assigned_to_a_different_source(self):
        def wrong(data, **kwargs):
            result = fake_generation(data, **kwargs)
            if data["mode"] == "detail":
                result["sections"][0]["entries"][-1]["speaker"] = "兄"
            return result

        with self.assertRaises(Retryable):
            self.build(wrong)

    def test_invented_person_or_unsupported_assignee_is_rejected(self):
        def wrong(data, **kwargs):
            result = fake_generation(data, **kwargs)
            if data["mode"] == "summary":
                result["participants"] = ["架空の人物"]
                result["todos"] = [
                    {
                        "task": "承認する",
                        "assignee": "架空の人物",
                        "due": None,
                        "entry_ids": ["E000001"],
                    }
                ]
            return result

        with self.assertRaises(Retryable):
            self.build(wrong)

    def test_an_identified_voice_does_not_turn_an_undecided_assignee_into_a_promise(
        self,
    ):
        self.enrichment = dataclasses.replace(
            self.enrichment,
            speakers=(
                *self.enrichment.speakers[:1],
                SpeakerDecision(
                    "S000002", "brother", "兄", "confirmed", ("feedback-second",)
                ),
            ),
        )

        def wrong(data, **kwargs):
            result = fake_generation(data, **kwargs)
            if data["mode"] == "summary":
                result["todos"] = [
                    {
                        "task": "担当する",
                        "assignee": "兄",
                        "due": None,
                        "entry_ids": ["E000002"],
                    }
                ]
            return result

        with self.assertRaises(Retryable):
            self.build(wrong)

    def test_changed_source_or_correction_offsets_are_rejected_before_generation(self):
        def forbidden(*a, **k):
            raise AssertionError("invalid evidence sent to AI")

        self.enrichment = dataclasses.replace(self.enrichment, source_hash="stale")
        with self.assertRaises(Retryable):
            self.build(forbidden)

    def test_local_record_has_no_external_context_or_generation(self):
        calls = []

        def forbidden(data, **kwargs):
            calls.append(data)
            raise AssertionError("private egress")

        with self.assertRaises(Retryable):
            self.build(forbidden, visibility="local")
        self.assertEqual(calls, [])

    def test_v2_cache_and_result_are_unchanged_without_enrichment(self):
        calls = []

        def generate(data, **kwargs):
            calls.append(data)
            return fake_generation(data, **kwargs)

        builder = RecordBuilder(self.cfg, generate)
        a = builder({"text": self.text})
        calls.clear()
        b = builder({"text": self.text})
        self.assertEqual(a, b)
        self.assertEqual(a["version"], 2)
        self.assertEqual(calls, [])
        self.assertNotIn("annotations", a)

    def test_change_in_one_part_reuses_unaffected_detailed_parts(self):
        self.text = "仕事の話をした。" * 1500
        self.enrichment = Enrichment(
            hashlib.sha256(self.text.encode()).hexdigest(),
            (
                SpeakerDecision(
                    "S001500", "brother", "兄", "confirmed", ("feedback-one",)
                ),
            ),
        )
        calls = []

        def generate(data, **kwargs):
            if data["mode"] == "detail":
                calls.append(tuple(u["id"] for u in data["units"]))
            return fake_generation(data, **kwargs)

        self.build(generate)
        original = len(calls)
        calls.clear()
        self.enrichment = dataclasses.replace(
            self.enrichment,
            speakers=(
                SpeakerDecision(
                    "S001500", "owner", "緒方", "confirmed", ("feedback-two",)
                ),
            ),
        )
        self.build(generate)
        self.assertGreater(original, 2)
        self.assertEqual(len(calls), 1)

    def test_tampered_v3_annotation_is_not_accepted_on_replay(self):
        record = self.build()
        record["annotations"]["speakers"][0]["evidence_refs"] = []
        with self.assertRaises(Retryable):
            validate_record(record)

    def test_generation_context_contains_only_relevant_normal_facts_without_vectors(
        self,
    ):
        from voice_minutes.pipeline import State
        from voice_minutes.memory_store import MemoryStore
        from voice_minutes.memory_types import SourceRef, FeedbackSnapshot
        from voice_minutes.records import source_units

        state = State(self.cfg.data / "state.sqlite3")
        self.addCleanup(state.close)
        normal = MemoryStore(state.db, scope="normal")
        local = MemoryStore(state.db, scope="local")
        units = source_units({"text": self.text})
        normal.index_recording("recording-a", self.enrichment.source_hash, units)
        source = SourceRef("recording-a", self.enrichment.source_hash, ("S000001",))
        pid = normal.put_person_candidate(source, {"track_id": "a"})
        qid = normal.freeze_question(
            {
                "key": "identity",
                "kind": "person",
                "source": dataclasses.asdict(source),
                "person_id": pid,
            }
        )
        normal.accept_feedback(
            FeedbackSnapshot(qid, normal.get_question(qid)["version"], "兄", apply=True)
        )
        normal.add_fact(
            pid,
            {
                "attribute": "interest",
                "value": "機能",
                "quote": "機能の使用を確認する。",
                "source": dataclasses.asdict(source),
                "embedding": ["private-vector"],
            },
        )
        local.ensure_owner("秘密の人物")
        self.enrichment = dataclasses.replace(
            self.enrichment,
            speakers=(
                dataclasses.replace(self.enrichment.speakers[0], person_id=pid),
                *self.enrichment.speakers[1:],
            ),
            knowledge_refs=("person:" + pid,),
        )
        seen = []

        def generate(data, **kwargs):
            if data["mode"] == "detail":
                seen.extend(data.get("knowledge_context", []))
            return fake_generation(data, **kwargs)

        self.build(generate)
        body = json.dumps(seen, ensure_ascii=False)
        self.assertIn("機能", body)
        self.assertNotIn("秘密の人物", body)
        self.assertNotIn("private-vector", body)
