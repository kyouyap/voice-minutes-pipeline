"""One heavy job at a time; light feedback receipt uses its own SQLite connection."""

import dataclasses
import hashlib
import json
import logging
from pathlib import Path
import re
import threading
import time

from .memory_store import MemoryStore, encoded, fingerprint
from .memory_types import (
    AnalysisRef,
    AudioEvidence,
    Enrichment,
    RevisionRequest,
    SourceRef,
    SpeakerDecision,
    VoicePolicy,
)
from .notion_memory import NotionMemory
from .pipeline import Retryable, Permanent, State, atomic_json, read_marker
from .records import RecordBuilder, source_units
from .speakers import (
    PersonMemoryExtractor,
    align_units,
    person_questions,
    resolve_speakers,
)
from .vocabulary import Vocabulary, propose


def refresh_private(cfg, state):
    folder = cfg.inbox / "local-only"
    if folder.is_dir() and not folder.is_symlink():
        with state.db:
            for marker in folder.glob("*.ready.json"):
                try:
                    audio = marker.with_name(marker.name.removesuffix(".ready.json"))
                    state.db.execute(
                        "INSERT OR IGNORE INTO private_intents VALUES(?)",
                        (read_marker(audio)[0],),
                    )
                except (ValueError, OSError):
                    pass


def read_policy(cfg):
    if not cfg.memory_voice_policy_path:
        return None
    value = json.loads(Path(cfg.memory_voice_policy_path).expanduser().read_text())
    parts = value.get("partition_recordings", {})
    groups = [set(parts.get(k, [])) for k in ("enrollment", "tuning", "evaluation")]
    if (
        value.get("status") != "calibrated"
        or not all(groups)
        or any(a & b for i, a in enumerate(groups) for b in groups[i + 1 :])
    ):
        raise Permanent("memory_voice_policy_not_calibrated")
    return value


class MemoryWorker:
    def __init__(self, cfg, state, bridge, generator, notion_memory):
        self.cfg, self.state, self.bridge, self.generator = (
            cfg,
            state,
            bridge,
            generator,
        )
        self.notion = notion_memory
        self.store = MemoryStore(state.db, scope="normal")
        self.notion.before_egress = lambda: refresh_private(self.cfg, self.state)
        self._poll_stop = None
        self._poll_thread = None

    def _guard(self, recording_id, data=None):
        refresh_private(self.cfg, self.state)
        refs = {recording_id}

        def collect(value):
            if isinstance(value, dict):
                if isinstance(value.get("recording_id"), str):
                    refs.add(value["recording_id"])
                for item in value.values():
                    collect(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    collect(item)
            elif isinstance(value, str) and value.startswith("source-recording:"):
                refs.add(value.removeprefix("source-recording:"))

        collect(data)
        if not self.cfg.cloud_enabled or any(not self.store.allowed(r) for r in refs):
            raise Retryable("memory_private_egress")

    def _generate(self, recording_id, evidence=None):
        def generate(data, **kwargs):
            self._guard(recording_id, {"request": data, "evidence": evidence})
            function = (
                self.generator.generate
                if hasattr(self.generator, "generate")
                else self.generator
            )
            result = function(data, **kwargs)
            self._guard(recording_id, {"request": data, "evidence": evidence})
            return result

        return generate

    def _policy(self, analysis):
        value = read_policy(self.cfg)
        if value and value["model_id"] != analysis.model_id:
            raise Permanent("memory_policy_model_mismatch")
        return (
            VoicePolicy(value["threshold"], value["min_margin"], value["version"])
            if value
            else VoicePolicy(1.0, 2.0, "unvalidated-candidates-only")
        )

    def _row(self, recording_id):
        row = self.state.db.execute(
            "SELECT * FROM jobs WHERE id=?", (recording_id,)
        ).fetchone()
        if not row:
            raise Permanent("memory_recording_missing")
        return dict(row)

    def after_asr(self, row: dict, transcript: dict) -> Enrichment:
        refresh_private(self.cfg, self.state)
        self.quarantine_private_voices()
        recording = row["id"]
        scope = (
            "local"
            if row["visibility"] == "local" or not self.store.allowed(recording)
            else "normal"
        )
        store = MemoryStore(self.state.db, scope=scope)
        units = source_units(transcript)
        source = SourceRef(
            recording,
            hashlib.sha256(transcript["text"].encode()).hexdigest(),
            tuple(u["id"] for u in units),
        )
        audio = Path(row["audio"])
        if not audio.is_absolute():
            audio = self.cfg.data / "audio" / audio
        cached = store.mapping("analysis", recording)
        if cached and cached["model_set"] == self.cfg.minutes_diarization_model:
            analysis_ref = AnalysisRef(**cached["ref"])
            analysis = self.bridge.load_analysis(analysis_ref, scope=scope)
        else:
            analysis_ref = self.bridge.analyze(
                audio, recording_id=recording, scope=scope
            )
            analysis = self.bridge.load_analysis(analysis_ref, scope=scope)
            store.map(
                "analysis",
                recording,
                {
                    "model_set": self.cfg.minutes_diarization_model,
                    "ref": dataclasses.asdict(analysis_ref),
                },
            )
        profile_ids = set()
        if scope == "normal":
            self._guard(recording)
        store.index_recording(
            recording,
            source.asr_hash,
            units,
            analysis_hash=analysis_ref.analysis_hash,
            analysis_ref=dataclasses.asdict(analysis_ref),
            audio=str(audio),
            recorded_at=row["recorded_at"],
            notion_id=row.get("notion_id"),
            notion_url=row.get("notion_url"),
        )
        store.ensure_owner("緒方")
        aligned = align_units(
            transcript, {**analysis, "ref": dataclasses.asdict(analysis_ref)}
        )
        working = [{**u, "audio_evidence": aligned[u["id"]]} for u in units]
        policy = self._policy(analysis_ref)
        matches = (
            self.bridge.matches(analysis_ref, policy=policy, scope=scope)
            if self.cfg.memory_enabled and read_policy(self.cfg)
            else []
        )
        decisions = resolve_speakers(working, matches, store.people(), policy=policy)
        confirmed = {
            d["source_id"]: d
            for d in store.decisions(recording, source.asr_hash)
            if d["state"] == "confirmed"
        }
        current_people = {p["id"]: p for p in store.people()}
        for d in confirmed.values():
            if d["person_id"] in current_people:
                d["display_name"] = current_people[d["person_id"]]["name"]
        decisions = tuple(
            SpeakerDecision(
                **{
                    k: confirmed[d.source_id][k]
                    for k in SpeakerDecision.__dataclass_fields__
                }
            )
            if d.source_id in confirmed
            else d
            for d in decisions
        )
        for decision in decisions:
            store.save_decision(
                recording,
                source.asr_hash,
                decision.source_id,
                dataclasses.asdict(decision),
                decision.evidence_refs,
            )
        vocabulary = Vocabulary(store)
        context = {"scope": scope, "people": store.people(), "references": []}
        owners = {p["id"] for p in store.people() if p.get("is_owner")}
        for unit, decision in zip(units, decisions):
            if (
                decision.state not in ("confirmed", "matched")
                or decision.person_id not in owners
            ):
                continue
            for match in re.finditer(
                r"(?:私は|私の名前は|僕は|自分は)\s*(尾形)", unit["text"]
            ):
                a, b = match.span(1)
                context["references"].append(
                    {
                        "source_id": unit["id"],
                        "start": unit["start"] + a,
                        "end": unit["start"] + b,
                        "person_id": decision.person_id,
                        "confirmed": True,
                    }
                )
        if scope == "normal":
            self._guard(recording)
            tracks = {e.track_id for e in aligned.values() if e}
            track_people = {}
            for track in tracks:
                ids = tuple(
                    u["id"]
                    for u in working
                    if u["audio_evidence"] and u["audio_evidence"].track_id == track
                )
                track_people[track] = store.put_person_candidate(
                    SourceRef(recording, source.asr_hash, ids),
                    {
                        "track_id": track,
                        "display_name": next(
                            d.display_name for d in decisions if d.source_id in ids
                        ),
                    },
                )
                profile_ids.add(track_people[track])
            for question in person_questions(
                source, decisions, working, {**context, "track_people": track_people}
            ):
                previous = store.mapping("track_question", question["key"])
                old = store.get_question(previous["id"]) if previous else None
                # Do not keep asking for more samples of an already answered cluster.
                if (
                    old
                    and old.get("analysis_hash") == analysis_ref.analysis_hash
                    and (old["state"] in ("accepted", "held") or old.get("rebind_name"))
                ):
                    continue
                qid = store.freeze_question(question)
                store.map("track_question", question["key"], {"id": qid})
            extraction_key = fingerprint(
                {
                    "source": dataclasses.asdict(source),
                    "decisions": [dataclasses.asdict(d) for d in decisions],
                    "known_people": [
                        {k: p[k] for k in ("id", "name", "aliases")}
                        for p in store.people()
                        if p["identity_state"] == "confirmed"
                    ],
                }
            )
            cache = (
                self.cfg.data
                / "memory/normal/extractions"
                / recording
                / (extraction_key + ".json")
            )
            extracted = json.loads(cache.read_text()) if cache.is_file() else {}
            generate = self._generate(recording, context)
            if "people" not in extracted:
                extracted["people"] = PersonMemoryExtractor(generate).extract(
                    transcript, decisions, {**context, "recording_id": recording}
                )
                self._guard(recording)
                atomic_json(cache, extracted)
            if "words" not in extracted:
                extracted["words"] = vocabulary.discover(
                    source, units, context, generate
                )
                self._guard(recording)
                atomic_json(cache, extracted)
            for candidate in extracted["people"]:
                candidate_source = SourceRef(
                    **{
                        **candidate["source"],
                        "source_ids": tuple(candidate["source"]["source_ids"]),
                    }
                )
                pid = candidate.get("person_id") or store.put_person_candidate(
                    candidate_source,
                    {
                        "track_id": "mentioned:" + candidate["name"],
                        "display_name": candidate["name"],
                        "reason": "会話で言及された人物",
                    },
                )
                profile_ids.add(pid)
                facts = []
                fact_ids = []
                for fact in candidate["facts"]:
                    fact_id = store.add_fact(pid, fact)
                    saved = self.state.db.execute(
                        "SELECT data FROM memory_facts WHERE scope=? AND id=?",
                        (scope, fact_id),
                    ).fetchone()
                    if json.loads(saved[0])["state"] == "candidate":
                        facts.append(fact)
                        fact_ids.append(fact_id)
                if fact_ids:
                    store.freeze_question(
                        {
                            "key": "facts:" + pid + ":" + fingerprint(fact_ids),
                            "kind": "fact",
                            "source": dataclasses.asdict(candidate_source),
                            "person_id": pid,
                            "fact_ids": fact_ids,
                            "facts": facts,
                            "representatives": [
                                {
                                    "source_id": candidate_source.source_ids[0],
                                    "text": f["quote"],
                                }
                                for f in facts
                            ],
                            "reason": "人物の情報として記録してよいか、表示した内容を確認して「はい」か「いいえ」で回答してください。",
                        }
                    )
            for question in extracted["words"]:
                # Confirmed spelling has its own current/future rule; don't reopen the old question.
                existing = next(
                    (q for q in store.questions() if q["key"] == question["key"]), None
                )
                if existing and existing["state"] in ("accepted", "held"):
                    continue
                store.freeze_question(question)
            self._guard(recording)
        automatic = propose(
            source,
            vocabulary.candidates(source, transcript["text"], context),
            self._generate(recording),
        )
        manual = vocabulary.confirmed_edits(source)
        corrections = (
            tuple(
                c
                for c in automatic
                if not any(c.start < m.end and m.start < c.end for m in manual)
            )
            + manual
        )
        vocabulary.remember(source, corrections)
        refs = {ref for d in decisions for ref in d.evidence_refs} | {
            "rule:" + c.rule_id for c in corrections
        }
        used_rules = {c.rule_id for c in corrections}
        for rule in store.rules():
            if rule["id"] in used_rules and rule.get("source"):
                refs.add("source-recording:" + rule["source"]["recording_id"])
        people_ids = {d.person_id for d in decisions if d.person_id}
        for profile in store.person_context(people_ids):
            for fact in profile["facts"]:
                refs.add("source-recording:" + fact["source"]["recording_id"])
            for quote in profile["past_utterances"]:
                refs.add("source-recording:" + quote["recording_id"])
        for person in store.people():
            if any(d.person_id == person["id"] for d in decisions):
                refs.add("person:" + person["id"] + ":" + fingerprint(person))
                if person.get("identity_source"):
                    refs.add("source-recording:" + person["identity_source"])
        if scope == "normal" and store.mapping("bootstrap", "pending"):
            if profile_ids:
                self.notion.project_people_and_terms(tuple(profile_ids))
            self.notion.project_pending()
        return Enrichment(
            source.asr_hash,
            decisions,
            tuple(sorted(corrections, key=lambda c: c.start)),
            tuple(sorted(refs)),
        )

    def build_record(self, row, transcript, enrichment):
        evidence = dataclasses.asdict(enrichment)
        self._guard(row["id"], evidence)
        result = RecordBuilder(self.cfg, self._generate(row["id"], evidence))(
            transcript, enrichment=enrichment
        )
        self._guard(row["id"], result)
        return result

    def after_publication(self, row):
        recording = self.store.recording(row["id"])
        if not recording:
            return
        data = json.loads(recording["data"])
        data.update(notion_id=row["notion_id"], notion_url=row["notion_url"])
        self.store.index_recording(
            row["id"],
            recording["asr_hash"],
            self.store.units(row["id"], recording["asr_hash"]),
            analysis_hash=recording["analysis_hash"],
            **data,
        )
        profiles = [
            p["id"]
            for p in self.store.people()
            if (p.get("origin_source") or {}).get("recording_id") == row["id"]
            or any(f["source"]["recording_id"] == row["id"] for f in p["facts"])
        ]
        if profiles:
            self.notion.project_people_and_terms(tuple(profiles))
        self.notion.project_pending()

    def poll_feedback(self, now):
        refresh_private(self.cfg, self.state)
        if not self.cfg.cloud_enabled or not self.store.mapping("bootstrap", "pending"):
            return
        for snapshot in self.notion.poll_answers(now):
            question = self.store.get_question(
                snapshot.question_id, version=snapshot.question_version
            )
            if not question:
                continue
            try:
                result = self.store.accept_feedback(snapshot)
            except ValueError as error:
                result = {
                    "state": "reconfirm",
                    "message": "候補の表記、または人物の短い名前・呼び名で回答してください。",
                }
                if str(error) == "person_choice_refresh_required":
                    self._refresh_person_choice(question, snapshot.answer.strip())
                    result["message"] = (
                        "同じ呼び名の登録があるため、新しい確認行で既存の人物か別の人かを選んでください。"
                    )
            self.notion.set_result(
                snapshot.question_id,
                {
                    **result,
                    "question_version": snapshot.question_version,
                    "answer": snapshot.answer,
                    "target": snapshot.target,
                },
            )
        for row in getattr(self.notion, "requests", []):
            self._receive_request(row)
        if refresh := getattr(self.notion, "refresh_ui", None):
            refresh()

    def _refresh_person_choice(self, question, name):
        value = {
            k: v for k, v in question.items() if k not in ("id", "version", "state")
        }
        people = [
            p
            for p in self.store.people()
            if p["identity_state"] == "confirmed" and p["name"] == name
        ]
        choices = dict(question.get("choices", {}))
        for index, person in enumerate(people):
            label = (
                "登録済みの" + name + (f"（{index + 1}）" if len(people) > 1 else "")
            )
            choices[label] = person["id"]
        alternative = "別の人として「" + name + "」を登録"
        value.update(
            choices=choices,
            new_person_answers={alternative: name},
            rebind_name=name,
            reason="同じ呼び名の人物がすでに登録されています。候補に表示した登録済みの人物か、別の人として登録するかを回答してください。",
            candidates=[*choices, alternative],
        )
        with self.store.transaction():
            current = self.store.get_question(question["id"])
            if not current or current["version"] != question["version"]:
                return
            self.store.freeze_question(value)
        self.notion.project_pending()

    def _receive_request(self, row):
        from .notion_memory import text

        props = row["properties"]
        answer = text(props.get("回答", {})).strip()
        quote = text(props.get("抜粋", {})).strip()
        ids = [
            r["id"].replace("-", "")
            for r in props.get("対象の会話", {}).get("relation", [])
        ]
        recordings = [
            r["id"]
            for r in self.state.db.execute(
                "SELECT id,data FROM memory_recordings WHERE scope='normal'"
            )
            if (json.loads(r["data"]).get("notion_id") or "").replace("-", "") in ids
            and self.store.allowed(r["id"])
        ]
        key = fingerprint(
            {
                "answer": answer,
                "quote": quote,
                "recordings": recordings,
                "people": props.get("人物"),
                "terms": props.get("用語"),
            }
        )
        if self.store.mapping("request", row["id"]) == {"input": key}:
            return
        if len(recordings) != 1:
            self.notion.request_result(
                row,
                "対象の会話を一つ選んでください。内容を根拠のある確認行へ整理します。",
            )
            return
        recording = self.store.recording(recordings[0])
        units = self.store.units(recording["id"], recording["asr_hash"])
        selected_people = {
            p["id"].replace("-", "") for p in props.get("人物", {}).get("relation", [])
        }
        people = [
            p
            for p in self.store.people()
            if (
                (self.store.mapping("person", p["id"]) or {})
                .get("id", "")
                .replace("-", "")
                in selected_people
            )
        ]
        selected_terms = {
            p["id"].replace("-", "") for p in props.get("用語", {}).get("relation", [])
        }
        rules = [
            r
            for r in self.store.rules()
            if (
                (self.store.mapping("rule", r["id"]) or {})
                .get("id", "")
                .replace("-", "")
                in selected_terms
            )
        ]
        source = SourceRef(
            recording["id"],
            recording["asr_hash"],
            tuple(u["id"] for u in units if not quote or quote in u["text"]),
        )
        base = {
            "key": "request:" + row["id"] + ":" + key,
            "source": dataclasses.asdict(source),
            "representatives": [
                {"source_id": u["id"], "text": u["text"]}
                for u in units
                if u["id"] in source.source_ids
            ][:3],
        }
        proposal = None
        if answer in ("声を取り消す", "声の登録を取り消す") and len(people) == 1:
            pid = people[0]["id"]
            samples = [
                r[0]
                for r in self.state.db.execute(
                    "SELECT sample_id FROM memory_voice_links WHERE scope='normal' AND person_id=? AND active=1",
                    (pid,),
                )
            ]
            proposal = {
                **base,
                "kind": "revoke",
                "person_id": pid,
                "revoke_samples": samples,
                "revoke_rules": [],
                "reason": people[0]["name"]
                + "の声の見本を取り消します。人物の情報は残ります。「取り消す」と回答してください。",
            }
        elif answer in ("用語を取り消す", "補正を取り消す") and len(rules) == 1:
            proposal = {
                **base,
                "kind": "revoke",
                "revoke_samples": [],
                "revoke_rules": [rules[0]["id"]],
                "reason": "「"
                + rules[0]["before"]
                + " → "
                + rules[0]["after"]
                + "」の補正を取り消します。「取り消す」と回答してください。",
            }
        elif len(people) == 1 and (
            name := re.fullmatch(r"(?:名前|表記)[:：]\s*(.{1,80})", answer)
        ):
            proposal = {
                **base,
                "kind": "profile_name",
                "person_id": people[0]["id"],
                "new_name": name[1],
                "reason": people[0]["name"]
                + "の名前の表記を「"
                + name[1]
                + "」へ変更します。同じ人物の表記変更なら「変更する」と回答してください。",
            }
        if proposal:
            if not source.source_ids:
                self.notion.request_result(
                    row, "対象の抜粋が見つかりません。原文の発言を指定してください。"
                )
                return
            self.store.freeze_question(proposal)
            self.notion.project_pending()
            self.notion.request_result(
                row,
                "対象を確認できました。新しい確認行で、変更内容を確認して回答してください。",
            )
            self.store.map("request", row["id"], {"input": key})
            return
        match = re.fullmatch(r"\s*(.+?)\s*(?:→|->|=>)\s*(.+?)\s*", answer)
        if not match:
            self.notion.request_result(
                row,
                "単語は「誤表記 → 正式表記」、人物の表記は「名前：正しい名前」、取消は「声を取り消す」「用語を取り消す」と回答してください。人物・用語の変更は該当項目も選択してください。",
            )
            return
        before, after = match.groups()
        found = []
        for unit in units:
            if quote and quote not in unit["text"]:
                continue
            for m in re.finditer(re.escape(before), unit["text"]):
                found.append((unit, m.start(), m.end()))
        if len(found) != 1:
            self.notion.request_result(
                row,
                "訂正する箇所を一つに絞れませんでした。抜粋に、対象の発言を原文のまま入れてください。",
            )
            return
        unit, a, b = found[0]
        source = SourceRef(recording["id"], recording["asr_hash"], (unit["id"],))
        question = {
            "key": "request:" + row["id"] + ":" + key,
            "kind": "word",
            "source": dataclasses.asdict(source),
            "representatives": [{"source_id": unit["id"], "text": unit["text"]}],
            "candidates": [after],
            "reason": "訂正依頼から抽出しました。表示した発言と適用条件を確認し、正式表記で回答してください。",
            "conditions": {"contains": quote or unit["text"]},
            "rule": {
                "before": before,
                "after": after,
                "conditions": {"contains": quote or unit["text"]},
            },
            "edits": [
                {
                    "source_id": unit["id"],
                    "start": unit["start"] + a,
                    "end": unit["start"] + b,
                    "before": before,
                }
            ],
        }
        Vocabulary(self.store).freeze_past_targets(question)
        self.store.freeze_question(question)
        self.notion.project_pending()
        self.notion.request_result(
            row,
            "抜粋を確認できました。新しく作成した確認行で正式表記を回答してください。",
        )
        self.store.map("request", row["id"], {"input": key})

    def _person_voice_state(self, pid, state):
        row = self.state.db.execute(
            "SELECT data FROM memory_people WHERE scope=? AND id=?", ("normal", pid)
        ).fetchone()
        if row:
            value = json.loads(row[0])
            value["voice_state"] = state
            with self.store.transaction():
                self.state.db.execute(
                    "UPDATE memory_people SET data=? WHERE scope=? AND id=?",
                    (encoded(value), "normal", pid),
                )

    def run_one_outbox(self, now):
        refresh_private(self.cfg, self.state)
        self.quarantine_private_voices()
        rows = self.store.pending_outbox(now)
        if not rows:
            return False
        row = rows[0]
        payload = row["payload"]
        question = payload["question"]
        source = SourceRef(
            **{
                **question["source"],
                "source_ids": tuple(question["source"]["source_ids"]),
            }
        )
        try:
            self._guard(source.recording_id)
            for sample in payload.get("revoke_samples", []):
                self._revoke_sample(sample)
            result = {
                "question_id": question["id"],
                "question_version": question["version"],
                "feedback_id": row["id"],
                "answer": payload["snapshot"]["answer"],
                "target": payload["snapshot"]["target"],
                "state": "working",
                "page_state": "working",
                "voice_state": "unneeded",
            }
            if question["kind"] == "person":
                result["person_state"] = "confirmed"
                result["voice_state"] = "rejected"
                if (
                    question.get("evidence")
                    and payload["snapshot"]["target"] != "current"
                ):
                    value = question["evidence"]
                    evidence = AudioEvidence(
                        AnalysisRef(**value["analysis"]),
                        value["track_id"],
                        tuple(tuple(s) for s in value["spans"]),
                    )
                    native = self.bridge.enroll(
                        payload["person_id"],
                        payload["name"],
                        source,
                        evidence,
                        feedback_id=row["id"],
                        scope="normal",
                    )
                    result["voice_state"] = (
                        "active" if native.get("accepted") else "rejected"
                    )
                    if native.get("accepted"):
                        accepted = [
                            h
                            for h in self.store.feedback_history(question["id"])
                            if h["result"]["state"] == "accepted"
                        ]
                        if accepted and accepted[-1]["id"] != row["id"]:
                            self._revoke_sample(str(native["sample_id"]))
                            self._person_voice_state(payload["person_id"], "revoked")
                            with self.store.transaction():
                                self.state.db.execute(
                                    "UPDATE memory_outbox SET state='superseded' WHERE scope='normal' AND id=?",
                                    (row["id"],),
                                )
                            return True
                        with self.store.transaction():
                            self.state.db.execute(
                                "INSERT OR IGNORE INTO memory_voice_links VALUES(?,?,?,?,1)",
                                (
                                    "normal",
                                    row["id"],
                                    str(native["sample_id"]),
                                    payload["person_id"],
                                ),
                            )
                elif payload["snapshot"]["target"] == "current":
                    result["voice_state"] = "unneeded"
                self._person_voice_state(payload["person_id"], result["voice_state"])
            self._guard(source.recording_id)
            self.notion.project_people_and_terms(
                tuple(filter(None, (payload.get("person_id"), payload.get("rule_id"))))
            )
            self.notion.set_result(question["id"], result)
            self.store.finish_outbox(row["id"], result)
        except Retryable as error:
            if error.code == "memory_private_egress":
                self.quarantine_private_voices()
            with self.store.transaction():
                self.state.db.execute(
                    "UPDATE memory_outbox SET attempts=attempts+1,next_attempt=? "
                    "WHERE scope=? AND id=?",
                    (now + max(error.delay, 60), "normal", row["id"]),
                )
            if isinstance(error, Permanent):
                with self.store.transaction():
                    self.state.db.execute(
                        "UPDATE memory_outbox SET state='blocked',result=? WHERE scope=? AND id=?",
                        (encoded({"error_code": error.code}), "normal", row["id"]),
                    )
        return True

    def _revoke_sample(self, sample_id):
        self.bridge.revoke(str(sample_id), scope="normal")
        with self.store.transaction():
            people = [
                r[0]
                for r in self.state.db.execute(
                    "SELECT DISTINCT person_id FROM memory_voice_links WHERE scope=? AND sample_id=?",
                    ("normal", str(sample_id)),
                )
            ]
            self.state.db.execute(
                "UPDATE memory_voice_links SET active=0 WHERE scope=? AND sample_id=?",
                ("normal", str(sample_id)),
            )
            self.store.invalidate("voice:" + str(sample_id))
            for pid in people:
                active = self.state.db.execute(
                    "SELECT 1 FROM memory_voice_links WHERE scope=? AND person_id=? AND active=1",
                    ("normal", pid),
                ).fetchone()
                self._person_voice_state(pid, "active" if active else "revoked")

    def quarantine_private_voices(self):
        refresh_private(self.cfg, self.state)
        # Native insertion can commit before Python records its returned sample ID.
        # Recover by the original immutable enrollment payload even for filtered/superseded outbox rows.
        for row in self.state.db.execute(
            "SELECT * FROM memory_outbox WHERE scope='normal'"
        ).fetchall():
            payload = json.loads(row["payload"])
            question = payload.get("question", {})
            if question.get("kind") != "person" or not question.get("evidence"):
                continue
            private = not self.store.allowed(question["source"]["recording_id"])
            history = [
                h
                for h in self.store.feedback_history(question["id"])
                if h["result"]["state"] == "accepted"
            ]
            obsolete = row["state"] == "superseded" or bool(
                history and history[-1]["id"] != row["id"]
            )
            if not (private or obsolete) or self.store.mapping(
                "enrollment_cleanup", row["id"]
            ):
                continue
            value = question["evidence"]
            source = SourceRef(
                **{
                    **question["source"],
                    "source_ids": tuple(question["source"]["source_ids"]),
                }
            )
            evidence = AudioEvidence(
                AnalysisRef(**value["analysis"]),
                value["track_id"],
                tuple(tuple(s) for s in value["spans"]),
            )
            result = self.bridge.revoke_enrollment(
                source, evidence, feedback_id=row["id"], scope="normal"
            )
            for sample in result["sample_ids"]:
                self._revoke_sample(str(sample))
            with self.store.transaction():
                if private:
                    self.state.db.execute(
                        "UPDATE memory_outbox SET state='blocked',result=? WHERE scope='normal' AND id=?",
                        (encoded({"error_code": "memory_private_egress"}), row["id"]),
                    )
                self.store.map(
                    "enrollment_cleanup",
                    row["id"],
                    {"sample_ids": result["sample_ids"]},
                )
        rows = self.state.db.execute(
            "SELECT v.sample_id,o.payload FROM memory_voice_links v JOIN memory_outbox o ON "
            "v.scope=o.scope AND v.feedback_id=o.id WHERE v.scope=? AND v.active=1",
            ("normal",),
        ).fetchall()
        samples = {
            r["sample_id"]
            for r in rows
            if not self.store.allowed(
                json.loads(r["payload"])["question"]["source"]["recording_id"]
            )
        }
        for sample in samples:
            self._revoke_sample(sample)

    def _result_for_revision(self, job):
        for ref in job["dependency_refs"]:
            row = self.state.db.execute(
                "SELECT result FROM memory_outbox WHERE scope=? AND id=?",
                ("normal", ref),
            ).fetchone()
            if not row:
                continue
            result = json.loads(row[0])
            if "question_id" not in result:
                continue
            jobs = [
                json.loads(r[0])
                for r in self.state.db.execute(
                    "SELECT result FROM memory_revisions WHERE scope='normal' AND state='done' AND instr(data,?)>0",
                    (ref,),
                )
            ]
            pending = self.state.db.execute(
                "SELECT COUNT(*) FROM memory_revisions WHERE scope='normal' AND state NOT IN ('done','superseded') AND instr(data,?)>0",
                (ref,),
            ).fetchone()[0]
            result.update(
                state="partial"
                if pending or result.get("voice_state") == "rejected"
                else "applied",
                page_state="applied" if not pending else "working",
                message=f"{len(jobs)}件の記録に反映しました。"
                + (
                    "声の見本は品質待ちです。"
                    if result.get("voice_state") == "rejected"
                    else ""
                ),
            )
            with self.store.transaction():
                self.state.db.execute(
                    "UPDATE memory_outbox SET result=? WHERE scope='normal' AND id=?",
                    (encoded(result), ref),
                )
            self.notion.set_result(result["question_id"], result)

    def run_one_revision(self, now):
        refresh_private(self.cfg, self.state)
        rows = self.state.db.execute(
            "SELECT * FROM memory_revisions WHERE scope='normal' AND state IN ('queued','working') "
            "AND next_attempt<=? ORDER BY rowid",
            (now,),
        ).fetchall()
        if not rows:
            return False
        progressed = False
        job = None
        for candidate in rows:
            selected = {**dict(candidate), **json.loads(candidate["data"])}
            code = None
            if not self.store.allowed(selected["recording_id"]):
                code = "revision_local_only"
            original_row = self.state.db.execute(
                "SELECT * FROM jobs WHERE id=?", (selected["recording_id"],)
            ).fetchone()
            if not original_row:
                code = "revision_original_missing"
            dependencies = [
                self.state.db.execute(
                    "SELECT state FROM memory_outbox WHERE scope='normal' AND id=?",
                    (ref,),
                ).fetchone()
                for ref in selected["dependency_refs"]
            ]
            if any(d and d[0] in ("blocked", "superseded") for d in dependencies):
                code = "revision_feedback_blocked"
            if code:
                with self.store.transaction():
                    self.state.db.execute(
                        "UPDATE memory_revisions SET state='blocked',result=? WHERE scope='normal' AND id=?",
                        (encoded({"error_code": code}), selected["id"]),
                    )
                progressed = True
                continue
            if original_row["stage"] != "done" or any(
                d and d[0] != "done" for d in dependencies
            ):
                with self.store.transaction():
                    self.state.db.execute(
                        "UPDATE memory_revisions SET next_attempt=? WHERE scope='normal' AND id=?",
                        (now + 60, selected["id"]),
                    )
                continue
            job = selected
            original = dict(original_row)
            break
        if job is None:
            return progressed
        request = RevisionRequest(
            **{k: job[k] for k in RevisionRequest.__dataclass_fields__}
        )
        from .revisions import publish_revision, revision_path, discard_staged_revision

        folder = revision_path(self.cfg, request).parent
        record_path = folder / (request.revision_id + ".record.json")
        try:
            self._guard(request.recording_id)
            with self.store.transaction():
                self.state.db.execute(
                    "UPDATE memory_revisions SET state='working' WHERE scope='normal' AND id=?",
                    (request.revision_id,),
                )
            if record_path.is_file():
                record = json.loads(record_path.read_text())
            else:
                transcript = json.loads(
                    (
                        self.cfg.data / "transcripts" / (request.recording_id + ".json")
                    ).read_text()
                )
                enrichment = self.after_asr(original, transcript)
                record = self.build_record(original, transcript, enrichment)
                atomic_json(record_path, record)
            client = self.notion.client.guarded(
                lambda: self._guard(request.recording_id, record)
            )
            result = publish_revision(
                client,
                request,
                record,
                resume=revision_path(self.cfg, request).exists(),
            )
            with self.store.transaction():
                self.state.db.execute(
                    "UPDATE memory_revisions SET state='done',result=? WHERE scope='normal' AND id=?",
                    (encoded(result), request.revision_id),
                )
            self._result_for_revision(job)
        except Retryable as error:
            if error.code == "revision_superseded":
                discard_staged_revision(
                    self.notion.client.guarded(
                        lambda: self._guard(request.recording_id)
                    ),
                    request,
                )
                state = "superseded"
            else:
                state = "blocked" if isinstance(error, Permanent) else "working"
            with self.store.transaction():
                self.state.db.execute(
                    "UPDATE memory_revisions SET state=?,next_attempt=?,result=? "
                    "WHERE scope='normal' AND id=?",
                    (
                        state,
                        now + max(error.delay, 60),
                        encoded({"error_code": error.code}),
                        request.revision_id,
                    ),
                )
        return True

    def seed(self, recording_ids):
        count = 0
        for recording_id in recording_ids:
            row = self._row(recording_id)
            path = self.cfg.data / "transcripts" / (recording_id + ".json")
            if not path.is_file():
                raise Permanent("memory_seed_asr_missing")
            self.after_asr(row, json.loads(path.read_text()))
            count += 1
        self.notion.project_people_and_terms()
        self.notion.project_pending()
        return {
            "seeded": count,
            "questions": len(self.store.questions()),
            "voices_confirmed_by_seed": 0,
        }

    def run_one_seed(self, now):
        rows = self.state.db.execute(
            "SELECT local_key,data FROM memory_mappings WHERE scope='normal' AND kind='seed' ORDER BY rowid"
        ).fetchall()
        for row in rows:
            value = json.loads(row["data"])
            if value.get("state") != "queued" or value.get("next_attempt", 0) > now:
                continue
            try:
                result = self.seed([row["local_key"]])
                self.store.map("seed", row["local_key"], {"state": "done", **result})
            except Retryable as error:
                self.store.map(
                    "seed",
                    row["local_key"],
                    {
                        "state": "blocked"
                        if isinstance(error, Permanent)
                        else "queued",
                        "error_code": error.code,
                        "next_attempt": now + max(error.delay, 300),
                    },
                )
            return True
        return False

    def status(self):
        return {
            "automatic_memory_enabled": self.cfg.memory_enabled,
            "collection_enabled": self.cfg.memory_collect_enabled,
            "policy_ready": bool(read_policy(self.cfg)),
            "people": len(self.store.people()),
            "pending_questions": sum(
                q["state"] in ("pending", "held") for q in self.store.questions()
            ),
            "pending_outbox": len(self.store.pending_outbox(time.time())),
            "pending_revisions": len(self.store.revision_jobs()),
            "active_voice_samples": self.state.db.execute(
                "SELECT COUNT(*) FROM memory_voice_links WHERE scope='normal' AND active=1"
            ).fetchone()[0],
        }

    def start_feedback_poller(self):
        if not self.cfg.cloud_enabled or not self.store.mapping("bootstrap", "pending"):
            return
        # Resolve the existing Keychain credential before a heavy subprocess can start.
        self.notion.client.token()
        self._poll_stop = threading.Event()

        def run():
            state = State(self.cfg.data / "state.sqlite3")
            try:
                store = MemoryStore(state.db, scope="normal")
                notion = NotionMemory(self.notion.client, store)
                worker = MemoryWorker(
                    self.cfg, state, self.bridge, self.generator, notion
                )
                while not self._poll_stop.is_set():
                    try:
                        worker.poll_feedback(time.time())
                    except Exception as error:
                        logging.warning(
                            "memory_feedback_poll_failed class=%s", type(error).__name__
                        )
                    ui_ready = (store.mapping("ui", "enabled") or {}).get("ready")
                    self._poll_stop.wait(
                        5 if ui_ready else min(self.cfg.memory_poll_seconds, 30)
                    )
            finally:
                state.close()

        self._poll_thread = threading.Thread(
            target=run, name="vmp-feedback", daemon=True
        )
        self._poll_thread.start()

    def stop_feedback_poller(self):
        if self._poll_stop:
            self._poll_stop.set()
        if self._poll_thread:
            self._poll_thread.join(timeout=2)
