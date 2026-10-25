"""Evidence references shared by memory, generation and revision workers.

No acoustic feature vectors belong in these public-to-the-generator values.
"""

from dataclasses import dataclass
from typing import Literal

Scope = Literal["normal", "local"]


def check_scope(scope: Scope) -> Scope:
    if scope not in ("normal", "local"):
        raise ValueError("invalid_memory_scope")
    return scope


@dataclass(frozen=True)
class SourceRef:
    recording_id: str
    asr_hash: str
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class AnalysisRef:
    recording_id: str
    analysis_hash: str
    model_id: str
    relative_path: str


@dataclass(frozen=True)
class AudioEvidence:
    analysis: AnalysisRef
    track_id: str
    spans: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class SpeakerDecision:
    source_id: str
    person_id: str | None
    display_name: str
    state: Literal["confirmed", "matched", "candidate", "unresolved"]
    evidence_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class TextCorrection:
    source_id: str
    start: int
    end: int
    before: str
    after: str
    rule_id: str


@dataclass(frozen=True)
class Enrichment:
    source_hash: str
    speakers: tuple[SpeakerDecision, ...] = ()
    corrections: tuple[TextCorrection, ...] = ()
    knowledge_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class FeedbackSnapshot:
    question_id: str
    question_version: str
    answer: str
    target: Literal["current_future", "current", "matching_past"] = "current_future"
    apply: bool = False
    person_id: str | None = None
    new_person: bool = False


@dataclass(frozen=True)
class RevisionRequest:
    recording_id: str
    revision_id: str
    reason: str
    from_stage: Literal["display", "attribution", "correction", "diarization", "asr"]
    dependency_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class VoicePolicy:
    threshold: float
    min_margin: float
    version: str

    def __post_init__(self):
        if not (
            0 <= self.threshold <= 1 and 0 <= self.min_margin <= 2 and self.version
        ):
            raise ValueError("invalid_voice_policy")
