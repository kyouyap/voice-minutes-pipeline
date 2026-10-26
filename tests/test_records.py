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
    if data["mode"] == "reconcile":
        return {"inactive": [], "updated_todos": []}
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
                if calls <= 2:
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

    def test_rejected_greeting_exclusion_gets_corrective_generation(self):
        attempts = []

        def generate(data, **kwargs):
            if data["mode"] == "detail":
                attempts.append(data)
                if not data.get("correction"):
                    return {
                        "sections": [],
                        "excluded": [{"source_ids": ["S000001"], "reason": "greeting"}],
                    }
            return fake_generation(data, **kwargs)

        record = RecordBuilder(self.cfg, generate)({"text": "乾杯!"})
        self.assertEqual(record["sections"][0]["entries"][0]["text"], "乾杯!")
        self.assertEqual(record["excluded"], [])
        self.assertEqual(len(attempts), 2)

    def test_generator_is_given_exact_supported_exclusion_choices(self):
        requests = []

        def generate(data, **kwargs):
            if data["mode"] == "detail":
                requests.append(data)
            return fake_generation(data, **kwargs)

        RecordBuilder(self.cfg, generate)(
            {"text": "こんにちは。乾杯!上限は3万円です。"}
        )
        self.assertEqual(
            requests[0].get("allowed_exclusions"), {"S000001": ["greeting"]}
        )

    def test_retry_regenerates_summary_with_unsupported_due_date(self):
        corrected, summary_calls = False, []

        def generate(data, **kwargs):
            result = fake_generation(data, **kwargs)
            if data["mode"] == "summary":
                summary_calls.append(data["mode"])
                result["todos"] = [
                    {
                        "task": "予約する",
                        "assignee": None,
                        "due": "十二日" if corrected else "12日",
                        "entry_ids": [data["entries"][0]["id"]],
                    }
                ]
            return result

        transcript = {"text": "十二日までに予約を引き受けます。"}
        builder = RecordBuilder(self.cfg, generate)
        with self.assertRaises(Retryable):
            builder(transcript)
        corrected = True
        record = builder(transcript)
        self.assertEqual(record["summary"]["todos"][0]["due"], "十二日")
        self.assertEqual(len(summary_calls), 2)

    def test_later_cancellation_or_completion_removes_stale_todo(self):
        for ending, reason in (
            ("旅行は中止です。先ほどのホテルの予約は不要です。", "cancelled"),
            ("先ほど引き受けたホテルの予約は完了しました。", "completed"),
        ):
            with self.subTest(reason=reason):
                requests = []

                def generate(data, **kwargs):
                    result = fake_generation(data, **kwargs)
                    text = "".join(e["text"] for e in data.get("entries", []))
                    if data["mode"] == "summary" and "引き受けます" in text:
                        ref = next(
                            e["id"]
                            for e in data["entries"]
                            if "引き受けます" in e["text"]
                        )
                        result["todos"] = [
                            {
                                "task": "ホテルを予約する",
                                "assignee": None,
                                "due": None,
                                "entry_ids": [ref],
                            }
                        ]
                    if data["mode"] == "reconcile":
                        requests.append(data)
                        refs = [
                            e["id"]
                            for e in data["entries"]
                            if "不要です" in e["text"] or "完了しました" in e["text"]
                        ]
                        if refs:
                            result["inactive"] = [
                                {
                                    "item_id": c["item_id"],
                                    "reason": reason,
                                    "entry_ids": refs,
                                }
                                for c in data["candidates"]
                            ]
                    return result

                text = (
                    "ホテルの予約を引き受けます。"
                    + "最近の天気の話です。" * 600
                    + ending
                )
                record = RecordBuilder(self.cfg, generate)({"text": text})
                self.assertEqual(record["summary"]["todos"], [])
                self.assertTrue(requests)
                self.assertEqual(
                    "".join(
                        e["text"] for s in record["sections"] for e in s["entries"]
                    ),
                    text,
                )

    def test_later_deadline_change_updates_todo_and_preserves_unrelated_item(self):
        def generate(data, **kwargs):
            result = fake_generation(data, **kwargs)
            text = "".join(e["text"] for e in data.get("entries", []))
            if data["mode"] == "summary" and "引き受けます" in text:
                ref = data["entries"][0]["id"]
                result["todos"] = [
                    {
                        "task": "ホテルを予約する",
                        "assignee": None,
                        "due": "十二日",
                        "entry_ids": [ref],
                    }
                ]
                result["open_questions"] = [
                    {"text": "移動手段は未決", "entry_ids": [data["entries"][1]["id"]]}
                ]
            if data["mode"] == "reconcile":
                refs = [e["id"] for e in data["entries"] if "十四日" in e["text"]]
                if refs:
                    result["updated_todos"] = [
                        {
                            "item_id": c["item_id"],
                            "assignee": None,
                            "due": "十四日",
                            "entry_ids": refs,
                        }
                        for c in data["candidates"]
                        if c["kind"] == "todos"
                    ]
            return result

        text = (
            "ホテルの予約は十二日までに引き受けます。移動手段は未決です。"
            + "最近の天気の話です。" * 600
            + "ホテル予約の期限は十四日に変更します。"
        )
        record = RecordBuilder(self.cfg, generate)({"text": text})
        self.assertEqual(record["summary"]["todos"][0]["due"], "十四日")
        self.assertEqual(len(record["summary"]["todos"][0]["entry_ids"]), 2)
        self.assertEqual(len(record["summary"]["open_questions"]), 1)

    def test_reconciliation_requires_later_evidence_and_literal_due_date(self):
        for invalid in ("earlier_evidence", "unknown_evidence", "invented_due"):
            with self.subTest(invalid=invalid):

                def generate(data, **kwargs):
                    result = fake_generation(data, **kwargs)
                    if data["mode"] == "summary":
                        result["todos"] = [
                            {
                                "task": "予約する",
                                "assignee": None,
                                "due": None,
                                "entry_ids": [data["entries"][0]["id"]],
                            }
                        ]
                    if data["mode"] == "reconcile":
                        item_id = data["candidates"][0]["item_id"]
                        if invalid == "invented_due":
                            result["updated_todos"] = [
                                {
                                    "item_id": item_id,
                                    "assignee": None,
                                    "due": "26日",
                                    "entry_ids": [data["entries"][-1]["id"]],
                                }
                            ]
                        else:
                            ref = (
                                data["entries"][0]["id"]
                                if invalid == "earlier_evidence"
                                else "E999999"
                            )
                            result["inactive"] = [
                                {
                                    "item_id": item_id,
                                    "reason": "cancelled",
                                    "entry_ids": [ref],
                                }
                            ]
                    return result

                with self.assertRaisesRegex(Retryable, "record_invalid_reconciliation"):
                    RecordBuilder(self.cfg, generate)(
                        {"text": "予約を引き受けます。まだ準備中です。"}
                    )

        record = RecordBuilder(self.cfg, fake_generation)(
            {"text": "予約を引き受けます。まだ準備中です。"}
        )
        self.assertEqual(len(record["summary"]["todos"]), 1)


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

    def test_mismatch_does_not_assign_later_time_to_repeated_earlier_text(self):
        units = source_units(
            {
                "text": "はい。改訂後の内容です。はい。",
                "segments": [
                    {"text": "はい。元の内容です。", "start": 0, "end": 5},
                    {"text": "はい。", "start": 100, "end": 101},
                ],
            }
        )
        self.assertTrue(all(unit["time_start"] is None for unit in units))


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
