"""保存済み旧形式の読取契約だけを維持する。"""

import copy
import hashlib
import math
import re
import unittest
from voice_minutes.models.job import Retryable
from voice_minutes.components.legacy_records import validate_part, validate_record


def source_units(transcript):
    text = transcript["text"]
    if not isinstance(text, str):
        raise Retryable("record_invalid_transcript")
    spans = []
    cursor = 0
    for segment in transcript.get("segments", []):
        segment_text = segment.get("text", "").strip()
        start, end = segment.get("start"), segment.get("end")
        if (
            not segment_text
            or not all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(v)
                for v in (start, end)
            )
            or start < 0
            or end < start
        ):
            break
        position = text.find(segment_text, cursor)
        if position < 0:
            # After a mismatch, repeated text cannot establish its source position.
            break
        spans.append((position, position + len(segment_text), start, end))
        cursor = position + len(segment_text)
    units = []
    for match in re.finditer(
        r"[^。！？!?\n]*(?:[。！？!?]+[ \t\r]*(?:\n[ \t\r]*)?|\n+|$)", text
    ):
        for begin in range(match.start(), match.end(), 800):
            end = min(begin + 800, match.end())
            raw = text[begin:end]
            first = begin + len(raw) - len(raw.lstrip())
            last = end - len(raw) + len(raw.rstrip())
            timing = next(
                (s[2:] for s in spans if s[0] <= first < last <= s[1]), (None, None)
            )
            units.append(
                {
                    "id": f"S{len(units) + 1:06}",
                    "text": raw,
                    "start": begin,
                    "end": end,
                    "time_start": timing[0],
                    "time_end": timing[1],
                }
            )
    return units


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
