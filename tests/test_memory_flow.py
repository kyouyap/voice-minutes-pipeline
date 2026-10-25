"""Full persistent flow: real WAV/SQLite/records and HTTP contract, fake ML only."""

import dataclasses
import hashlib
import json
import tempfile
import unittest
import urllib.parse
import wave
import threading
from pathlib import Path
from unittest.mock import patch
from voice_minutes.integrations import NotionClient
from voice_minutes.memory_store import MemoryStore
from voice_minutes.memory_types import (
    AnalysisRef,
    FeedbackSnapshot,
    SourceRef,
)
from voice_minutes.notion_memory import NotionMemory
from voice_minutes.pipeline import Config, Pipeline, State, atomic_json, Retryable
from voice_minutes.records import RecordBuilder, source_units
from test_records import fake_generation
from test_notion_memory import MemoryHTTP, content
from test_revisions import RevisionHTTP

try:
    from voice_minutes.memory_worker import MemoryWorker
except ImportError:
    MemoryWorker = None


class FlowHTTP:
    def __init__(self):
        self.memory = MemoryHTTP()
        self.publication = RevisionHTTP()

    def __call__(self, req, timeout):
        path = urllib.parse.urlparse(req.full_url).path.removeprefix("/v1/")
        method = req.get_method()
        body = json.loads(req.data) if req.data else {}
        if (
            method == "POST"
            and path == "pages"
            and "処理ID" in body.get("properties", {})
        ):
            target = self.publication
        elif (
            path.endswith("/query")
            and body.get("filter", {}).get("property") == "処理ID"
        ):
            target = self.publication
        elif path.startswith("pages/") and path.split("/")[1].startswith("page-"):
            target = self.publication
        elif path.startswith("blocks/") and path.split("/")[1] in {
            **self.publication.children,
            **self.publication.blocks,
        }:
            target = self.publication
        else:
            target = self.memory
        return target(req, timeout)


class FixtureGenerator:
    def __init__(self, cfg):
        self.cfg = cfg
        self.calls = []
        self.after_generate = None

    def generate(self, data, *, prompt=None, schema=None):
        self.calls.append(data)
        if Path(schema).name == "person-memory.schema.json":
            result = {"candidates": []}
        elif Path(schema).name == "word-corrections.schema.json":
            if data["mode"] == "apply":
                result = {
                    "edits": [m for r in data["rules"] for m in r["matches"]],
                    "questions": [],
                }
            else:
                questions = []
                for u in data["units"]:
                    if "機能の使用" in u["text"]:
                        start = u["start"] + u["text"].index("使用")
                        questions.append(
                            {
                                "source_id": u["id"],
                                "start": start,
                                "end": start + 2,
                                "before": "使用",
                                "candidates": ["仕様"],
                                "reason": "文脈上の意味を確認したい",
                                "conditions": {"contains": "機能の使用"},
                            }
                        )
                result = {"edits": [], "questions": questions}
        else:
            result = fake_generation(data)
        if self.after_generate:
            callback = self.after_generate
            self.after_generate = None
            callback()
        return result

    def __call__(self, transcript):
        return RecordBuilder(self.cfg, self.generate)(transcript)


class FixtureBridge:
    def __init__(self):
        self.enrollments = {}
        self.reject_quality = False
        self.analyzed = []
        self.after_analyze = None
        self.after_enroll = None

    def analyze(self, audio, *, recording_id, scope):
        self.analyzed.append((recording_id, scope))
        if self.after_analyze:
            callback = self.after_analyze
            self.after_analyze = None
            callback()
        return AnalysisRef(
            recording_id, "analysis-" + recording_id, "model-a", "fixture.json"
        )

    def load_analysis(self, ref, *, scope):
        return {
            "ref": dataclasses.asdict(ref),
            "audio_hash": ref.recording_id,
            "model_id": "model-a",
            "segments": [
                {"track_id": "one", "start": 0.0, "end": 10.0, "overlap": False},
                {"track_id": "one", "start": 10.0, "end": 20.0, "overlap": False},
            ],
        }

    def matches(self, analysis, *, policy, scope):
        active = [e for e in self.enrollments.values() if not e.get("revoked")]
        if not active:
            return []
        sample = active[-1]
        return [
            {
                "track_id": "one",
                "start": a,
                "end": b,
                "model_id": "model-a",
                "analysis_hash": analysis.analysis_hash,
                "winner_slug": sample["person_id"],
                "similarity": 0.93,
                "runner_up_similarity": 0.60,
                "accepted": 0.93 >= policy.threshold,
                "sample_ids": [sample["sample_id"]],
            }
            for a, b in ((0.0, 10.0), (10.0, 20.0))
        ]

    def enroll(self, person_id, name, source, evidence, *, feedback_id, scope):
        if self.reject_quality:
            return {"accepted": False, "reason": "fixture quality rejection"}
        if feedback_id not in self.enrollments:
            self.enrollments[feedback_id] = {
                "sample_id": str(len(self.enrollments) + 1),
                "person_id": person_id,
                "scope": scope,
            }
        if self.after_enroll:
            callback = self.after_enroll
            self.after_enroll = None
            callback()
        return {"accepted": True, **self.enrollments[feedback_id]}

    def revoke(self, sample_id, *, scope):
        for row in self.enrollments.values():
            if row["sample_id"] == sample_id and row["scope"] == scope:
                row["revoked"] = True
        return {"sample_id": sample_id, "revoked": True}

    def revoke_enrollment(self, source, evidence, *, feedback_id, scope):
        row = self.enrollments.get(feedback_id)
        if row and row["scope"] == scope:
            row["revoked"] = True
            return {"sample_ids": [row["sample_id"]]}
        return {"sample_ids": []}


class MemoryFlowTests(unittest.TestCase):
    def test_crash_after_native_insert_is_quarantined_without_a_python_voice_link(self):
        worker = self.worker()
        p = self.pipeline(worker)
        rid = self.add_audio("仕事を変えたい。家族の予定を相談する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        self.answer(self.question(), "自分")
        worker.poll_feedback(1000)

        def crash():
            raise SystemExit("simulated process death after native commit")

        self.bridge.after_enroll = crash
        with self.assertRaises(SystemExit):
            worker.run_one_outbox(1000)
        self.assertEqual(
            self.state.db.execute("SELECT COUNT(*) FROM memory_voice_links").fetchone()[
                0
            ],
            0,
        )
        self.assertEqual(len(self.bridge.enrollments), 1)
        atomic_json(
            self.cfg.inbox / "local-only/intent.wav.ready.json",
            {"sha256": rid, "recorded_at": "2026-10-25T10:00:00+09:00"},
        )
        resumed = self.worker()
        resumed.quarantine_private_voices()
        self.assertFalse(
            [v for v in self.bridge.enrollments.values() if not v.get("revoked")]
        )
        self.assertEqual(self.store.pending_outbox(1400), [])

    def test_orphaned_native_insert_is_revoked_when_its_answer_is_superseded(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("仕事を変えたい。家族の予定を相談する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        question = self.question()
        self.answer(question, "兄")
        worker.poll_feedback(1000)

        def crash():
            raise SystemExit("simulated native commit")

        self.bridge.after_enroll = crash
        with self.assertRaises(SystemExit):
            worker.run_one_outbox(1000)
        self.answer(question, "友人")
        worker.poll_feedback(1400)
        resumed = self.worker()
        resumed.run_one_outbox(1400)
        active = [v for v in self.bridge.enrollments.values() if not v.get("revoked")]
        friend = next(p for p in self.store.people() if p["name"] == "友人")
        self.assertEqual([v["person_id"] for v in active], [friend["id"]])

    def test_repoll_keeps_the_verified_applied_state_and_completion_message(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("仕事を変えたい。家族の予定を相談する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        question = self.question()
        self.answer(question, "兄")
        self.drain(worker, 1000)
        row = self.http.memory.pages[
            self.store.mapping("question", question["id"])["id"]
        ]
        before = json.loads(json.dumps(row["properties"]))
        self.assertEqual(before["状態"]["select"]["name"], "反映済み")
        worker.poll_feedback(1400)
        self.assertEqual(row["properties"]["状態"], before["状態"])
        self.assertEqual(row["properties"]["結果"], before["結果"])

    def test_profile_rename_revises_confirmed_speaker_names_on_the_same_page(self):
        worker = self.worker()
        p = self.pipeline(worker)
        rid = self.add_audio("仕事を変えたい。家族の予定を相談する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        question = self.question()
        self.answer(question, "兄")
        self.drain(worker, 1000)
        pid = self.store.decisions(rid, question["source"]["asr_hash"])[0]["person_id"]
        qid = self.store.freeze_question(
            {
                "key": "rename-person",
                "kind": "profile_name",
                "person_id": pid,
                "new_name": "太郎",
                "source": question["source"],
                "representatives": question["representatives"],
            }
        )
        self.store.accept_feedback(
            FeedbackSnapshot(
                qid, self.store.get_question(qid)["version"], "はい", apply=True
            )
        )
        worker.run_one_outbox(1400)
        worker.run_one_revision(1400)
        body = "\n".join(self.http.publication.text(p.state.rows()[0]["notion_id"]))
        self.assertIn("太郎: ", body)
        self.assertNotIn("兄: ", body)
        self.assertEqual(
            self.store.decisions(rid, question["source"]["asr_hash"])[0]["person_id"],
            pid,
        )

    def test_a_private_or_waiting_revision_cannot_starve_another_recording(self):
        worker = self.worker()
        p = self.pipeline(worker)
        first = self.add_audio("仕事を変えたい。家族の予定を相談する。")
        second = self.add_audio("今日は旅行の話をする。友人の予定を考える。", 2)
        p.scan(1)
        p.scan(2)
        p.tick(3)
        for obstacle in ("private", "unfinished", "blocked_feedback"):
            with self.subTest(obstacle=obstacle):
                self.state.db.execute("DELETE FROM memory_revisions")
                self.state.db.execute("DELETE FROM private_intents")
                self.state.update(first, stage="done")
                dependencies = ()
                if obstacle == "blocked_feedback":
                    self.state.db.execute(
                        "INSERT OR REPLACE INTO memory_outbox(scope,id,kind,state,payload) VALUES('normal','blocked-fixture','feedback','blocked','{}')"
                    )
                    dependencies = ("blocked-fixture",)
                a = self.store.queue_revision(
                    first, "first-" + obstacle, "correction", dependencies
                )
                b = self.store.queue_revision(
                    second, "second-" + obstacle, "correction"
                )
                if obstacle == "private":
                    self.state.db.execute(
                        "INSERT INTO private_intents VALUES(?)", (first,)
                    )
                if obstacle == "unfinished":
                    self.state.update(first, stage="transcribed")
                worker.run_one_revision(1400)
                self.assertEqual(
                    self.state.db.execute(
                        "SELECT state FROM memory_revisions WHERE id=?", (b,)
                    ).fetchone()[0],
                    "done",
                )
                if obstacle != "unfinished":
                    self.assertEqual(
                        self.state.db.execute(
                            "SELECT state FROM memory_revisions WHERE id=?", (a,)
                        ).fetchone()[0],
                        "blocked",
                    )

    def test_later_same_name_answer_requires_an_explicit_frozen_person_choice(self):
        worker = self.worker()
        p = self.pipeline(worker)
        first = self.add_audio("仕事を変えたい。家族の予定を相談する。")
        second = self.add_audio("今日は旅行の話をする。友人の予定を考える。", 2)
        p.scan(1)
        p.scan(2)
        p.tick(3)
        questions = {
            q["source"]["recording_id"]: q
            for q in self.store.questions()
            if q["kind"] == "person"
        }
        self.answer(questions[first], "兄")
        self.answer(questions[second], "兄")
        worker.poll_feedback(1000)
        brothers = [
            p
            for p in self.store.people()
            if p["name"] == "兄" and p["identity_state"] == "confirmed"
        ]
        self.assertEqual(len(brothers), 1)
        refreshed = self.store.get_question(questions[second]["id"])
        self.assertNotEqual(refreshed["version"], questions[second]["version"])
        self.assertTrue(refreshed["new_person_answers"])
        choice = next(
            k for k, v in refreshed["choices"].items() if v == brothers[0]["id"]
        )
        row = self.http.memory.pages[
            self.store.mapping("question", refreshed["id"])["id"]
        ]
        row["properties"]["回答"] = {
            "rich_text": [{"type": "text", "text": {"content": choice}}]
        }
        row["properties"]["反映する"] = {"checkbox": True}
        worker.poll_feedback(1400)
        self.assertEqual(
            {
                d["person_id"]
                for d in self.store.decisions(second, refreshed["source"]["asr_hash"])
            },
            {brothers[0]["id"]},
        )

    def test_an_explicit_different_person_choice_does_not_merge_same_names(self):
        worker = self.worker()
        p = self.pipeline(worker)
        first = self.add_audio("仕事を変えたい。家族の予定を相談する。")
        second = self.add_audio("今日は旅行の話をする。友人の予定を考える。", 2)
        p.scan(1)
        p.scan(2)
        p.tick(3)
        questions = {
            q["source"]["recording_id"]: q
            for q in self.store.questions()
            if q["kind"] == "person"
        }
        self.answer(questions[first], "兄")
        self.answer(questions[second], "兄")
        worker.poll_feedback(1000)
        refreshed = self.store.get_question(questions[second]["id"])
        choice = next(iter(refreshed["new_person_answers"]))
        row = self.http.memory.pages[
            self.store.mapping("question", refreshed["id"])["id"]
        ]
        row["properties"]["回答"] = {
            "rich_text": [{"type": "text", "text": {"content": choice}}]
        }
        row["properties"]["反映する"] = {"checkbox": True}
        worker.poll_feedback(1400)
        brothers = [
            p
            for p in self.store.people()
            if p["name"] == "兄" and p["identity_state"] == "confirmed"
        ]
        self.assertEqual(len(brothers), 2)
        self.assertNotEqual(
            self.store.decisions(first, questions[first]["source"]["asr_hash"])[0][
                "person_id"
            ],
            self.store.decisions(second, refreshed["source"]["asr_hash"])[0][
                "person_id"
            ],
        )

    def test_name_rebinding_cannot_replace_a_newer_question_version(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("仕事を変えたい。家族の予定を相談する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        old = self.question()
        new = {k: v for k, v in old.items() if k not in ("id", "version", "state")}
        new["conditions"] = {"contains": "更新された確認条件"}
        self.store.freeze_question(new)
        version = self.store.get_question(old["id"])["version"]
        worker._refresh_person_choice(old, "兄")
        self.assertEqual(self.store.get_question(old["id"])["version"], version)

    def test_a_new_recording_projects_its_candidate_profile_and_question_relation(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("仕事を変えたい。家族の予定を相談する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        question = self.question()
        mapping = self.store.mapping("person", question["person_id"])
        self.assertIsNotNone(mapping)
        page_id = self.store.mapping("question", question["id"])["id"]
        self.assertEqual(
            self.http.memory.pages[page_id]["properties"]["人物"]["relation"],
            [{"id": mapping["id"]}],
        )

    def test_seeding_again_does_not_reextract_its_new_profile_candidates(self):
        original = self.generator.generate

        def generate(data, *, prompt=None, schema=None):
            if Path(schema).name == "person-memory.schema.json":
                self.generator.calls.append(data)
                return {
                    "candidates": [
                        {
                            "name": "兄",
                            "kind": "mentioned",
                            "person_id": None,
                            "source_ids": ["S000001"],
                            "quote": "兄が話した。",
                            "facts": [
                                {
                                    "attribute": "relationship",
                                    "value": "兄",
                                    "quote": "兄が話した。",
                                    "valid_from": None,
                                    "valid_to": None,
                                }
                            ],
                        }
                    ]
                }
            return original(data, prompt=prompt, schema=schema)

        self.generator.generate = generate
        worker = self.worker()
        p = self.pipeline(worker)
        recording = self.add_audio("兄が話した。家族について考える。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        before = len(self.generator.calls)
        worker.seed([recording])
        self.assertEqual(len(self.generator.calls), before)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        p = Path(self.temp.name)
        self.cfg = Config(
            p / "inbox",
            p / "data",
            p / "logs",
            settle_seconds=0,
            cloud_enabled=True,
            data_source_id="conversation-source",
            memory_enabled=True,
        )
        self.cfg.inbox.mkdir()
        self.state = State(self.cfg.data / "state.sqlite3")
        self.addCleanup(self.state.close)
        self.store = MemoryStore(self.state.db, scope="normal")
        self.http = FlowHTTP()
        self.client = NotionClient(self.cfg, "test-token", self.http)
        self.sleep = patch("voice_minutes.integrations.time.sleep", return_value=None)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)
        self.notion = NotionMemory(self.client, self.store)
        self.notion.bootstrap("parent")
        self.bridge = FixtureBridge()
        self.generator = FixtureGenerator(self.cfg)
        self.asr_calls = []
        self.texts = {}
        policy = self.cfg.data / "memory/fixture-policy.json"
        atomic_json(
            policy,
            {
                "status": "calibrated",
                "model_id": "model-a",
                "threshold": 0.8,
                "min_margin": 0.1,
                "version": "fixture",
                "partition_recordings": {
                    "enrollment": ["train"],
                    "tuning": ["tune"],
                    "evaluation": ["heldout"],
                },
            },
        )
        self.cfg.memory_voice_policy_path = str(policy)

    def worker(self):
        self.assertIsNotNone(MemoryWorker, "memory worker is missing")
        return MemoryWorker(
            self.cfg, self.state, self.bridge, self.generator, self.notion
        )

    def pipeline(self, worker):
        def asr(path):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.asr_calls.append(digest)
            text = self.texts[digest]
            segments = []
            for i, u in enumerate(source_units({"text": text})):
                segments.append(
                    {"text": u["text"], "start": i * 10.0 + 1.0, "end": i * 10.0 + 9.0}
                )
            return {"text": text, "segments": segments}

        p = Pipeline(self.cfg, asr, self.generator, self.client, memory=worker)
        self.addCleanup(p.state.close)
        return p

    def add_audio(self, text, index=1):
        audio = self.cfg.inbox / f"recording-{index}.wav"
        with wave.open(str(audio), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes(bytes([index, 0]) * 16000 * 25)
        digest = hashlib.sha256(audio.read_bytes()).hexdigest()
        self.texts[digest] = text
        atomic_json(
            audio.with_suffix(".wav.ready.json"),
            {"sha256": digest, "recorded_at": f"2026-10-25T10:{index:02}:00+09:00"},
        )
        return digest

    def question(self, kind="person"):
        return next(q for q in self.store.questions() if q["kind"] == kind)

    def answer(self, question, value):
        row = next(
            p
            for p in self.http.memory.pages.values()
            if question["id"]
            in content(p["properties"].get("管理キー", {}).get("rich_text", []))
        )
        row["properties"]["回答"] = {
            "rich_text": [{"type": "text", "text": {"content": value}}]
        }
        row["properties"]["反映する"] = {"checkbox": True}

    def drain(self, worker, now=1000):
        worker.poll_feedback(now)
        for _ in range(8):
            work = worker.run_one_outbox(now)
            work = worker.run_one_revision(now) or work
            if not work:
                break

    def test_collection_without_calibration_never_accepts_a_voice_name(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("仕事を変えたい。新しい会社を探している。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        self.answer(self.question(), "兄")
        self.drain(worker)
        self.cfg.memory_enabled = False
        self.cfg.memory_collect_enabled = True
        self.cfg.memory_voice_policy_path = ""
        second = self.add_audio("次の会社について考えたい。働く時間を相談する。", 2)
        p.scan(4)
        p.scan(5)
        p.tick(6)
        record = json.loads(
            (self.cfg.data / "summaries" / f"{second}.json").read_text()
        )
        self.assertEqual(record["version"], 3)
        self.assertFalse(
            any(
                d["state"] == "matched"
                for d in self.store.decisions(
                    second, record["provenance"]["source_hash"]
                )
            )
        )
        self.assertEqual(
            len([q for q in self.store.questions() if q["kind"] == "person"]), 2
        )

    def test_private_rule_origin_survives_packaging_and_cached_record_guard(self):
        from voice_minutes.vocabulary import Vocabulary

        worker = self.worker()
        p = self.pipeline(worker)
        first = self.add_audio("機能の使用を確認する。道具を使用する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        self.answer(self.question("word"), "仕様")
        self.drain(worker)
        second = self.add_audio("機能の使用を確認する。別の道具を使用する。", 2)
        p.scan(4)
        p.scan(5)
        p.tick(6)
        r = self.store.recording(second)
        units = self.store.units(second, r["asr_hash"])
        packages = Vocabulary(self.store).candidates(
            SourceRef(second, r["asr_hash"], tuple(u["id"] for u in units)),
            "".join(u["text"] for u in units),
            {},
        )
        with self.state.db:
            self.state.db.execute("INSERT INTO private_intents VALUES(?)", (first,))
        with self.assertRaises(Retryable):
            worker._guard(second, packages)
        from voice_minutes.vocabulary import propose

        with self.assertRaises(Retryable):
            propose(
                SourceRef(second, r["asr_hash"], tuple(u["id"] for u in units)),
                packages,
                worker._generate(second),
            )
        cached = json.loads(
            (self.cfg.data / "summaries" / (second + ".json")).read_text()
        )
        with self.assertRaises(Retryable):
            worker._guard(second, cached)

    def test_private_intent_during_enrollment_immediately_revokes_the_new_sample(self):
        worker = self.worker()
        p = self.pipeline(worker)
        recording = self.add_audio("仕事を変えたい。新しい会社を探している。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        self.answer(self.question(), "兄")
        worker.poll_feedback(1000)
        self.bridge.after_enroll = lambda: atomic_json(
            self.cfg.inbox / "local-only/intent.wav.ready.json",
            {"sha256": recording, "recorded_at": "2026-10-25T10:00:00+09:00"},
        )
        worker.run_one_outbox(1000)
        self.assertTrue(all(v.get("revoked") for v in self.bridge.enrollments.values()))
        self.assertEqual(
            self.state.db.execute(
                "SELECT count(*) FROM memory_voice_links WHERE active=1"
            ).fetchone()[0],
            0,
        )

    def test_actual_evaluator_reports_insufficient_data_without_activating(self):
        from voice_minutes.memory_evaluation import evaluate

        worker = self.worker()
        p = self.pipeline(worker)
        recording = self.add_audio("仕事について相談する。次の話をする。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        fixture = self.cfg.data / "memory/labels.json"
        atomic_json(
            fixture,
            {
                "human_verified": True,
                "labels": [
                    {
                        "recording_id": recording,
                        "source_id": "S000001",
                        "person_id": None,
                        "partition": "tuning",
                    }
                ],
            },
        )
        report = evaluate(self.cfg, self.store, self.bridge, fixture)
        self.assertEqual(report["status"], "insufficient_data")
        self.assertEqual(report["labels"], 1)
        atomic_json(fixture, {"human_verified": False, "labels": []})
        self.assertEqual(
            evaluate(self.cfg, self.store, self.bridge, fixture)["status"],
            "insufficient_data",
        )

    def test_operator_word_request_gets_grounded_confirmation_before_application(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("機能の使用を確認する。道具を使用する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        page = p.state.rows()[0]["notion_id"]
        pending = self.store.mapping("bootstrap", "pending")["data_source_id"]
        self.client.request(
            "POST",
            "pages",
            {
                "parent": {"data_source_id": pending},
                "properties": {
                    "確認内容": {"title": [{"text": {"content": "表記の訂正"}}]},
                    "種類": {"select": {"name": "訂正依頼"}},
                    "対象の会話": {"relation": [{"id": page}]},
                    "回答": {"rich_text": [{"text": {"content": "使用 → 仕様"}}]},
                    "抜粋": {
                        "rich_text": [{"text": {"content": "機能の使用を確認する。"}}]
                    },
                    "反映する": {"checkbox": True},
                },
            },
            write=True,
        )
        worker.poll_feedback(1000)
        questions = [
            q for q in self.store.questions() if q["key"].startswith("request:")
        ]
        self.assertEqual(len(questions), 1)
        self.assertEqual(questions[0]["rule"]["before"], "使用")
        self.assertEqual(
            questions[0]["representatives"][0]["text"], "機能の使用を確認する。"
        )
        self.assertEqual(self.store.pending_outbox(1000), [])
        worker.poll_feedback(1400)
        self.assertEqual(
            len([q for q in self.store.questions() if q["key"].startswith("request:")]),
            1,
        )

    def test_record_once_confirm_voice_and_recognize_next_recording_without_another_question(
        self,
    ):
        worker = self.worker()
        p = self.pipeline(worker)
        first = self.add_audio("来月から仕事を変えたい。新しい会社を探している。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        self.answer(self.question(), "兄")
        self.drain(worker)
        self.assertEqual(len(self.bridge.enrollments), 1)
        second = self.add_audio(
            "働き方を考え直している。次はどんな会社がよいだろう。", 2
        )
        p.scan(4)
        p.scan(5)
        p.tick(6)
        record = json.loads(
            (self.cfg.data / "summaries" / f"{second}.json").read_text()
        )
        self.assertEqual(record["version"], 3)
        self.assertTrue(
            all(e["speaker"] == "兄" for s in record["sections"] for e in s["entries"])
        )
        self.assertEqual(
            len([q for q in self.store.questions() if q["kind"] == "person"]), 1
        )
        self.assertEqual(self.asr_calls, [first, second])

    def test_quality_rejection_preserves_identity_and_revises_page_without_voice(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.bridge.reject_quality = True
        digest = self.add_audio("仕事を変えたい。新しい会社を探している。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        page = next(r for r in p.state.rows() if r["id"] == digest)["notion_id"]
        self.answer(self.question(), "兄")
        self.drain(worker)
        self.assertTrue(
            any(
                p["name"] == "兄" and p["identity_state"] == "confirmed"
                for p in self.store.people()
            )
        )
        self.assertEqual(self.bridge.enrollments, {})
        self.assertEqual(
            next(r for r in p.state.rows() if r["id"] == digest)["notion_id"], page
        )
        self.assertIn("兄: ", "\n".join(self.http.publication.text(page)))

    def test_word_answer_updates_same_page_without_asr_or_diarization_rerun(self):
        worker = self.worker()
        p = self.pipeline(worker)
        digest = self.add_audio("機能の使用を確認する。道具を使用する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        page = p.state.rows()[0]["notion_id"]
        self.answer(self.question("word"), "仕様")
        before = len(self.bridge.analyzed)
        self.drain(worker)
        text = "\n".join(self.http.publication.text(page))
        self.assertIn("機能の仕様", text)
        self.assertIn("道具を使用する", text)
        self.assertEqual(self.asr_calls, [digest])
        self.assertEqual(len(self.bridge.analyzed), before)
        self.assertEqual(len(self.http.publication.pages), 1)

    def test_private_intent_during_ai_stops_later_ai_and_notion_projection(self):
        worker = self.worker()
        p = self.pipeline(worker)
        digest = self.add_audio("仕事を変えたい。家族とも相談する。")
        p.scan(1)
        p.scan(2)

        def private():
            atomic_json(
                self.cfg.inbox / "local-only/intent.wav.ready.json",
                {"sha256": digest, "recorded_at": "2026-10-25T10:00:00+09:00"},
            )

        self.generator.after_generate = private
        p.tick(3)
        self.assertEqual(self.http.publication.pages, [])
        self.assertEqual(self.store.questions(), [])
        self.assertEqual(len(self.generator.calls), 1)

    def test_seed_reuses_existing_asr_without_editing_the_old_page_or_enrolling_a_voice(
        self,
    ):
        worker = self.worker()
        p = self.pipeline(worker)
        digest = self.add_audio("仕事の相談をした。家族のことも話した。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        before = len(self.http.publication.requests)
        self.asr_calls.clear()
        result = worker.seed([digest])
        self.assertEqual(result["seeded"], 1)
        self.assertEqual(self.asr_calls, [])
        self.assertEqual(self.bridge.enrollments, {})
        writes = [
            r
            for r in self.http.publication.requests[before:]
            if r[0] in ("POST", "PATCH")
        ]
        self.assertEqual(writes, [])

    def test_matching_past_only_queues_the_frozen_explicit_targets(self):
        for rid in ("current", "matching", "unrelated"):
            self.store.index_recording(
                rid, "asr", [{"id": "S1", "text": "機能の使用", "start": 0, "end": 5}]
            )
        source = SourceRef("current", "asr", ("S1",))
        qid = self.store.freeze_question(
            {
                "key": "word",
                "kind": "word",
                "source": dataclasses.asdict(source),
                "rule": {"before": "使用", "conditions": {"contains": "機能の使用"}},
                "edits": [],
                "matching_past": ["matching"],
            }
        )
        self.store.accept_feedback(
            FeedbackSnapshot(
                qid,
                self.store.get_question(qid)["version"],
                "仕様",
                target="matching_past",
                apply=True,
            )
        )
        self.assertEqual(
            sorted(r["recording_id"] for r in self.store.revision_jobs()),
            ["current", "matching"],
        )

    def test_correcting_an_identity_revokes_the_previous_voice_sample(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("仕事を変えたい。別の会社を探している。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        question = self.question()
        self.answer(question, "兄")
        self.drain(worker, 1000)
        self.answer(question, "友人")
        self.drain(worker, 1400)
        active = [v for v in self.bridge.enrollments.values() if not v.get("revoked")]
        self.assertEqual(len(active), 1)
        self.assertTrue(any(v.get("revoked") for v in self.bridge.enrollments.values()))
        self.assertEqual(
            next(p for p in self.store.people() if p["name"] == "兄")["identity_state"],
            "candidate",
        )

    def test_changed_word_answer_replaces_the_previous_edit_from_raw_asr(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("機能の使用を確認する。道具を使用する。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        question = self.question("word")
        self.answer(question, "仕様")
        self.drain(worker, 1000)
        self.answer(question, "仕様書")
        self.drain(worker, 1400)
        body = "\n".join(self.http.publication.text(p.state.rows()[0]["notion_id"]))
        self.assertIn("機能の仕様書を確認する", body)
        self.assertNotIn("機能の仕様を確認する", body)
        self.assertEqual(len(self.asr_calls), 1)

    def test_a_late_private_intent_removes_its_voice_from_normal_matching(self):
        worker = self.worker()
        p = self.pipeline(worker)
        first = self.add_audio("仕事を変えたい。別の会社を探している。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        self.answer(self.question(), "兄")
        self.drain(worker, 1000)
        atomic_json(
            self.cfg.inbox / "local-only/intent.wav.ready.json",
            {"sha256": first, "recorded_at": "2026-10-25T10:00:00+09:00"},
        )
        second = self.add_audio("仕事について話したい。家族の予定も考えたい。", 2)
        p.scan(4)
        p.scan(5)
        p.tick(6)
        self.assertTrue(all(v.get("revoked") for v in self.bridge.enrollments.values()))
        record = json.loads(
            (self.cfg.data / "summaries" / f"{second}.json").read_text()
        )
        self.assertTrue(
            all(e["speaker"] is None for s in record["sections"] for e in s["entries"])
        )

    def test_feedback_is_durable_while_the_audio_process_has_not_finished(self):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("仕事を変えたい。別の会社を探している。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        question = self.question()
        self.cfg.memory_poll_seconds = 0.01
        worker.start_feedback_poller()
        self.addCleanup(worker.stop_feedback_poller)

        def during_audio():
            self.answer(question, "兄")
            for _ in range(100):
                if self.store.feedback_history(question["id"]):
                    break
                threading.Event().wait(0.01)
            self.assertTrue(self.store.feedback_history(question["id"]))
            self.assertEqual(self.bridge.enrollments, {})

        self.bridge.after_analyze = during_audio
        self.add_audio("次の仕事を検討している。働く場所を考えている。", 2)
        p.scan(4)
        p.scan(5)
        p.tick(6)

    def test_changed_answer_during_native_enrollment_cannot_leave_the_old_voice_active(
        self,
    ):
        worker = self.worker()
        p = self.pipeline(worker)
        self.add_audio("仕事を変えたい。別の会社を探している。")
        p.scan(1)
        p.scan(2)
        p.tick(3)
        question = self.question()
        self.answer(question, "兄")

        def change():
            self.answer(question, "友人")
            worker.poll_feedback(1400)

        self.bridge.after_enroll = change
        self.drain(worker, 1000)
        active = [v for v in self.bridge.enrollments.values() if not v.get("revoked")]
        self.assertEqual(len(active), 1)
        friend = next(p for p in self.store.people() if p["name"] == "友人")
        self.assertEqual(active[0]["person_id"], friend["id"])
