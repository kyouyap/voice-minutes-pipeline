"""Detailed records and their private, loss-aware source correspondence."""

import hashlib
import json
import math
import re
import sqlite3
from dataclasses import asdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

from .pipeline import Retryable
from .pipeline import atomic_json
from .prompts import (
    DETAIL_PROMPT,
    ENRICHED_DETAIL_PROMPT,
    RECONCILE_PROMPT,
    SUMMARY_PROMPT,
)

PART_SCHEMA = Path(__file__).with_name("record-part.schema.json")
SUMMARY_SCHEMA = Path(__file__).with_name("record-summary.schema.json")
RECONCILE_SCHEMA = Path(__file__).with_name("record-reconcile.schema.json")
ENRICHMENT_SCHEMA = Path(__file__).with_name("record-enrichment.schema.json")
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


def explicit_speakers(units):
    text = "".join(u["text"] for u in units)
    return set(
        re.findall(
            r"(?m)^\s*([A-Za-zぁ-んァ-ヶ一-龥々ー][A-Za-zぁ-んァ-ヶ一-龥々ー \t]{0,39})[：:]",
            text,
        )
    )


def _skippable(text, reason):
    text = re.sub(r"^[^：:\n]{1,40}[：:]", "", text.strip())
    plain = re.sub(r"[\s。、，,.！？!?ー〜~…]+", "", text)
    if reason == "filler":
        return plain in {
            "",
            "え",
            "あ",
            "えっと",
            "ええ",
            "あの",
            "その",
            "はい",
            "うん",
            "そうですね",
        }
    if reason == "greeting":
        return plain in {
            "こんにちは",
            "こんばんは",
            "おはよう",
            "おはようございます",
            "お疲れ様です",
            "お疲れさまです",
            "ありがとうございました",
            "失礼します",
        }
    return bool(
        re.fullmatch(r"[［\[(（](?:無音|拍手|音楽|通知音|笑い|ノイズ)[］\])）]", text)
    )


def validate_part(part, units):
    try:
        schema_validator(PART_SCHEMA).validate(part)
        by_id = {u["id"]: u for u in units}
        positions = {u["id"]: i for i, u in enumerate(units)}
        speakers = explicit_speakers(units)
        speakers.update(
            u["verified_speaker"] for u in units if u.get("verified_speaker")
        )
        used, ordered = [], []
        for section in part["sections"]:
            ancestors = {}
            for entry in section["entries"]:
                ids = entry["source_ids"]
                if not ids or any(i not in by_id for i in ids):
                    raise ValueError("source reference")
                if entry["speaker"] is not None and entry["speaker"] not in speakers:
                    raise ValueError("speaker")
                if any("speaker_state" in by_id[i] for i in ids):
                    groups = {by_id[i].get("speaker_group") for i in ids}
                    if len(groups) > 1:
                        raise ValueError("mixed speaker groups")
                    if entry["speaker"] is not None and any(
                        entry["speaker"]
                        not in (
                            {by_id[i].get("verified_speaker")}
                            | explicit_speakers([by_id[i]])
                        )
                        for i in ids
                    ):
                        raise ValueError("speaker outside confirmed source")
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
                if source_id not in by_id or not _skippable(
                    by_id[source_id]["text"], excluded["reason"]
                ):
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
        if record.get("version") not in (2, 3) or set(record) != (
            {"version", "sources", "sections", "excluded", "summary", "provenance"}
            | ({"annotations"} if record.get("version") == 3 else set())
        ):
            raise ValueError("version")
        units = record["sources"]
        text = "".join(u["text"] for u in units)
        cursor = 0
        for i, unit in enumerate(units, 1):
            if (
                unit["id"] != f"S{i:06}"
                or unit["start"] != cursor
                or unit["end"] != cursor + len(unit["text"])
            ):
                raise ValueError("source positions")
            cursor = unit["end"]
        if (
            record["provenance"]["source_hash"]
            != hashlib.sha256(text.encode()).hexdigest()
        ):
            raise ValueError("source hash")
        entries = [e for s in record["sections"] for e in s["entries"]]
        display_units = (
            enriched_units(units, record["annotations"])
            if record["version"] == 3
            else units
        )
        ids = [e["id"] for e in entries]
        if ids != [f"E{i:06}" for i in range(1, len(entries) + 1)]:
            raise ValueError("entry ids")
        by_id = {e["id"]: e for e in entries}
        part_sections = []
        for section in record["sections"]:
            clean = []
            for entry in section["entries"]:
                parent = entry["reply_to"]
                clean.append(
                    {k: v for k, v in entry.items() if k != "id"}
                    | {"reply_to": by_id[parent]["source_ids"][0] if parent else None}
                )
            part_sections.append(section | {"entries": clean})
        validate_part(
            {"sections": part_sections, "excluded": record["excluded"]}, display_units
        )
        speakers = explicit_speakers(display_units) | {
            u["verified_speaker"] for u in display_units if u.get("verified_speaker")
        }
        _validate_summary(record["summary"], by_id, speakers)
        if record["version"] == 3:
            _validate_commitments(record["summary"], by_id)
    except Exception as error:
        if isinstance(error, Retryable):
            raise
        raise Retryable("record_invalid_contract") from None


def enriched_units(units, annotations):
    from .memory_types import TextCorrection
    from .vocabulary import apply_to_units

    schema_validator(ENRICHMENT_SCHEMA).validate(annotations)
    raw = "".join(u["text"] for u in units)
    if annotations["source_hash"] != hashlib.sha256(raw.encode()).hexdigest():
        raise ValueError("enrichment source hash")
    by_id = {u["id"]: u for u in units}
    decisions = {}
    for decision in annotations["speakers"]:
        sid = decision["source_id"]
        state = decision["state"]
        refs = decision["evidence_refs"]
        if sid not in by_id or sid in decisions:
            raise ValueError("enrichment source id")
        if state in ("confirmed", "matched"):
            if not decision["person_id"] or not refs:
                raise ValueError("missing identity evidence")
            if state == "confirmed" and not any(r.startswith("feedback") for r in refs):
                raise ValueError("missing human confirmation")
            if state == "matched" and not all(
                any(r.startswith(prefix) for r in refs)
                for prefix in ("voice:", "analysis:", "policy:")
            ):
                raise ValueError("missing match evidence")
        decisions[sid] = decision
    corrections = tuple(TextCorrection(**c) for c in annotations["corrections"])
    result = apply_to_units(units, corrections)
    for unit in result:
        decision = decisions.get(unit["id"], {})
        unit["speaker_state"] = decision.get("state", "unresolved")
        unit["verified_speaker"] = (
            decision.get("display_name")
            if unit["speaker_state"] in ("confirmed", "matched")
            else None
        )
        track = next(
            (r for r in decision.get("evidence_refs", []) if r.startswith("track:")),
            None,
        )
        unit["speaker_group"] = (
            decision.get("person_id") if unit["verified_speaker"] else track
        )
        unit["speaker_refs"] = decision.get("evidence_refs", [])
        unit["correction_refs"] = [
            c.rule_id for c in corrections if c.source_id == unit["id"]
        ]
        pid = decision.get("person_id")
        unit["knowledge_refs"] = [
            r
            for r in annotations["knowledge_refs"]
            if (pid and pid in r)
            or r in {"rule:" + rid for rid in unit["correction_refs"]}
        ]
    return result


def _validate_commitments(summary, entries):
    uncertain = re.compile(
        r"(?:担当|誰が|引き受け|約束|承認|合意).{0,16}(?:未定|決めていない|決まっていない|していない|されていない)"
    )
    for item in summary["todos"] + summary["decisions"]:
        if any(uncertain.search(entries[ref]["text"]) for ref in item["entry_ids"]):
            raise ValueError("unconfirmed commitment")


def _validate_summary(summary, by_id, speakers):
    schema_validator(SUMMARY_SCHEMA).validate(summary)
    references = [summary["overview_refs"]]
    for key in ("highlights", "decisions", "todos", "open_questions", "uncertainties"):
        references.extend(item["entry_ids"] for item in summary[key])
    for refs in references:
        if (by_id and not refs) or any(ref not in by_id for ref in refs):
            raise ValueError("summary reference")
    if any(name not in speakers for name in summary["participants"]):
        raise ValueError("participants")
    for todo in summary["todos"]:
        _validate_attribution(todo, by_id)


def _validate_attribution(todo, by_id):
    evidence = " ".join(
        by_id[i]["text"] + " " + (by_id[i]["speaker"] or "") for i in todo["entry_ids"]
    )
    if any(
        todo[key] is not None and todo[key] not in evidence
        for key in ("assignee", "due")
    ):
        raise ValueError("task attribution")


def _batches(items, limit, measure):
    group, size = [], 0
    for item in items:
        length = measure(item)
        if group and size + length > limit:
            yield group
            group, size = [], 0
        group.append(item)
        size += length
    if group:
        yield group


class RecordBuilder:
    """Checkpoint each bounded generation; concatenate details without reduction."""

    def __init__(self, cfg, generate):
        self.cfg, self.generate = cfg, generate
        version = (
            DETAIL_PROMPT
            + SUMMARY_PROMPT
            + RECONCILE_PROMPT
            + "units800/detail6000/summary6000/context2-v3"
            + cfg.codex_model
        ).encode()
        version += (
            PART_SCHEMA.read_bytes()
            + SUMMARY_SCHEMA.read_bytes()
            + RECONCILE_SCHEMA.read_bytes()
        )
        self.version = hashlib.sha256(version).hexdigest()

    def _cached(self, folder, data, prompt, schema, validate):
        key = hashlib.sha256(
            json.dumps(data, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        path = folder / (key + ".json")
        if path.is_file():
            try:
                value = json.loads(path.read_text())
                validate(value)
                return value
            except (ValueError, Retryable):
                pass
        value = self.generate(data, prompt=prompt, schema=schema)
        validate(value)
        atomic_json(path, value)
        return value

    def _detail(self, folder, units, context, speakers):
        enriched = any("speaker_state" in u for u in units)
        if enriched:
            speakers = explicit_speakers(units) | {
                u["verified_speaker"] for u in units if u.get("verified_speaker")
            }
        data = {
            "mode": "detail",
            "units": [{k: v for k, v in u.items() if k != "raw_text"} for u in units]
            if enriched
            else units,
            "context": context,
            "allowed_speakers": sorted(speakers),
            "allowed_exclusions": {
                u["id"]: reasons
                for u in units
                if (
                    reasons := [
                        reason
                        for reason in ("filler", "greeting", "non_speech")
                        if _skippable(u["text"], reason)
                    ]
                )
            },
        }
        if enriched:
            data["context"] = [
                {k: v for k, v in u.items() if k != "raw_text"} for u in context
            ]
            data["knowledge_context"] = self._knowledge_context(units)
        for attempt in range(2):
            try:
                value = self._cached(
                    folder,
                    data,
                    ENRICHED_DETAIL_PROMPT
                    if any("speaker_state" in u for u in units)
                    else DETAIL_PROMPT,
                    PART_SCHEMA,
                    lambda v: validate_part(v, units),
                )

                return [value]
            except Retryable as error:
                if error.code not in {"record_invalid_part", "codex_invalid_schema"}:
                    raise
                if attempt == 0:
                    data = data | {"correction": error.code}
                    continue
                if len(units) < 2:
                    raise
                middle = len(units) // 2
                return self._detail(
                    folder, units[:middle], context, speakers
                ) + self._detail(
                    folder, units[middle:], (context + units[:middle])[-2:], speakers
                )

    def _knowledge_context(self, units):
        path = self.cfg.data / "state.sqlite3"
        if not path.is_file():
            return []
        from .memory_store import MemoryStore

        people = {u["speaker_group"] for u in units if u.get("verified_speaker")}
        if not people:
            return []
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='memory_questions'"
            ).fetchone():
                return []
            return MemoryStore(db, scope="normal").person_context(people)

    def _metadata(self, folder, data, available, speakers):
        def validate(value):
            try:
                _validate_summary(value, available, speakers)
                owned = {e["id"] for e in data.get("entries", [])}
                for key in (
                    "highlights",
                    "decisions",
                    "todos",
                    "open_questions",
                    "uncertainties",
                ):
                    if any(
                        not owned.intersection(item["entry_ids"]) for item in value[key]
                    ):
                        raise ValueError("summary ownership")
                if data["mode"] == "overview" and value["participants"]:
                    raise ValueError("overview participants")
                if data.get("evidence_mode") == "annotated":
                    _validate_commitments(value, available)
            except Exception:
                raise Retryable("record_invalid_summary") from None

        return self._cached(folder, data, SUMMARY_PROMPT, SUMMARY_SCHEMA, validate)

    def _reconcile(self, folder, summary, entries):
        by_id = {e["id"]: e for e in entries}
        positions = {e["id"]: i for i, e in enumerate(entries)}
        candidates = {}
        for kind in ("decisions", "todos", "open_questions"):
            for value in summary[kind]:
                item_id = f"I{len(candidates) + 1:06}"
                candidates[item_id] = {"item_id": item_id, "kind": kind, "value": value}
        previous = []
        for group in _batches(entries, 6000, lambda e: len(e["text"]) + 100):
            eligible = [
                item | {"evidence": [by_id[r] for r in item["value"]["entry_ids"]]}
                for item in candidates.values()
                if max(positions[r] for r in item["value"]["entry_ids"])
                < positions[group[-1]["id"]]
            ]
            for batch in _batches(
                eligible, 6000, lambda c: len(json.dumps(c, ensure_ascii=False))
            ):
                offered = {c["item_id"]: c for c in batch}
                current = {e["id"] for e in group}

                def validate(value):
                    try:
                        schema_validator(RECONCILE_SCHEMA).validate(value)
                        seen = set()
                        for action in value["inactive"] + value["updated_todos"]:
                            item_id = action["item_id"]
                            if item_id not in offered or item_id in seen:
                                raise ValueError("candidate reference")
                            seen.add(item_id)
                            item = offered[item_id]
                            last = max(positions[r] for r in item["value"]["entry_ids"])
                            if any(
                                r not in current or positions[r] <= last
                                for r in action["entry_ids"]
                            ):
                                raise ValueError("later evidence")
                            reason = action.get("reason")
                            if reason == "completed" and item["kind"] != "todos":
                                raise ValueError("completed non-task")
                            if (
                                reason == "resolved"
                                and item["kind"] != "open_questions"
                            ):
                                raise ValueError("resolved non-question")
                            if reason is None:
                                if item["kind"] != "todos":
                                    raise ValueError("updated non-task")
                                updated = item["value"] | {
                                    k: action[k] for k in ("assignee", "due")
                                }
                                updated["entry_ids"] = (
                                    item["value"]["entry_ids"] + action["entry_ids"]
                                )
                                _validate_attribution(updated, by_id)
                    except Exception:
                        raise Retryable("record_invalid_reconciliation") from None

                data = {
                    "mode": "reconcile",
                    "candidates": batch,
                    "entries": group,
                    "context": previous[-2:],
                }
                value = self._cached(
                    folder, data, RECONCILE_PROMPT, RECONCILE_SCHEMA, validate
                )
                for action in value["inactive"]:
                    del candidates[action["item_id"]]
                for action in value["updated_todos"]:
                    item = candidates[action["item_id"]]
                    item["value"] = item["value"] | {
                        "assignee": action["assignee"],
                        "due": action["due"],
                        "entry_ids": list(
                            dict.fromkeys(
                                item["value"]["entry_ids"] + action["entry_ids"]
                            )
                        ),
                    }
            previous.extend(group)
        for kind in ("decisions", "todos", "open_questions"):
            summary[kind] = [
                item["value"] for item in candidates.values() if item["kind"] == kind
            ]

    def _summary(self, folder, sections, speakers, *, enriched=False):
        entries = [
            entry | {"topic": s["topic"], "category": s["category"]}
            for s in sections
            for entry in s["entries"]
        ]
        if not entries:
            return {
                "title": "会話記録",
                "overview": "挨拶や相槌のみで、実質的な会話は確認できませんでした。",
                "overview_refs": [],
                "category": "雑談",
                "participants": [],
                "highlights": [],
                "decisions": [],
                "todos": [],
                "open_questions": [],
                "uncertainties": [],
            }
        summaries, previous = [], []
        for group in _batches(entries, 6000, lambda e: len(e["text"]) + 100):
            data = {
                "mode": "summary",
                "entries": group,
                "context": previous[-2:],
                "allowed_speakers": sorted(speakers),
            }
            if enriched:
                data["evidence_mode"] = "annotated"
            available = {e["id"]: e for e in group + previous[-2:]}
            summary = self._metadata(folder, data, available, speakers)
            summaries.append(summary)
            previous.extend(group)
        result = dict(summaries[0])
        for key in (
            "highlights",
            "decisions",
            "todos",
            "open_questions",
            "uncertainties",
            "participants",
        ):
            combined, seen = [], set()
            for summary in summaries:
                for item in summary[key]:
                    fingerprint = json.dumps(item, ensure_ascii=False, sort_keys=True)
                    if fingerprint not in seen:
                        seen.add(fingerprint)
                        combined.append(item)
            result[key] = combined
        self._reconcile(folder, result, entries)
        overviews = [
            {k: s[k] for k in ("title", "overview", "category", "overview_refs")}
            for s in summaries
        ]
        for overview in overviews:
            overview["overview_refs"] = overview["overview_refs"][:80]
        for depth in range(8):
            if len(overviews) == 1:
                result.update(overviews[0])
                return result
            reduced = []
            for group in _batches(
                overviews, 10000, lambda s: len(json.dumps(s, ensure_ascii=False))
            ):
                refs = {ref for s in group for ref in s["overview_refs"]}
                available = {e["id"]: e for e in entries if e["id"] in refs}
                value = self._metadata(
                    folder,
                    {
                        "mode": "overview",
                        "summaries": group,
                        "allowed_speakers": sorted(speakers),
                    },
                    available,
                    speakers,
                )
                reduced.append(
                    {
                        k: value[k]
                        for k in ("title", "overview", "category", "overview_refs")
                    }
                )
            overviews = reduced
        raise Retryable("record_overview_too_large")

    def __call__(self, transcript, *, enrichment=None):
        if transcript.get("visibility") == "local" or transcript.get("local_only"):
            raise Retryable("record_local_only")
        raw_units = source_units(transcript)
        units = raw_units
        if not transcript["text"].strip() or not units:
            raise Retryable("record_empty_transcript")
        source_hash = hashlib.sha256(transcript["text"].encode()).hexdigest()
        generator_version = self.version
        annotations = None
        if enrichment is not None:
            try:
                annotations = json.loads(
                    json.dumps(asdict(enrichment), ensure_ascii=False)
                )
                units = enriched_units(raw_units, annotations)
            except Exception:
                raise Retryable("record_invalid_enrichment") from None
            generator_version = hashlib.sha256(
                (self.version + ENRICHED_DETAIL_PROMPT).encode()
                + ENRICHMENT_SCHEMA.read_bytes()
            ).hexdigest()
        key = hashlib.sha256((source_hash + generator_version).encode()).hexdigest()
        folder = (
            self.cfg.data
            / "summaries"
            / (key + (".records-v3.parts" if annotations else ".records-v2.parts"))
        )
        speakers = explicit_speakers(units)
        if annotations:
            speakers |= {
                u["verified_speaker"] for u in units if u.get("verified_speaker")
            }
        unit_by_id = {u["id"]: u for u in units}
        sections, excluded, preceding, by_source = [], [], [], {}
        count = 0
        for group in _batches(
            units, 6000, lambda u: len(u.get("raw_text", u["text"])) + 50
        ):
            for part in self._detail(folder, group, preceding[-2:], speakers):
                for section in part["sections"]:
                    entries = []
                    for entry in section["entries"]:
                        if annotations and entry["speaker"] is None:
                            names = {
                                unit_by_id[s].get("verified_speaker")
                                for s in entry["source_ids"]
                            }
                            if len(names) == 1 and None not in names:
                                entry = entry | {"speaker": names.pop()}
                        count += 1
                        entry_id = f"E{count:06}"
                        parent = (
                            by_source[entry["reply_to"]] if entry["reply_to"] else None
                        )
                        entries.append(entry | {"id": entry_id, "reply_to": parent})
                        for source_id in entry["source_ids"]:
                            by_source[source_id] = entry_id
                    if entries:
                        sections.append(section | {"entries": entries})
                excluded.extend(part["excluded"])
            preceding.extend(group)
        record = {
            "version": 3 if annotations else 2,
            "sources": raw_units,
            "sections": sections,
            "excluded": excluded,
            "summary": self._summary(
                folder, sections, speakers, enriched=bool(annotations)
            ),
            "provenance": {
                "source_hash": source_hash,
                "generator_version": generator_version,
            },
        }
        if annotations:
            record["annotations"] = annotations
        validate_record(record)
        return record
