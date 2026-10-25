"""Conservative audio/text alignment and grounded, explicitly tentative profiles."""

import dataclasses
import hashlib
import math
from pathlib import Path

from .memory_types import (
    AnalysisRef,
    AudioEvidence,
    SourceRef,
    SpeakerDecision,
    VoicePolicy,
)
from .records import schema_validator, source_units
from .prompts import PERSON_MEMORY_PROMPT

PERSON_SCHEMA = Path(__file__).with_name("person-memory.schema.json")


def _number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _coverage(start, end, spans):
    cursor = start
    for a, b in sorted(spans):
        if a > cursor + 0.02:
            return False
        cursor = max(cursor, b)
    return cursor >= end - 0.02


def align_units(transcript: dict, analysis: dict) -> dict[str, AudioEvidence | None]:
    ref = AnalysisRef(**analysis["ref"])
    segments = []
    for raw in analysis["segments"]:
        offset = raw.get("global_offset", 0.0)
        if not all(_number(v) for v in (raw.get("start"), raw.get("end"), offset)):
            continue
        track = raw.get("track_id", raw.get("speaker"))
        if not isinstance(track, str) or not track:
            continue
        if "chunk_id" in raw:
            track = str(raw["chunk_id"]) + ":" + track
        segments.append(
            {
                **raw,
                "track_id": track,
                "start": raw["start"] + offset,
                "end": raw["end"] + offset,
            }
        )
    result = {}
    for unit in source_units(transcript):
        start, end = unit["time_start"], unit["time_end"]
        result[unit["id"]] = None
        if not all(_number(v) for v in (start, end)) or end <= start:
            continue
        intersect = [s for s in segments if s["start"] < end and start < s["end"]]
        tracks = {s["track_id"] for s in intersect}
        if len(tracks) != 1 or any(s.get("overlap") for s in intersect):
            continue
        spans = tuple((max(start, s["start"]), min(end, s["end"])) for s in intersect)
        # Allow tiny diarizer/ASR edge differences, never a second speaker or a substantial gap.
        first = min(a for a, b in spans)
        last = max(b for a, b in spans)
        covered = sum(b - a for a, b in spans)
        if (
            first - start > 0.15
            or end - last > 0.15
            or covered / (end - start) < 0.90
            or not _coverage(first, last, spans)
        ):
            continue
        result[unit["id"]] = AudioEvidence(ref, next(iter(tracks)), spans)
    return result


def resolve_speakers(
    units: list[dict], matches: list[dict], people: list[dict], *, policy: VoicePolicy
):
    known = {p["id"]: p for p in people if p.get("identity_state") == "confirmed"}
    labels = {}
    result = []
    display = ("会話の相手", "別の話し手", "もう一人の話し手", "さらに別の話し手")
    for unit in units:
        evidence = unit.get("audio_evidence")
        if not evidence:
            result.append(
                SpeakerDecision(unit["id"], None, "この発言の話し手", "unresolved")
            )
            continue
        key = (
            evidence.analysis.recording_id,
            evidence.analysis.analysis_hash,
            evidence.track_id,
        )
        if key not in labels:
            n = len(labels)
            labels[key] = display[n] if n < len(display) else f"話し手（{n + 1}人目）"
        refs = (
            f"analysis:{evidence.analysis.analysis_hash}",
            f"track:{evidence.analysis.recording_id}:{evidence.track_id}",
        )
        candidates = [
            m
            for m in matches
            if m.get("track_id") == evidence.track_id
            and m.get("analysis_hash") == evidence.analysis.analysis_hash
            and m.get("model_id") == evidence.analysis.model_id
            and all(_number(m.get(k)) for k in ("start", "end"))
            and any(m["start"] < b and a < m["end"] for a, b in evidence.spans)
        ]
        accepted = []
        for match in candidates:
            score = match.get("similarity")
            runner = match.get("runner_up_similarity")
            margin = score - runner if _number(score) and _number(runner) else 2.0
            person = match.get("winner_slug")
            if (
                match.get("accepted")
                and match.get("sample_ids")
                and person in known
                and _number(score)
                and score >= policy.threshold
                and margin >= policy.min_margin
                and (runner is None or _number(runner))
                and not match.get("contradiction")
                and person not in unit.get("contradicted_person_ids", [])
            ):
                accepted.append(match)
        identities = {m["winner_slug"] for m in accepted}
        if (
            len(identities) == 1
            and len(accepted) == len(candidates)
            and all(
                _coverage(
                    a,
                    b,
                    [
                        (max(a, m["start"]), min(b, m["end"]))
                        for m in accepted
                        if m["start"] < b and a < m["end"]
                    ],
                )
                for a, b in evidence.spans
            )
        ):
            pid = next(iter(identities))
            sample_refs = tuple(
                sorted(
                    {f"voice:{sample}" for m in accepted for sample in m["sample_ids"]}
                )
            )
            result.append(
                SpeakerDecision(
                    unit["id"],
                    pid,
                    known[pid]["name"],
                    "matched",
                    refs + sample_refs + (f"policy:{policy.version}",),
                )
            )
        else:
            result.append(
                SpeakerDecision(unit["id"], None, labels[key], "candidate", refs)
            )
    return tuple(result)


def person_questions(
    source: SourceRef,
    decisions: tuple[SpeakerDecision, ...],
    units: list[dict],
    context: dict,
):
    if context.get("scope") == "local":
        return []
    by_id = {u["id"]: u for u in units}
    positions = {u["id"]: i for i, u in enumerate(units)}
    groups = {}
    for decision in decisions:
        unit = by_id[decision.source_id]
        evidence = unit.get("audio_evidence")
        if (
            decision.state != "candidate"
            or not evidence
            or not unit["text"].strip()
            or len(unit["text"]) > 240
        ):
            continue
        groups.setdefault(evidence.track_id, []).append((decision, unit, evidence))
    questions = []
    for track, items in groups.items():
        # A few full utterances, separated in the conversation, not a confirmation of the whole cluster.
        unique = []
        seen = set()
        for item in items:
            spans = item[2].spans
            if spans in seen:
                continue
            seen.add(spans)
            unique.append(item)
        ranked = sorted(
            unique,
            key=lambda item: len(item[1]["text"].strip())
            * min(10.0, sum(b - a for a, b in item[2].spans)),
            reverse=True,
        )
        selected = sorted(ranked[:3], key=lambda item: item[1]["start"])
        spans = tuple(sorted({span for _, _, e in selected for span in e.spans}))
        merged = []
        for a, b in spans:
            if merged:
                a = max(a, merged[-1][1])
            if a < b:
                merged.append((a, b))
        ref = selected[0][2].analysis
        question_source = SourceRef(
            source.recording_id, source.asr_hash, tuple(u["id"] for _, u, _ in selected)
        )
        people = context.get("people", [])
        choices = {
            ("本人（" + p["name"] + "）" if p.get("is_owner") else p["name"]): p["id"]
            for p in people
            if p.get("identity_state") == "confirmed"
            and sum(x["name"] == p["name"] for x in people) == 1
        }
        question = {
            "key": f"person:{source.recording_id}:{track}",
            "kind": "person",
            "source": dataclasses.asdict(question_source),
            "analysis_hash": ref.analysis_hash,
            "conditions": {},
            "evidence": dataclasses.asdict(AudioEvidence(ref, track, tuple(merged))),
            "representatives": [
                {
                    "source_id": u["id"],
                    "text": u["text"].strip(),
                    "context_before": units[positions[u["id"]] - 1]["text"][-240:]
                    if positions[u["id"]] > 0
                    else "",
                    "context_after": units[positions[u["id"]] + 1]["text"][:240]
                    if positions[u["id"]] + 1 < len(units)
                    else "",
                    "position": "会話の前半"
                    if u["start"] < sum(len(x["text"]) for x in units) / 2
                    else "会話の後半",
                }
                for _, u, _ in selected
            ],
            "display_name": selected[0][0].display_name,
            "choices": choices,
            "reason": "確認対象の発言をした人の名前や呼び名を回答してください。前後の発言は参考で、同じ話者とは限りません。分からなければ保留にしてください。",
            "person_id": context.get("track_people", {}).get(track),
        }
        suggestion = context.get("suggestions", {}).get(track)
        if suggestion and suggestion.get("source_id") in question_source.source_ids:
            unit = by_id[suggestion["source_id"]]
            if suggestion.get("quote") and suggestion["quote"] in unit["text"]:
                question["suggested_name"] = suggestion["name"]
        questions.append(question)
    return questions


class PersonMemoryExtractor:
    def __init__(self, generate):
        self.generate = generate

    def extract(
        self, transcript: dict, decisions: tuple[SpeakerDecision, ...], context: dict
    ):
        if context.get("scope") == "local":
            return []
        units = source_units(transcript)
        by_id = {u["id"]: u for u in units}
        speakers = {
            d.source_id: d for d in decisions if d.state in ("confirmed", "matched")
        }
        identities = {d.person_id: {d.display_name} for d in speakers.values()}
        for person in context.get("people", []):
            identities.setdefault(person["id"], set()).update(
                [person["name"], *person.get("aliases", [])]
            )
        result = []
        offset = 0
        while offset < len(units):
            chunk = []
            size = 0
            while offset < len(units) and (
                not chunk or size + len(units[offset]["text"]) <= 10000
            ):
                unit = units[offset]
                chunk.append({"id": unit["id"], "text": unit["text"]})
                size += len(unit["text"])
                offset += 1
            payload = {
                "units": chunk,
                "speakers": [
                    dataclasses.asdict(speakers[u["id"]])
                    for u in chunk
                    if u["id"] in speakers
                ],
                "people": [
                    {"id": p["id"], "name": p["name"]}
                    for p in context.get("people", [])[:40]
                ],
            }
            response = self.generate(
                payload, prompt=PERSON_MEMORY_PROMPT, schema=PERSON_SCHEMA
            )
            schema_validator(PERSON_SCHEMA).validate(response)
            allowed = {u["id"] for u in chunk}
            for candidate in response["candidates"]:
                ids = candidate["source_ids"]
                if not ids or not set(ids) <= allowed:
                    continue
                text = "".join(by_id[s]["text"] for s in ids)
                if not candidate["quote"] or candidate["quote"] not in text:
                    continue
                mapped = {speakers[s].person_id for s in ids if s in speakers}
                pid = (
                    candidate["person_id"] if candidate["person_id"] in mapped else None
                )
                if candidate["name"] not in identities.get(pid, set()):
                    pid = None
                kind = (
                    "participant"
                    if pid
                    and all(s in speakers and speakers[s].person_id == pid for s in ids)
                    else "mentioned"
                )
                if candidate["name"] not in text and pid is None:
                    continue
                source = SourceRef(
                    context.get("recording_id", ""),
                    hashlib.sha256(transcript["text"].encode()).hexdigest(),
                    tuple(ids),
                )
                facts = [
                    {**fact, "state": "candidate", "source": dataclasses.asdict(source)}
                    for fact in candidate["facts"]
                    if fact["quote"]
                    and fact["quote"] in text
                    and fact["value"] in fact["quote"]
                ]
                result.append(
                    {
                        **candidate,
                        "kind": kind,
                        "person_id": pid,
                        "facts": facts,
                        "source": dataclasses.asdict(source),
                        "state": "candidate",
                    }
                )
        return result
