"""Literal raw-ASR ranges, with confirmed semantic rules rather than global replace."""

import dataclasses
import json
import re
from pathlib import Path

from .memory_types import SourceRef, TextCorrection
from .memory_store import encoded, fingerprint
from .records import schema_validator
from .prompts import WORD_CORRECTIONS_PROMPT

WORD_SCHEMA = Path(__file__).with_name("word-corrections.schema.json")
PROTECTED = re.compile(
    r"\d|[〇零一二三四五六七八九十百千万億兆]+(?:個|人|件|円|日|月|年|時|分|秒|回|割|パーセント)|"
    r"ない|ません|なかった|禁止|不要|未定|未承認|不参加|キャンセル|今日|明日|来週|今週|期限|曜日|月末"
)


def _safe(before, after):
    return bool(
        before
        and after
        and before != after
        and len(before) <= 80
        and len(after) <= 80
        and not PROTECTED.search(before + after)
        and "\n" not in after
        and not any(
            re.fullmatch("[〇零一二三四五六七八九十百千万億兆]+", s)
            for s in (before, after)
        )
    )


def _choices(packages):
    groups = {}
    for rule in packages:
        rank = (
            int(bool(rule.get("deterministic"))),
            len(rule.get("conditions", {})),
            len(rule.get("conditions", {}).get("contains", "")),
        )
        for match in rule["matches"]:
            key = (match["source_id"], match["start"], match["end"])
            groups.setdefault(key, []).append((rank, match))
    return {
        key: [m for rank, m in values if rank == max(r for r, m in values)]
        for key, values in groups.items()
    }


def _applies(rule, unit, context):
    conditions = rule.get("conditions", {})
    if not set(conditions) <= {"contains", "company_id", "person_id", "meaning"}:
        return False
    local = context.get("units", {}).get(unit["id"], {})
    return all(
        (value in unit["text"] if key == "contains" else local.get(key) == value)
        for key, value in conditions.items()
    )


class Vocabulary:
    def __init__(self, store):
        self.store = store

    def candidates(self, source: SourceRef, text: str, context: dict):
        self.store._source(source)
        units = [
            u
            for u in self.store.units(source.recording_id, source.asr_hash)
            if u["id"] in source.source_ids
        ]
        if "".join(u["text"] for u in units) != text:
            raise ValueError("vocabulary_requires_raw_source")
        result = []
        for rule in self.store.rules():
            if not rule.get("confirmed") or not _safe(
                rule.get("before", ""), rule.get("after", "")
            ):
                continue
            if (
                rule.get("current_only")
                and rule.get("source", {}).get("recording_id") != source.recording_id
            ):
                continue
            matches = []
            for unit in units:
                if not _applies(rule, unit, context):
                    continue
                for found in re.finditer(re.escape(rule["before"]), unit["text"]):
                    matches.append(
                        {
                            "source_id": unit["id"],
                            "start": unit["start"] + found.start(),
                            "end": unit["start"] + found.end(),
                            "before": rule["before"],
                            "after": rule["after"],
                            "rule_id": rule["id"],
                        }
                    )
            if matches:
                result.append(
                    {
                        **rule,
                        "matches": matches,
                        "origin_source": rule.get("source"),
                        "source": dataclasses.asdict(source),
                        "scope": self.store.scope,
                        "units": [
                            {"id": u["id"], "text": u["text"]}
                            for u in units
                            if any(m["source_id"] == u["id"] for m in matches)
                        ],
                    }
                )
        # The user's known spelling is not a universal homophone rule. Require an exact, confirmed referent.
        owners = {
            p["id"]: p
            for p in self.store.people()
            if p.get("is_owner") and p["name"] == "緒方"
        }
        owner_matches = []
        for ref in context.get("references", []):
            unit = next((u for u in units if u["id"] == ref.get("source_id")), None)
            if (
                not unit
                or not ref.get("confirmed")
                or ref.get("person_id") not in owners
            ):
                continue
            a, b = ref.get("start"), ref.get("end")
            if (
                not isinstance(a, int)
                or not isinstance(b, int)
                or not unit["start"] <= a < b <= unit["end"]
            ):
                continue
            if unit["text"][a - unit["start"] : b - unit["start"]] != "尾形":
                continue
            owner_matches.append(
                {
                    "source_id": unit["id"],
                    "start": a,
                    "end": b,
                    "before": "尾形",
                    "after": "緒方",
                    "rule_id": "known-owner:" + ref["person_id"],
                }
            )
        if owner_matches:
            result.append(
                {
                    "id": "known-owner",
                    "deterministic": True,
                    "matches": owner_matches,
                    "source": dataclasses.asdict(source),
                    "scope": self.store.scope,
                }
            )
        return result

    def remember(self, source, corrections):
        self.store._source(source)
        with self.store.transaction():
            for edit in corrections:
                artifact = f"correction:{source.asr_hash}:{edit.source_id}:{edit.start}"
                self.store.db.execute(
                    "INSERT OR REPLACE INTO memory_dependencies VALUES(?,?,?,?,0,1)",
                    (
                        self.store.scope,
                        "rule:" + edit.rule_id,
                        source.recording_id,
                        artifact,
                    ),
                )

    def confirmed_edits(self, source):
        if not self.store.recording(source.recording_id):
            return ()
        rules = {r["id"] for r in self.store.rules()}
        return tuple(
            TextCorrection(**{k: data[k] for k in TextCorrection.__dataclass_fields__})
            for row in self.store.db.execute(
                "SELECT data FROM memory_edits WHERE scope=? AND recording_id=? "
                "AND asr_hash=? AND active=1 ORDER BY id",
                (self.store.scope, source.recording_id, source.asr_hash),
            )
            if (data := json.loads(row[0]))["rule_id"] in rules
        )

    def invalidate(self, rule_id):
        with self.store.transaction():
            affected = self.store.invalidate("rule:" + rule_id)
            for row in self.store.db.execute(
                "SELECT * FROM memory_edits WHERE scope=? AND active=1",
                (self.store.scope,),
            ).fetchall():
                if json.loads(row["data"])["rule_id"] == rule_id:
                    self.store.db.execute(
                        "UPDATE memory_edits SET active=0 WHERE scope=? AND recording_id=? AND asr_hash=? AND id=?",
                        (
                            self.store.scope,
                            row["recording_id"],
                            row["asr_hash"],
                            row["id"],
                        ),
                    )
        return affected

    def discover(self, source, units, context, generate):
        if self.store.scope == "local":
            return []
        self.store._source(source)
        questions = []
        known = self.candidates(source, "".join(u["text"] for u in units), context)
        choices = _choices(known)
        known_spans = {
            key
            for key, values in choices.items()
            if len({m["after"] for m in values}) == 1
        }
        for (sid, a, b), values in choices.items():
            if len({m["after"] for m in values}) < 2:
                continue
            unit = next(u for u in units if u["id"] == sid)
            conditions = {"contains": unit["text"].strip()}
            questions.append(
                {
                    "key": "word:"
                    + fingerprint([source.recording_id, sid, a, b, conditions])[:32],
                    "kind": "word",
                    "source": {
                        "recording_id": source.recording_id,
                        "asr_hash": source.asr_hash,
                        "source_ids": [sid],
                    },
                    "rule": {"before": values[0]["before"], "conditions": conditions},
                    "conditions": conditions,
                    "edits": [
                        {
                            "source_id": sid,
                            "start": a,
                            "end": b,
                            "before": values[0]["before"],
                        }
                    ],
                    "representatives": [
                        {"source_id": sid, "text": unit["text"].strip()}
                    ],
                    "candidates": list(dict.fromkeys(m["after"] for m in values)),
                    "reason": "同じ範囲に複数の確認済み表記があり、この文脈での意味を確認したいです。",
                }
            )
        offset = 0
        while offset < len(units):
            chunk = []
            size = 0
            while offset < len(units) and (
                not chunk or size + len(units[offset]["text"]) <= 10000
            ):
                chunk.append(units[offset])
                size += len(units[offset]["text"])
                offset += 1
            response = generate(
                {"mode": "discover", "units": chunk, "rules": []},
                prompt=WORD_CORRECTIONS_PROMPT,
                schema=WORD_SCHEMA,
            )
            for suggestion in response.get("questions", []):
                if isinstance(suggestion.get("conditions"), dict):
                    for key in ("contains", "company_id", "person_id", "meaning"):
                        suggestion["conditions"].setdefault(key, None)
            schema_validator(WORD_SCHEMA).validate(response)
            by_id = {u["id"]: u for u in chunk}
            for suggestion in response["questions"]:
                suggestion["conditions"] = {
                    k: v for k, v in suggestion["conditions"].items() if v is not None
                }
                unit = by_id.get(suggestion["source_id"])
                a, b = suggestion["start"], suggestion["end"]
                if (
                    not unit
                    or not unit["start"] <= a < b <= unit["end"]
                    or unit["text"][a - unit["start"] : b - unit["start"]]
                    != suggestion["before"]
                    or PROTECTED.search(suggestion["before"])
                    or (unit["id"], a, b) in known_spans
                ):
                    continue
                # Freeze conditions and the exact excerpt; guesses are not confirmed dictionary entries.
                questions.append(
                    {
                        "key": "word:"
                        + fingerprint(
                            [
                                source.recording_id,
                                unit["id"],
                                a,
                                b,
                                suggestion["conditions"],
                            ]
                        )[:32],
                        "kind": "word",
                        "source": {
                            "recording_id": source.recording_id,
                            "asr_hash": source.asr_hash,
                            "source_ids": [unit["id"]],
                        },
                        "rule": {
                            "before": suggestion["before"],
                            "conditions": suggestion["conditions"],
                        },
                        "conditions": suggestion["conditions"],
                        "edits": [
                            {
                                "source_id": unit["id"],
                                "start": a,
                                "end": b,
                                "before": suggestion["before"],
                            }
                        ],
                        "representatives": [
                            {"source_id": unit["id"], "text": unit["text"].strip()}
                        ],
                        "candidates": suggestion["candidates"],
                        "reason": suggestion["reason"],
                    }
                )
        for question in questions:
            self.freeze_past_targets(question)
        return questions

    def freeze_past_targets(self, question):
        matches = [
            u
            for u in self.store.search_sources(question["rule"]["before"])
            if u["recording_id"] != question["source"]["recording_id"]
            and _applies(question["rule"], u, {})
        ]
        question["matching_past"] = sorted({u["recording_id"] for u in matches})
        question["matching_past_evidence"] = [
            {k: u[k] for k in ("recording_id", "asr_hash", "id", "text")}
            for u in matches
        ]


def propose(
    source: SourceRef, rules: list[dict], generate
) -> tuple[TextCorrection, ...]:
    packages = [r for r in rules if r.get("source") == dataclasses.asdict(source)]
    choices = _choices(packages)
    deterministic = []
    for rule in packages:
        for match in rule["matches"]:
            if rule.get("deterministic"):
                deterministic.append(match)
    # Multiple meanings at the same raw range remain unresolved, even if an AI picks one.
    valid = {
        encoded(m): m
        for values in choices.values()
        for m in values
        if len({v["after"] for v in values}) == 1
    }
    valid = {
        key: m
        for key, m in valid.items()
        if not any(
            m["source_id"] == other["source_id"]
            and m["start"] < other["end"]
            and other["start"] < m["end"]
            and (m["start"], m["end"]) != (other["start"], other["end"])
            for other in valid.values()
        )
    }
    requested = list(deterministic)
    remote = [
        {
            k: v
            for k, v in r.items()
            if k
            in (
                "id",
                "before",
                "after",
                "conditions",
                "matches",
                "units",
                "source",
                "origin_source",
            )
        }
        for r in packages
        if not r.get("deterministic") and r.get("scope") != "local"
    ]
    if remote:
        response = generate(
            {"mode": "apply", "rules": remote, "units": []},
            prompt=WORD_CORRECTIONS_PROMPT,
            schema=WORD_SCHEMA,
        )
        schema_validator(WORD_SCHEMA).validate(response)
        requested += response["edits"]
    result = []
    seen = set()
    for edit in requested:
        if encoded(edit) not in valid or not _safe(edit["before"], edit["after"]):
            continue
        key = (edit["source_id"], edit["start"], edit["end"])
        if key in seen:
            continue
        if any(
            edit["start"] < other.end and other.start < edit["end"] for other in result
        ):
            continue
        seen.add(key)
        result.append(TextCorrection(**edit))
    return tuple(sorted(result, key=lambda e: e.start))


def apply_to_units(units: list[dict], corrections: tuple[TextCorrection, ...]):
    known = {u["id"]: u for u in units}
    by_source = {}
    for edit in corrections:
        unit = known.get(edit.source_id)
        raw = unit.get("raw_text", unit["text"]) if unit else ""
        if (
            not unit
            or not unit["start"] <= edit.start < edit.end <= unit["end"]
            or raw[edit.start - unit["start"] : edit.end - unit["start"]] != edit.before
            or not _safe(edit.before, edit.after)
        ):
            raise ValueError("invalid_raw_correction_range")
        by_source.setdefault(edit.source_id, []).append(edit)
    result = []
    for unit in units:
        raw = unit.get("raw_text", unit["text"])
        text = raw
        edits = sorted(by_source.get(unit["id"], []), key=lambda e: e.start)
        if any(a.end > b.start for a, b in zip(edits, edits[1:])):
            raise ValueError("overlapping_corrections")
        for edit in reversed(edits):
            a, b = edit.start - unit["start"], edit.end - unit["start"]
            text = text[:a] + edit.after + text[b:]
        result.append(
            {**unit, "text": text, "raw_text": raw}
            if edits or "raw_text" in unit
            else {**unit}
        )
    return result
