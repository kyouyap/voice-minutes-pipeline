import dataclasses
import hashlib
import sqlite3
import unittest
from voice_minutes.memory_types import (
    AnalysisRef,
    SourceRef,
    VoicePolicy,
    FeedbackSnapshot,
)
from voice_minutes.memory_store import MemoryStore
from voice_minutes.records import source_units

try:
    from voice_minutes.speakers import (
        align_units,
        resolve_speakers,
        person_questions,
        PersonMemoryExtractor,
    )
except ImportError:
    align_units = resolve_speakers = person_questions = PersonMemoryExtractor = None


class SpeakerTests(unittest.TestCase):
    def test_question_context_does_not_confirm_the_neighbouring_speaker(self):
        transcript = {
            "text": "兄の仕事はどう。考えたいね。家族の話もあるよ。",
            "segments": [
                {"text": "兄の仕事はどう。", "start": 0.0, "end": 3.0},
                {"text": "考えたいね。", "start": 3.0, "end": 7.0},
                {"text": "家族の話もあるよ。", "start": 7.0, "end": 11.0},
            ],
        }
        analysis = {
            **self.analysis,
            "segments": [
                {"track_id": "a", "start": 0.0, "end": 3.0},
                {"track_id": "b", "start": 3.0, "end": 7.0},
                {"track_id": "c", "start": 7.0, "end": 11.0},
            ],
        }
        units = self.units(transcript, analysis)
        decisions = resolve_speakers(units, [], [], policy=self.policy)
        source = SourceRef(
            "recording-a",
            hashlib.sha256(transcript["text"].encode()).hexdigest(),
            tuple(u["id"] for u in units),
        )
        question = person_questions(source, decisions, units, {})[1]
        self.assertEqual(
            question["representatives"][0]["context_before"], "兄の仕事はどう。"
        )
        self.assertEqual(tuple(question["source"]["source_ids"]), ("S000002",))

    def setUp(self):
        self.policy = VoicePolicy(0.80, 0.10, "test-policy")
        self.ref = AnalysisRef(
            "recording-a", "analysis-a", "model-a", "analysis/a.json"
        )
        self.transcript = {
            "text": "来月から仕事を変えたい。新しい会社を探している。",
            "segments": [
                {"text": "来月から仕事を変えたい。", "start": 2.0, "end": 8.0},
                {"text": "新しい会社を探している。", "start": 12.0, "end": 19.0},
            ],
        }
        self.analysis = {
            "ref": dataclasses.asdict(self.ref),
            "segments": [
                {"track_id": "track-a", "start": 1.0, "end": 9.0, "overlap": False},
                {"track_id": "track-a", "start": 11.0, "end": 20.0, "overlap": False},
            ],
        }
        self.people = [{"id": "person-a", "name": "兄", "identity_state": "confirmed"}]

    def units(self, transcript=None, analysis=None):
        self.assertIsNotNone(align_units, "speaker alignment is missing")
        transcript = transcript or self.transcript
        aligned = align_units(transcript, analysis or self.analysis)
        return [
            {**u, "audio_evidence": aligned[u["id"]]} for u in source_units(transcript)
        ]

    def matches(self, runner=0.60, **extra):
        return [
            {
                "track_id": "track-a",
                "start": 1.0,
                "end": 9.0,
                "winner_slug": "person-a",
                "similarity": 0.93,
                "runner_up_similarity": runner,
                "model_id": "model-a",
                "analysis_hash": "analysis-a",
                "sample_ids": ["1"],
                "accepted": True,
                **extra,
            },
            {
                "track_id": "track-a",
                "start": 11.0,
                "end": 20.0,
                "winner_slug": "person-a",
                "similarity": 0.93,
                "runner_up_similarity": runner,
                "model_id": "model-a",
                "analysis_hash": "analysis-a",
                "sample_ids": ["1"],
                "accepted": True,
                **extra,
            },
        ]

    def source(self):
        return SourceRef(
            "recording-a",
            hashlib.sha256(self.transcript["text"].encode()).hexdigest(),
            tuple(u["id"] for u in source_units(self.transcript)),
        )

    def test_known_voice_has_a_name_and_no_confirmation_question(self):
        units = self.units()
        decisions = resolve_speakers(
            units, self.matches(), self.people, policy=self.policy
        )
        self.assertEqual([d.display_name for d in decisions], ["兄", "兄"])
        self.assertEqual([d.state for d in decisions], ["matched", "matched"])
        self.assertEqual(person_questions(self.source(), decisions, units, {}), [])

    def test_close_second_voice_waits_for_confirmation_and_shows_several_quotes(self):
        units = self.units()
        decisions = resolve_speakers(
            units, self.matches(0.90), self.people, policy=self.policy
        )
        self.assertTrue(all(d.state == "candidate" for d in decisions))
        questions = person_questions(
            self.source(), decisions, units, {"people": self.people}
        )
        self.assertEqual(len(questions), 1)
        self.assertEqual(len(questions[0]["representatives"]), 2)
        self.assertEqual(
            tuple(questions[0]["source"]["source_ids"]), ("S000001", "S000002")
        )

    def test_adjacent_confirmed_utterances_keep_individually_confirmed_audio_ranges(
        self,
    ):
        transcript = {
            "text": "仕事の話です。次の話です。",
            "segments": [
                {"text": "仕事の話です。", "start": 1.0, "end": 5.0},
                {"text": "次の話です。", "start": 5.0, "end": 9.0},
            ],
        }
        units = self.units(
            transcript,
            {
                **self.analysis,
                "segments": [{"track_id": "a", "start": 1.0, "end": 9.0}],
            },
        )
        decisions = resolve_speakers(units, [], [], policy=self.policy)
        source = SourceRef(
            "recording-a",
            hashlib.sha256(transcript["text"].encode()).hexdigest(),
            tuple(u["id"] for u in units),
        )
        question = person_questions(source, decisions, units, {})[0]
        self.assertEqual(question["evidence"]["spans"], ((1.0, 5.0), (5.0, 9.0)))

    def test_unapproved_embedding_wrong_model_or_context_conflict_cannot_name_a_person(
        self,
    ):
        units = self.units()
        for kwargs in (
            {"sample_ids": []},
            {"model_id": "other"},
            {"contradiction": True},
        ):
            with self.subTest(kwargs=kwargs):
                decisions = resolve_speakers(
                    units, self.matches(**kwargs), self.people, policy=self.policy
                )
                self.assertTrue(all(d.person_id is None for d in decisions))

    def test_multiple_speakers_overlap_or_missing_timing_remain_unresolved(self):
        for segments in (
            [
                {"track_id": "a", "start": 1.0, "end": 5.0},
                {"track_id": "b", "start": 5.0, "end": 9.0},
            ],
            [{"track_id": "a", "start": 1.0, "end": 9.0, "overlap": True}],
        ):
            units = self.units(analysis={**self.analysis, "segments": segments})
            self.assertIsNone(units[0]["audio_evidence"])
        self.assertIsNone(
            self.units(transcript={"text": "時刻のない発言。"})[0]["audio_evidence"]
        )

    def test_identical_track_names_across_thirty_minute_chunks_are_not_the_same_track(
        self,
    ):
        transcript = {
            "text": "前半の発言。後半の発言。",
            "segments": [
                {"text": "前半の発言。", "start": 2.0, "end": 8.0},
                {"text": "後半の発言。", "start": 1802.0, "end": 1808.0},
            ],
        }
        analysis = {
            **self.analysis,
            "segments": [
                {"track_id": "A", "chunk_id": "first", "start": 1.0, "end": 9.0},
                {
                    "track_id": "A",
                    "chunk_id": "second",
                    "global_offset": 1800.0,
                    "start": 1.0,
                    "end": 9.0,
                },
            ],
        }
        units = self.units(transcript, analysis)
        self.assertNotEqual(
            units[0]["audio_evidence"].track_id, units[1]["audio_evidence"].track_id
        )

    def test_same_topics_in_two_recordings_do_not_merge_unconfirmed_people(self):
        self.assertIsNotNone(resolve_speakers, "speaker resolver is missing")
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        store = MemoryStore(db, scope="normal")
        ids = []
        for recording in ("one", "two"):
            store.index_recording(
                recording,
                "asr",
                [{"id": "S1", "text": "仕事を変えたい", "start": 0, "end": 7}],
            )
            ids.append(
                store.put_person_candidate(
                    SourceRef(recording, "asr", ("S1",)),
                    {"track_id": "A", "display_name": "会話の相手"},
                )
            )
        self.assertNotEqual(*ids)

    def test_a_mentioned_brother_does_not_become_a_participant(self):
        self.assertIsNotNone(PersonMemoryExtractor, "profile extraction is missing")
        transcript = {"text": "兄が言っていた。", "segments": []}

        def generate(data, **kwargs):
            return {
                "candidates": [
                    {
                        "name": "兄",
                        "kind": "participant",
                        "person_id": None,
                        "source_ids": ["S000001"],
                        "quote": "兄が言っていた。",
                        "facts": [],
                    }
                ]
            }

        result = PersonMemoryExtractor(generate).extract(
            transcript, (), {"scope": "normal", "recording_id": "r"}
        )
        self.assertEqual(result[0]["kind"], "mentioned")
        self.assertEqual(result[0]["state"], "candidate")

    def test_local_profiles_never_call_external_extraction(self):
        self.assertIsNotNone(PersonMemoryExtractor, "profile extraction is missing")

        def forbidden(*args, **kwargs):
            raise AssertionError("local data escaped")

        self.assertEqual(
            PersonMemoryExtractor(forbidden).extract(
                self.transcript, (), {"scope": "local"}
            ),
            [],
        )

    def test_different_unconfirmed_tracks_get_distinct_readable_names(self):
        analysis = {
            **self.analysis,
            "segments": [
                self.analysis["segments"][0],
                {**self.analysis["segments"][1], "track_id": "track-b"},
            ],
        }
        units = self.units(analysis=analysis)
        decisions = resolve_speakers(units, [], [], policy=self.policy)
        self.assertNotEqual(decisions[0].display_name, decisions[1].display_name)
        self.assertTrue(all("SPEAKER" not in d.display_name for d in decisions))

    def test_confirming_identity_keeps_both_old_and_new_company_candidates(self):
        self.assertIsNotNone(PersonMemoryExtractor, "profile extraction is missing")
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        store = MemoryStore(db, scope="normal")
        source = self.source()
        store.index_recording(
            source.recording_id, source.asr_hash, source_units(self.transcript)
        )
        pid = store.put_person_candidate(source, {"track_id": "A"})
        for company, when in (("旧会社", "2025-01"), ("新会社", "2026-10")):
            store.add_fact(
                pid,
                {
                    "attribute": "company",
                    "value": company,
                    "valid_from": when,
                    "source": dataclasses.asdict(source),
                    "state": "candidate",
                },
            )
        qid = store.freeze_question(
            {
                "key": "person",
                "kind": "person",
                "person_id": pid,
                "source": dataclasses.asdict(source),
                "conditions": {},
            }
        )
        store.accept_feedback(
            FeedbackSnapshot(qid, store.get_question(qid)["version"], "兄", apply=True)
        )
        self.assertEqual(len(store.people()[0]["facts"]), 2)
        self.assertEqual(store.people()[0]["identity_state"], "confirmed")
        self.assertEqual(store.people()[0]["voice_state"], "unregistered")

    def test_corrupt_runner_score_and_uncovered_audio_do_not_get_a_name(self):
        units = self.units()
        for matches in (self.matches(runner="invalid"), self.matches(end=4.0)):
            decisions = resolve_speakers(
                units, matches, self.people, policy=self.policy
            )
            self.assertTrue(all(d.person_id is None for d in decisions))

    def test_grounded_speaker_id_cannot_attach_a_mentioned_persons_facts(self):
        self.assertIsNotNone(PersonMemoryExtractor, "profile extraction is missing")
        from voice_minutes.memory_types import SpeakerDecision

        transcript = {"text": "兄は別の会社で働いている。"}

        def generate(data, **kwargs):
            return {
                "candidates": [
                    {
                        "name": "兄",
                        "kind": "participant",
                        "person_id": "owner",
                        "source_ids": ["S000001"],
                        "quote": transcript["text"],
                        "facts": [],
                    }
                ]
            }

        result = PersonMemoryExtractor(generate).extract(
            transcript,
            (SpeakerDecision("S000001", "owner", "緒方", "matched"),),
            {
                "scope": "normal",
                "recording_id": "r",
                "people": [{"id": "owner", "name": "緒方"}],
            },
        )
        self.assertIsNone(result[0]["person_id"])
        self.assertEqual(result[0]["kind"], "mentioned")
