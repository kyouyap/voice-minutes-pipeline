"""Private, recording-disjoint evaluation. Never invent labels or activate a policy."""

import dataclasses
import json
import math
from pathlib import Path
import resource
import sys
import time

from .memory_store import fingerprint
from .memory_types import AnalysisRef, VoicePolicy
from .speakers import align_units, _coverage


def _metrics(rows, threshold, margin):
    wrong = correct = asked = known = unknown = 0
    for row in rows:
        expected = row["expected"]
        known += expected is not None
        unknown += expected is None
        accepted = (
            row.get("winner") is not None
            and row.get("score", -2) >= threshold
            and row.get("margin", -2) >= margin
        )
        if accepted:
            correct += expected is not None and row["winner"] == expected
            wrong += row["winner"] != expected
        else:
            asked += 1
    n = len(rows)
    z = 1.96
    p = wrong / n if n else 0
    upper = (
        (p + z * z / (2 * n) + z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)))
        / (1 + z * z / n)
        if n
        else None
    )
    return {
        "utterances": n,
        "known": known,
        "unknown": unknown,
        "wrong_names": wrong,
        "correct_names": correct,
        "questions": asked,
        "recognition_rate": correct / known if known else None,
        "wrong_name_rate": wrong / n if n else None,
        "wrong_name_rate_upper_95": upper,
    }


def score_report(rows, *, model_id, enrollment_recordings):
    parts = {
        p: [r for r in rows if r["partition"] == p] for p in ("tuning", "evaluation")
    }
    sets = {
        "enrollment": set(enrollment_recordings),
        **{p: {r["recording_id"] for r in values} for p, values in parts.items()},
    }
    problems = []
    groups = list(sets.values())
    if any(a & b for i, a in enumerate(groups) for b in groups[i + 1 :]):
        problems.append("recording_partition_overlap")
    if not sets["enrollment"]:
        problems.append("no_confirmed_enrollment_recordings")
    for p, values in parts.items():
        if (
            len(sets[p]) < 2
            or sum(r["expected"] is not None for r in values) < 5
            or sum(r["expected"] is None for r in values) < 5
        ):
            problems.append(
                p + "_needs_two_recordings_and_five_known_five_unknown_utterances"
            )
    if any(
        not isinstance(r.get(k, 0), (float, int)) or not math.isfinite(r.get(k, 0))
        for r in rows
        for k in ("score", "margin")
    ):
        problems.append("invalid_match_score")
    report = {
        "status": "insufficient_data",
        "model_id": model_id,
        "limitations": problems,
        "partition_recordings": {k: sorted(v) for k, v in sets.items()},
        "word_accuracy": None,
        "word_accuracy_note": "Requires separate human-verified before/after word labels.",
    }
    if problems:
        return report
    thresholds = sorted(
        {
            0.6,
            0.7,
            0.75,
            0.8,
            0.85,
            0.9,
            0.95,
            0.99,
            *[
                min(1.0, r.get("score", 0) + 0.000001)
                for r in parts["tuning"]
                if r.get("score", 0) >= 0.6
            ],
        }
    )
    margins = (0.03, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3)
    choices = [
        (t, m, _metrics(parts["tuning"], t, m)) for t in thresholds for m in margins
    ]
    valid = [
        v for v in choices if v[2]["wrong_names"] == 0 and v[2]["correct_names"] > 0
    ]
    if not valid:
        report.update(
            status="failed_tuning", limitations=["no_usable_zero_error_tuning_policy"]
        )
        return report
    threshold, margin, tuning = min(
        valid, key=lambda v: (-v[2]["correct_names"], -v[0], -v[1])
    )
    evaluation = _metrics(parts["evaluation"], threshold, margin)
    report.update(
        threshold=threshold,
        min_margin=margin,
        tuning=tuning,
        evaluation=evaluation,
        status="calibrated"
        if evaluation["wrong_names"] == 0 and evaluation["correct_names"] > 0
        else "failed_evaluation",
    )
    report["version"] = "measured-" + fingerprint(report)[:24]
    report["limitations"] = [
        "Small local evaluation; rates are observations, not an accuracy guarantee."
    ]
    return report


def evaluate(cfg, store, bridge, fixture_path):
    started = time.monotonic()
    fixture = json.loads(Path(fixture_path).read_text())
    if fixture.get("labels") and fixture.get("human_verified") is not True:
        raise ValueError("evaluation_requires_human_verified_labels")
    enrollment = []
    for row in store.db.execute(
        "SELECT DISTINCT o.payload FROM memory_voice_links v JOIN memory_outbox o ON v.scope=o.scope AND v.feedback_id=o.id WHERE v.scope=? AND v.active=1",
        (store.scope,),
    ):
        rid = json.loads(row[0])["question"]["source"]["recording_id"]
        if store.allowed(rid):
            enrollment.append(rid)
    analysis_cache = {}
    rows = []
    models = set()
    for label in fixture.get("labels", []):
        if "person_id" not in label or label.get("label_status") == "unlabelled":
            raise ValueError("evaluation_label_unconfirmed")
        rid = label["recording_id"]
        partition = label["partition"]
        if partition not in ("tuning", "evaluation") or not store.allowed(rid):
            raise ValueError("invalid_evaluation_scope")
        if rid not in analysis_cache:
            recording = store.recording(rid)
            if not recording:
                raise ValueError("evaluation_recording_missing")
            ref = AnalysisRef(**recording["analysis_ref"])
            models.add(ref.model_id)
            transcript = json.loads(
                (cfg.data / "transcripts" / (rid + ".json")).read_text()
            )
            aligned = align_units(
                transcript,
                {
                    **bridge.load_analysis(ref, scope=store.scope),
                    "ref": dataclasses.asdict(ref),
                },
            )
            matches = bridge.matches(
                ref, policy=VoicePolicy(0.0, 0.0, "evaluation-only"), scope=store.scope
            )
            analysis_cache[rid] = (ref, aligned, matches)
        ref, aligned, matches = analysis_cache[rid]
        evidence = aligned.get(label["source_id"])
        row = {
            "recording_id": rid,
            "source_id": label["source_id"],
            "partition": partition,
            "expected": label.get("person_id"),
            "winner": None,
            "score": -2.0,
            "margin": -2.0,
        }
        if evidence:
            selected = [
                m
                for m in matches
                if m.get("track_id") == evidence.track_id
                and m.get("model_id") == ref.model_id
                and m.get("analysis_hash") == ref.analysis_hash
                and m.get("sample_ids")
                and any(m["start"] < b and a < m["end"] for a, b in evidence.spans)
            ]
            if (
                selected
                and len({m.get("winner_slug") for m in selected}) == 1
                and all(
                    _coverage(
                        a,
                        b,
                        [
                            (max(a, m["start"]), min(b, m["end"]))
                            for m in selected
                            if m["start"] < b and a < m["end"]
                        ],
                    )
                    for a, b in evidence.spans
                )
            ):
                row.update(
                    winner=selected[0].get("winner_slug"),
                    score=min(m["similarity"] for m in selected),
                    margin=min(
                        m["similarity"] - m["runner_up_similarity"]
                        if m.get("runner_up_similarity") is not None
                        else 2.0
                        for m in selected
                    ),
                )
        rows.append(row)
    if len({(r["recording_id"], r["source_id"]) for r in rows}) != len(rows):
        raise ValueError("duplicate_evaluation_label")
    if len(models) > 1:
        raise ValueError("evaluation_model_mismatch")
    model = next(iter(models), fixture.get("model_id", "unmeasured"))
    report = score_report(rows, model_id=model, enrollment_recordings=enrollment)
    report["label_fingerprint"] = fingerprint(fixture)
    report["labels"] = len(rows)
    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    report["resources"] = {
        "wall_seconds": round(time.monotonic() - started, 3),
        "child_maxrss_bytes": rss if sys.platform == "darwin" else rss * 1024,
        "memory_pressure": None,
        "swap_delta_bytes": None,
        "note": "Peak is cumulative for this evaluator process; pressure/swap require the external measurement receipt.",
    }
    return report
