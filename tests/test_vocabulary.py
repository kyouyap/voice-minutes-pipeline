import dataclasses
import hashlib
import sqlite3
import unittest
from voice_minutes.memory_types import FeedbackSnapshot, SourceRef, TextCorrection
from voice_minutes.memory_store import MemoryStore
from voice_minutes.records import source_units

try:
    from voice_minutes.vocabulary import Vocabulary, propose, apply_to_units
except ImportError:
    Vocabulary = propose = apply_to_units = None


def choose_all(data, **kwargs):
    return {"edits": [m for r in data["rules"] for m in r["matches"]], "questions": []}


class VocabularyTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = MemoryStore(self.db, scope="normal")

    def prepare(self, text, recording="a"):
        self.assertIsNotNone(Vocabulary, "contextual vocabulary is missing")
        units = source_units({"text": text})
        asr = hashlib.sha256(text.encode()).hexdigest()
        self.store.index_recording(recording, asr, units)
        return (
            Vocabulary(self.store),
            SourceRef(recording, asr, tuple(u["id"] for u in units)),
            units,
        )

    def test_known_owner_spelling_changes_only_the_owner_reference_without_an_ai_call(
        self,
    ):
        text = "私は尾形です。別の尾形さんから連絡があった。"
        vocab, source, units = self.prepare(text)
        owner = self.store.ensure_owner("緒方")
        start = text.index("尾形")
        context = {
            "references": [
                {
                    "source_id": "S000001",
                    "start": start,
                    "end": start + 2,
                    "person_id": owner,
                    "confirmed": True,
                }
            ]
        }

        def forbidden(*args, **kwargs):
            raise AssertionError("known owner spelling asked again")

        edits = propose(source, vocab.candidates(source, text, context), forbidden)
        self.assertEqual(
            "".join(u["text"] for u in apply_to_units(units, edits)),
            "私は緒方です。別の尾形さんから連絡があった。",
        )

    def test_confirmed_daily_word_context_does_not_replace_ordinary_verb(self):
        text = "機能の使用を確認する。道具を使用する。"
        vocab, source, units = self.prepare(text)
        self.store.put_rule(
            {
                "id": "spec",
                "before": "使用",
                "after": "仕様",
                "confirmed": True,
                "conditions": {"contains": "機能の使用"},
            }
        )
        edits = propose(source, vocab.candidates(source, text, {}), choose_all)
        self.assertEqual(
            "".join(u["text"] for u in apply_to_units(units, edits)),
            "機能の仕様を確認する。道具を使用する。",
        )
        self.assertEqual(units[0]["text"], "機能の使用を確認する。")
        self.assertEqual(apply_to_units(units, edits)[1]["start"], 11)

    def test_company_term_and_an_ordinary_ace_are_distinct(self):
        text = "エースの案件を確認する。チームのエースが活躍した。"
        vocab, source, units = self.prepare(text)
        self.store.put_rule(
            {
                "id": "ace",
                "before": "エース",
                "after": "ACE",
                "confirmed": True,
                "conditions": {"company_id": "company-a", "contains": "案件"},
            }
        )
        context = {"units": {"S000001": {"company_id": "company-a"}}}
        edits = propose(source, vocab.candidates(source, text, context), choose_all)
        self.assertEqual(
            "".join(u["text"] for u in apply_to_units(units, edits)),
            "ACEの案件を確認する。チームのエースが活躍した。",
        )

    def test_strict_output_nullable_conditions_do_not_become_context_requirements(self):
        vocab, source, units = self.prepare("機能の使用を確認する。")

        def generate(*args, **kwargs):
            return {
                "edits": [],
                "questions": [
                    {
                        "source_id": "S000001",
                        "start": 3,
                        "end": 5,
                        "before": "使用",
                        "candidates": ["仕様"],
                        "reason": "意味の確認",
                        "conditions": {
                            "contains": "機能の使用",
                            "company_id": None,
                            "person_id": None,
                            "meaning": None,
                        },
                    }
                ],
            }

        question = vocab.discover(source, units, {}, generate)[0]
        self.assertEqual(question["conditions"], {"contains": "機能の使用"})

    def test_past_targets_are_frozen_from_matching_raw_context_only(self):
        text = "機能の使用を確認する。"
        vocab, source, units = self.prepare(text)
        self.prepare(text, recording="matching")
        self.prepare("道具を使用する。", recording="unrelated")

        def generate(*args, **kwargs):
            return {
                "edits": [],
                "questions": [
                    {
                        "source_id": "S000001",
                        "start": 3,
                        "end": 5,
                        "before": "使用",
                        "candidates": ["仕様"],
                        "reason": "意味の確認",
                        "conditions": {"contains": "機能の使用"},
                    }
                ],
            }

        question = vocab.discover(source, units, {}, generate)[0]
        self.assertEqual(question["matching_past"], ["matching"])
        self.assertEqual(question["matching_past_evidence"][0]["text"], text)

    def test_competing_homophones_stay_pending(self):
        vocab, source, _ = self.prepare("きこうの話をした。")
        for i, after in enumerate(("機構", "気候")):
            self.store.put_rule(
                {
                    "id": str(i),
                    "before": "きこう",
                    "after": after,
                    "confirmed": True,
                    "conditions": {},
                }
            )
        self.assertEqual(
            propose(
                source, vocab.candidates(source, "きこうの話をした。", {}), choose_all
            ),
            (),
        )

    def test_number_negation_and_deadline_cannot_be_changed_by_a_word_rule(self):
        for before, after in (
            ("十個", "十一個"),
            ("十", "十一"),
            ("しない", "する"),
            ("来週", "今週"),
            ("10", "100"),
        ):
            vocab, source, _ = self.prepare(before + "という話。", recording=before)
            self.store.put_rule(
                {
                    "id": before,
                    "before": before,
                    "after": after,
                    "confirmed": True,
                    "conditions": {},
                }
            )
            self.assertEqual(
                propose(
                    source,
                    vocab.candidates(source, before + "という話。", {}),
                    choose_all,
                ),
                (),
            )

    def test_invalidation_rebuilds_from_raw_asr_not_previous_display_text(self):
        text = "機能の使用を決める。"
        vocab, source, units = self.prepare(text)
        self.store.put_rule(
            {
                "id": "spec",
                "before": "使用",
                "after": "仕様",
                "confirmed": True,
                "conditions": {"contains": "機能の使用"},
            }
        )
        edits = propose(source, vocab.candidates(source, text, {}), choose_all)
        vocab.remember(source, edits)
        self.assertEqual(vocab.invalidate("spec"), ["a"])
        self.assertEqual(
            propose(source, vocab.candidates(source, text, {}), choose_all), ()
        )
        self.assertEqual("".join(u["text"] for u in apply_to_units(units, ())), text)

    def test_current_only_answer_does_not_become_a_future_rule(self):
        text = "機能の使用を決める。"
        vocab, source, _ = self.prepare(text)
        qid = self.store.freeze_question(
            {
                "key": "word",
                "kind": "word",
                "source": dataclasses.asdict(source),
                "rule": {"before": "使用", "conditions": {"contains": "機能の使用"}},
                "edits": [
                    {"source_id": "S000001", "start": 3, "end": 5, "before": "使用"}
                ],
            }
        )
        self.store.accept_feedback(
            FeedbackSnapshot(
                qid,
                self.store.get_question(qid)["version"],
                "仕様",
                target="current",
                apply=True,
            )
        )
        _, future, _ = self.prepare(text, recording="b")
        self.assertEqual(
            propose(future, vocab.candidates(future, text, {}), choose_all), ()
        )

    def test_invalid_ai_offsets_unknown_rule_or_overlapping_edits_do_not_change_raw_text(
        self,
    ):
        text = "機能の使用を決める。"
        vocab, source, units = self.prepare(text)
        self.store.put_rule(
            {
                "id": "spec",
                "before": "使用",
                "after": "仕様",
                "confirmed": True,
                "conditions": {"contains": "機能の使用"},
            }
        )

        def bad(data, **kwargs):
            return {
                "edits": [
                    {
                        "source_id": "S000001",
                        "start": 0,
                        "end": 2,
                        "before": "使用",
                        "after": "仕様",
                        "rule_id": "spec",
                    }
                ],
                "questions": [],
            }

        self.assertEqual(propose(source, vocab.candidates(source, text, {}), bad), ())
        with self.assertRaises(ValueError):
            apply_to_units(
                units,
                (
                    TextCorrection("S000001", 3, 5, "使用", "仕様", "spec"),
                    TextCorrection("S000001", 4, 5, "用", "様", "other"),
                ),
            )

    def test_unknown_company_and_daily_words_become_frozen_questions(self):
        text = "新しいゼタ社の使用を確認した。"
        vocab, source, units = self.prepare(text)

        def generate(data, **kwargs):
            return {
                "edits": [],
                "questions": [
                    {
                        "source_id": "S000001",
                        "start": 3,
                        "end": 6,
                        "before": "ゼタ社",
                        "candidates": ["ゼータ社"],
                        "reason": "正式な会社名の根拠がありません。",
                        "conditions": {"contains": "ゼタ社"},
                    }
                ],
            }

        questions = vocab.discover(source, units, {}, generate)
        self.assertEqual(len(questions), 1)
        self.assertEqual(questions[0]["source"]["source_ids"], ["S000001"])
        self.assertEqual(questions[0]["kind"], "word")
        self.assertEqual(self.store.rules(), [])

    def test_overlapping_alternative_rules_do_not_apply_an_arbitrary_first_choice(self):
        text = "ニューエースの案件。"
        vocab, source, _ = self.prepare(text)
        for rid, before, after in (
            ("one", "ニューエース", "NewAce"),
            ("two", "エース", "ACE"),
        ):
            self.store.put_rule(
                {
                    "id": rid,
                    "before": before,
                    "after": after,
                    "confirmed": True,
                    "conditions": {},
                }
            )
        self.assertEqual(
            propose(source, vocab.candidates(source, text, {}), choose_all), ()
        )

    def test_conflicting_known_spellings_also_create_one_pending_question(self):
        text = "きこうの話をした。"
        vocab, source, units = self.prepare(text)
        for i, after in enumerate(("機構", "気候")):
            self.store.put_rule(
                {
                    "id": str(i),
                    "before": "きこう",
                    "after": after,
                    "confirmed": True,
                    "conditions": {},
                }
            )
        questions = vocab.discover(
            source, units, {}, lambda *a, **k: {"edits": [], "questions": []}
        )
        self.assertEqual(len(questions), 1)
        self.assertEqual(questions[0]["candidates"], ["機構", "気候"])
