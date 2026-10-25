"""Bounded JSON subprocess adapter. Audio and embeddings stay in private files."""

import hashlib
import json
import os
import re
from dataclasses import asdict
from pathlib import Path

from .memory_types import (
    AnalysisRef,
    AudioEvidence,
    SourceRef,
    Scope,
    VoicePolicy,
    check_scope,
)


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def confined(root: Path, path: Path) -> Path:
    root = root.absolute()
    path = path.absolute()
    if not path.is_relative_to(root):
        raise ValueError("path_outside_private_root")
    for part in (root, *path.relative_to(root).parents):
        candidate = part if part == root else root / part
        if candidate.is_symlink():
            raise ValueError("symlink_outside_private_root")
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("symlink_outside_private_root")
    return path


class MinutesBridge:
    def __init__(self, cfg):
        self.cfg = cfg
        self.data = cfg.data.absolute()

    def root(self, scope: Scope) -> Path:
        check_scope(scope)
        return confined(self.data, self.data / "memory" / scope)

    def _audio(self, audio: Path, recording_id: str) -> Path:
        path = confined(self.data / "audio", Path(audio))
        if (
            not re.fullmatch("[0-9a-f]{64}", recording_id)
            or file_hash(path) != recording_id
        ):
            raise ValueError("changed_audio_hash")
        return path

    def _request(self, scope, **payload):
        root = self.root(scope)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload.update(
            protocol=1,
            root=str(root),
            scope=scope,
            database=str(root / "voices.db"),
            config=str(self.data / "minutes-config.toml"),
            model=getattr(self.cfg, "minutes_diarization_model", "community-1"),
            ffmpeg=self.cfg.ffmpeg_bin,
            ffprobe=getattr(self.cfg, "ffprobe_bin", "ffprobe"),
        )
        from .integrations import run_private
        from .resource_policy import MemoryPolicy

        output = run_private(
            [self.cfg.minutes_bridge_bin],
            input=json.dumps(payload),
            env={**os.environ, "MINUTES_DATA_DIR": str(self.data / "minutes")},
            timeout=7200,
            memory_policy=MemoryPolicy.for_config(self.cfg)
            if payload.get("op") in ("analyze", "enroll")
            else None,
        )
        # Child diagnostics may include private paths. Never copy them to normal logs.
        reply = json.loads(output)
        if not isinstance(reply, dict) or not reply.get("ok"):
            raise ValueError(reply.get("error", "invalid_bridge_response"))
        return reply

    def analyze(self, audio: Path, *, recording_id: str, scope: Scope) -> AnalysisRef:
        # Validate before creating even an empty memory directory.
        self.root(scope)
        audio = self._audio(audio, recording_id)
        reply = self._request(
            scope, op="analyze", audio=str(audio), audio_hash=recording_id
        )
        path = confined(self.root(scope), self.root(scope) / reply["relative_path"])
        if file_hash(path) != reply["analysis_hash"]:
            raise ValueError("changed_analysis_hash")
        return AnalysisRef(
            recording_id,
            reply["analysis_hash"],
            reply["model_id"],
            reply["relative_path"],
        )

    def load_analysis(self, ref: AnalysisRef, *, scope: Scope) -> dict:
        path = confined(self.root(scope), self.root(scope) / ref.relative_path)
        if file_hash(path) != ref.analysis_hash:
            raise ValueError("changed_analysis_hash")
        value = json.loads(path.read_text())
        if value["audio_hash"] != ref.recording_id or value["model_id"] != ref.model_id:
            raise ValueError("analysis_model_or_recording_mismatch")
        return value

    def enroll(
        self,
        person_id: str,
        name: str,
        source: SourceRef,
        evidence: AudioEvidence,
        *,
        feedback_id: str,
        scope: Scope,
    ) -> dict:
        value = self.load_analysis(evidence.analysis, scope=scope)
        if source.recording_id != evidence.analysis.recording_id:
            raise ValueError("source_recording_mismatch")
        self._audio(Path(value["audio"]), source.recording_id)
        transcript = json.loads(
            (self.data / "transcripts" / (source.recording_id + ".json")).read_text()
        )
        if hashlib.sha256(transcript["text"].encode()).hexdigest() != source.asr_hash:
            raise ValueError("changed_asr_hash")
        from .records import source_units

        units = {u["id"]: u for u in source_units(transcript)}
        selected = [units[s] for s in source.source_ids]
        if not selected or any(
            not any(
                u["time_start"] is not None
                and u["time_start"] <= start < end <= u["time_end"]
                for u in selected
            )
            for start, end in evidence.spans
        ):
            raise ValueError("unconfirmed_audio_span")
        return self._request(
            scope,
            op="enroll",
            person_id=person_id,
            name=name,
            source=asdict(source),
            evidence=asdict(evidence),
            feedback_id=feedback_id,
        )

    def revoke_enrollment(self, source, evidence, *, feedback_id, scope):
        # Recompute the native idempotency key from the immutable request, without
        # reading source audio/ASR or loading models after an interrupted insertion.
        return self._request(
            scope,
            op="revoke_enrollment",
            source=asdict(source),
            evidence=asdict(evidence),
            feedback_id=feedback_id,
        )

    def matches(
        self, analysis: AnalysisRef, *, policy: VoicePolicy, scope: Scope
    ) -> list[dict]:
        self.load_analysis(analysis, scope=scope)
        return self._request(
            scope, op="matches", analysis=asdict(analysis), policy=asdict(policy)
        )["matches"]

    def revoke(self, sample_id: str, *, scope: Scope) -> dict:
        if not str(sample_id).isdecimal():
            raise ValueError("invalid_voice_sample_id")
        return self._request(scope, op="revoke", sample_id=int(sample_id))
