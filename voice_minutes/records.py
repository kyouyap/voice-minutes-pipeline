"""Detailed records and their private, loss-aware source correspondence."""

import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

from .pipeline import Retryable

PART_SCHEMA = Path(__file__).with_name("record-part.schema.json")
SUMMARY_SCHEMA = Path(__file__).with_name("record-summary.schema.json")
CATEGORIES = ("打ち合わせ", "家族", "アイデア", "雑談")


@lru_cache
def schema_validator(path):
    return Draft202012Validator(json.loads(Path(path).read_text()))


def source_units(transcript):
    text = transcript["text"]
    if not isinstance(text, str):
        raise Retryable("record_invalid_transcript")
    spans = []
    cursor = 0
    for segment in transcript.get("segments", []):
        segment_text = segment.get("text", "").strip()
        start, end = segment.get("start"), segment.get("end")
        if not segment_text or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in (start, end)
        ) or start < 0 or end < start:
            continue
        position = text.find(segment_text, cursor)
        if position >= 0:
            spans.append((position, position + len(segment_text), start, end))
            cursor = position + len(segment_text)
    units = []
    for match in re.finditer(r"[^。！？!?\n]*(?:[。！？!?]+[ \t\r]*(?:\n[ \t\r]*)?|\n+|$)", text):
        for begin in range(match.start(), match.end(), 800):
            end = min(begin + 800, match.end())
            raw = text[begin:end]
            first = begin + len(raw) - len(raw.lstrip())
            last = end - len(raw) + len(raw.rstrip())
            timing = next((s[2:] for s in spans if s[0] <= first < last <= s[1]), (None, None))
            units.append({"id": f"S{len(units) + 1:06}", "text": raw,
                          "start": begin, "end": end,
                          "time_start": timing[0], "time_end": timing[1]})
    return units


def explicit_speakers(units):
    text = "".join(u["text"] for u in units)
    return set(re.findall(r"(?m)^\s*([A-Za-zぁ-んァ-ヶ一-龥々ー][A-Za-zぁ-んァ-ヶ一-龥々ー \t]{0,39})[：:]", text))


def _skippable(text, reason):
    text = re.sub(r"^[^：:\n]{1,40}[：:]", "", text.strip())
    plain = re.sub(r"[\s。、，,.！？!?ー〜~…]+", "", text)
    if reason == "filler":
        return plain in {"", "え", "あ", "えっと", "ええ", "あの", "その", "はい", "うん", "そうですね"}
    if reason == "greeting":
        return plain in {"こんにちは", "こんばんは", "おはよう", "おはようございます", "お疲れ様です", "お疲れさまです", "ありがとうございました", "失礼します"}
    return bool(re.fullmatch(r"[［\[(（](?:無音|拍手|音楽|通知音|笑い|ノイズ)[］\])）]", text))


def validate_part(part, units):
    try:
        schema_validator(PART_SCHEMA).validate(part)
        by_id = {u["id"]: u for u in units}
        positions = {u["id"]: i for i, u in enumerate(units)}
        speakers = explicit_speakers(units)
        used, ordered = [], []
        for section in part["sections"]:
            ancestors = {}
            for entry in section["entries"]:
                ids = entry["source_ids"]
                if not ids or any(i not in by_id for i in ids):
                    raise ValueError("source reference")
                if entry["speaker"] is not None and entry["speaker"] not in speakers:
                    raise ValueError("speaker")
                parent = entry["reply_to"]
                if parent is not None and parent not in ancestors:
                    raise ValueError("reply reference")
                depth = ancestors[parent] + 1 if parent else 0
                if depth > 2:
                    raise ValueError("reply depth")
                for source_id in ids:
                    ancestors[source_id] = depth
                ordered.extend(positions[i] for i in ids)
                used.extend(ids)
        if ordered != sorted(ordered):
            raise ValueError("order")
        for excluded in part["excluded"]:
            if not excluded["source_ids"]:
                raise ValueError("empty exclusion")
            for source_id in excluded["source_ids"]:
                if source_id not in by_id or not _skippable(by_id[source_id]["text"], excluded["reason"]):
                    raise ValueError("substantive exclusion")
                used.append(source_id)
        if len(used) != len(set(used)) or set(used) != set(by_id):
            raise ValueError("coverage")
    except Exception as error:
        if isinstance(error, Retryable):
            raise
        raise Retryable("record_invalid_part") from None


def validate_record(record):
    try:
        if set(record) != {"version", "sources", "sections", "excluded", "summary", "provenance"} or record["version"] != 2:
            raise ValueError("version")
        units = record["sources"]
        text = "".join(u["text"] for u in units)
        cursor = 0
        for i, unit in enumerate(units, 1):
            if unit["id"] != f"S{i:06}" or unit["start"] != cursor or unit["end"] != cursor + len(unit["text"]):
                raise ValueError("source positions")
            cursor = unit["end"]
        if record["provenance"]["source_hash"] != hashlib.sha256(text.encode()).hexdigest():
            raise ValueError("source hash")
        entries = [e for s in record["sections"] for e in s["entries"]]
        ids = [e["id"] for e in entries]
        if ids != [f"E{i:06}" for i in range(1, len(entries) + 1)]:
            raise ValueError("entry ids")
        by_id = {e["id"]: e for e in entries}
        part_sections = []
        for section in record["sections"]:
            clean = []
            for entry in section["entries"]:
                parent = entry["reply_to"]
                clean.append({k: v for k, v in entry.items() if k != "id"} | {
                    "reply_to": by_id[parent]["source_ids"][0] if parent else None})
            part_sections.append(section | {"entries": clean})
        validate_part({"sections": part_sections, "excluded": record["excluded"]}, units)
        summary = record["summary"]
        schema_validator(SUMMARY_SCHEMA).validate(summary)
        references = [summary["overview_refs"]]
        for key in ("highlights", "decisions", "todos", "open_questions", "uncertainties"):
            references.extend(item["entry_ids"] for item in summary[key])
        for refs in references:
            if (entries and not refs) or any(ref not in by_id for ref in refs):
                raise ValueError("summary reference")
        if any(name not in explicit_speakers(units) for name in summary["participants"]):
            raise ValueError("participants")
    except Exception as error:
        if isinstance(error, Retryable):
            raise
        raise Retryable("record_invalid_contract") from None
