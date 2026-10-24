import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

from voice_minutes.pipeline import Config, Retryable
from voice_minutes.records import (
    RecordBuilder,
    source_units,
    validate_part,
    validate_record,
)


def part_for(units, *, text=None):
    return {
        "sections": [
            {
                "topic": "相談",
                "category": "家族",
                "entries": [
                    {
                        "source_ids": [u["id"]],
                        "speaker": None,
                        "text": text or u["text"].strip(),
                        "reply_to": None,
                    }
                    for u in units
                ],
            }
        ],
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
            "title": "費用の相談",
            "overview": "予算は3万円。まだ未決。",
            "overview_refs": ["E000001", "E000002"],
            "category": "家族",
            "participants": [],
            "highlights": [],
            "decisions": [],
            "todos": [],
            "open_questions": [
                {"text": "どうするかは未決。", "entry_ids": ["E000002"]}
            ],
            "uncertainties": [],
        },
        "provenance": {
            "source_hash": hashlib.sha256(text.encode()).hexdigest(),
            "generator_version": "2",
        },
    }


def fake_generation(data, **kwargs):
    if data["mode"] == "detail":
        return part_for(data["units"])
    if data["mode"] == "overview":
        refs = list(
            dict.fromkeys(r for s in data["summaries"] for r in s["overview_refs"])
        )
    else:
        refs = [e["id"] for e in data["entries"]]
    return {
        "title": "会話の相談",
        "overview": "会話の内容と未決の点を整理した。",
        "overview_refs": refs[:20],
        "category": "家族",
        "participants": [],
        "highlights": [],
        "decisions": [],
        "todos": [],
        "open_questions": [],
        "uncertainties": [],
    }


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = Config(root / "inbox", root / "data", root / "logs")

    def tearDown(self):
        self.tmp.cleanup()

    def test_long_record_keeps_every_utterance_and_topic_return_in_order(self):
        text = (
            "上限3万円です。" * 900
            + "まだ承認していません。"
            + "別の話題です。" * 900
            + "最初の相談に戻ります。"
        )
        record = RecordBuilder(self.cfg, fake_generation)({"text": text})
        entries = [e for s in record["sections"] for e in s["entries"]]
        self.assertEqual("".join(e["text"] for e in entries), text)
        self.assertEqual(len(entries), 1802)
        self.assertEqual(entries[-1]["text"], "最初の相談に戻ります。")
        validate_record(record)

    def test_part_checkpoints_are_reused_but_legacy_checkpoints_are_not(self):
        requests = []

        def generate(data, **kwargs):
            requests.append(data["mode"])
            return fake_generation(data, **kwargs)

        text = "まだ決めていません。" * 900
        key = hashlib.sha256(text.encode()).hexdigest()
        legacy = self.cfg.data / "summaries" / (key + ".parts")
        legacy.mkdir(parents=True)
        (legacy / "00000.json").write_text('{"title":"旧要約を使ってはいけない"}')
        builder = RecordBuilder(self.cfg, generate)
        first = builder({"text": text})
        self.assertIn("detail", requests)
        requests.clear()
        second = builder({"text": text})
        self.assertEqual(first, second)
        self.assertEqual(requests, [])

    def test_incomplete_generated_part_is_split_without_losing_content(self):
        calls = 0

        def generate(data, **kwargs):
            nonlocal calls
            if data["mode"] == "detail":
                calls += 1
                if calls == 1:
                    return part_for(data["units"][:1])
            return fake_generation(data, **kwargs)

        record = RecordBuilder(self.cfg, generate)(
            {"text": "予算3万円です。まだ未決です。来週相談します。"}
        )
        self.assertEqual(
            "".join(e["text"] for s in record["sections"] for e in s["entries"]),
            "予算3万円です。まだ未決です。来週相談します。",
        )
        self.assertGreater(calls, 1)

    def test_invalid_single_unit_cannot_be_silently_dropped(self):
        def generate(data, **kwargs):
            return {"sections": [], "excluded": []}

        with self.assertRaises(Retryable):
            RecordBuilder(self.cfg, generate)({"text": "合意していません。"})


class SourceTests(unittest.TestCase):
    def test_units_preserve_all_text_and_offsets(self):
        text = "佐藤: 上限は3万円。\n田中: まだ決めません。\n"
        units = source_units({"text": text, "segments": []})
        self.assertEqual("".join(u["text"] for u in units), text)
        self.assertEqual([u["id"] for u in units], ["S000001", "S000002"])
        for unit in units:
            self.assertEqual(text[unit["start"] : unit["end"]], unit["text"])
            self.assertIsNone(unit["time_start"])

    def test_large_single_sentence_splits_without_loss(self):
        text = "あ" * 2500
        units = source_units({"text": text, "segments": []})
        self.assertEqual("".join(u["text"] for u in units), text)
        self.assertTrue(all(len(u["text"]) <= 800 for u in units))

    def test_only_matching_segment_times_are_used(self):
        units = source_units(
            {
                "text": "予算は3万円。まだ未決。",
                "segments": [
                    {"text": "予算は3万円。", "start": 10, "end": 12},
                    {"text": "決定しました。", "start": 12, "end": 15},
                ],
            }
        )
        self.assertEqual((units[0]["time_start"], units[0]["time_end"]), (10, 12))
        self.assertIsNone(units[1]["time_start"])


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.units = source_units(
            {"text": "上限は3万円です。まだ決めていません。", "segments": []}
        )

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
