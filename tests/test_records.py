import copy
import hashlib
import unittest

from voice_minutes.pipeline import Retryable
from voice_minutes.records import source_units, validate_part, validate_record


def part_for(units, *, text=None):
    return {
        "sections": [{"topic": "相談", "category": "家族", "entries": [
            {"source_ids": [u["id"]], "speaker": None,
             "text": text or u["text"].strip(), "reply_to": None}
            for u in units
        ]}],
        "excluded": [],
    }


def record_fixture(text="上限は3万円です。まだ決めていません。"):
    units = source_units({"text": text, "segments": []})
    part = part_for(units)
    for i, entry in enumerate(part["sections"][0]["entries"], 1):
        entry["id"] = f"E{i:06}"
    return {
        "version": 2,
        "sources": units,
        "sections": part["sections"],
        "excluded": [],
        "summary": {
            "title": "費用の相談", "overview": "予算は3万円。まだ未決。",
            "overview_refs": ["E000001", "E000002"], "category": "家族",
            "participants": [], "highlights": [], "decisions": [], "todos": [],
            "open_questions": [{"text": "どうするかは未決。", "entry_ids": ["E000002"]}],
            "uncertainties": [],
        },
        "provenance": {"source_hash": hashlib.sha256(text.encode()).hexdigest(), "generator_version": "2"},
    }


class SourceTests(unittest.TestCase):
    def test_units_preserve_all_text_and_offsets(self):
        text = "佐藤: 上限は3万円。\n田中: まだ決めません。\n"
        units = source_units({"text": text, "segments": []})
        self.assertEqual("".join(u["text"] for u in units), text)
        self.assertEqual([u["id"] for u in units], ["S000001", "S000002"])
        for unit in units:
            self.assertEqual(text[unit["start"]:unit["end"]], unit["text"])
            self.assertIsNone(unit["time_start"])

    def test_large_single_sentence_splits_without_loss(self):
        text = "あ" * 2500
        units = source_units({"text": text, "segments": []})
        self.assertEqual("".join(u["text"] for u in units), text)
        self.assertTrue(all(len(u["text"]) <= 800 for u in units))

    def test_only_matching_segment_times_are_used(self):
        units = source_units({"text": "予算は3万円。まだ未決。", "segments": [
            {"text": "予算は3万円。", "start": 10, "end": 12},
            {"text": "決定しました。", "start": 12, "end": 15},
        ]})
        self.assertEqual((units[0]["time_start"], units[0]["time_end"]), (10, 12))
        self.assertIsNone(units[1]["time_start"])


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.units = source_units({"text": "上限は3万円です。まだ決めていません。", "segments": []})

    def test_complete_part_is_accepted(self):
        validate_part(part_for(self.units), self.units)

    def test_missing_or_repeated_sources_are_rejected(self):
        for bad in (self.units[:1], self.units + self.units[:1]):
            with self.subTest(count=len(bad)), self.assertRaises(Retryable):
                validate_part(part_for(bad), self.units)

    def test_unknown_source_and_reversed_order_are_rejected(self):
        part = part_for(self.units)
        part["sections"][0]["entries"][0]["source_ids"] = ["S999999"]
        with self.assertRaises(Retryable):
            validate_part(part, self.units)
        with self.assertRaises(Retryable):
            validate_part(part_for(self.units[::-1]), self.units)

    def test_unknown_speaker_is_not_inferred(self):
        part = part_for(self.units)
        part["sections"][0]["entries"][0]["speaker"] = "お父さん"
        with self.assertRaises(Retryable):
            validate_part(part, self.units)

    def test_substantive_content_cannot_be_excluded_as_filler(self):
        part = part_for(self.units[1:])
        part["excluded"] = [{"source_ids": [self.units[0]["id"]], "reason": "filler"}]
        with self.assertRaises(Retryable):
            validate_part(part, self.units)

    def test_real_filler_can_be_excluded(self):
        units = source_units({"text": "えっと。上限3万円です。", "segments": []})
        part = part_for(units[1:])
        part["excluded"] = [{"source_ids": [units[0]["id"]], "reason": "filler"}]
        validate_part(part, units)

    def test_summary_references_must_exist(self):
        record = record_fixture()
        validate_record(record)
        record["summary"]["open_questions"][0]["entry_ids"] = ["E999999"]
        with self.assertRaises(Retryable):
            validate_record(record)

    def test_record_source_hash_and_duplicate_entry_ids_are_checked(self):
        original = record_fixture()
        for mutate in (
            lambda r: r["provenance"].update(source_hash="wrong"),
            lambda r: r["sections"][0]["entries"][1].update(id="E000001"),
        ):
            record = copy.deepcopy(original)
            mutate(record)
            with self.assertRaises(Retryable):
                validate_record(record)


if __name__ == "__main__":
    unittest.main()
