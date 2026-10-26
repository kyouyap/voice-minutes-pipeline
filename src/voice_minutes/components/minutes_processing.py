"""Minutes生成依頼と保存済み成果物の再利用。"""

from __future__ import annotations

import re

from markdown_it import MarkdownIt

from ..clients.files import read_cached_json, save_json
from ..clients.minutes import MinutesClient
from ..clients.processes import cancel_active_child
from ..models.job import GenerationPending
from ..models.minutes import ArtifactRef
from ..models.recording import Recording
from ..models.settings import ConfigValues

SPEAKER_WARNINGS = {
    ("diarize", "engine_unresolved"),
    ("diarize", "engine_failed"),
    ("diarize", "system_stem_only_failed"),
    ("diarize", "worker_busy"),
    ("diarize", "worker_timed_out"),
    ("diarize", "worker_panicked"),
    ("diarize", "capability_rejected"),
    ("attribution", "diarization_collapsed"),
}


class MinutesProcessing:
    """完成したnative JSONを保存し、その参照だけを公開工程へ返す。"""

    def __init__(self, settings: ConfigValues):
        """確定済み設定で操作に必要なClientを準備する。"""
        self.settings = settings
        self.client = MinutesClient(settings)

    def cancel(self) -> None:
        """所有する生成プロセスを終了する。"""
        cancel_active_child()

    def process(self, recording: Recording) -> ArtifactRef:
        """保存済み成果物を再利用し、未生成なら生成・完成確認・保存する。

        Args:
            recording: 原音参照と録音情報。

        Returns:
            atomic保存済みnative JSONの参照。

        Raises:
            GenerationPending: 必要な本文や処理状態が未完成の場合。
        """
        path = (
            self.settings.data
            / "minutes_artifacts"
            / f"{recording.job_id}.minutes.json"
        )
        value = read_cached_json(path)
        if value is None:
            meeting = self.client.process(recording.audio_path)
            value = self.client.get(meeting)
            validate_minutes(value)
            save_json(path, value)
        else:
            validate_minutes(value)
        return ArtifactRef(recording.job_id, path, "minutes")


def validate_minutes(value: dict[str, object]) -> None:
    """native状態・必要節・元ラベルの整合を確認し、未完成なら保留する。"""
    frontmatter = value.get("frontmatter")
    body = value.get("body")
    if not isinstance(frontmatter, dict) or not isinstance(body, str):
        raise GenerationPending("minutes_invalid_artifact", delay=300)
    if (
        any(
            not isinstance(frontmatter.get(key), str) or not frontmatter[key].strip()
            for key in ("title", "type", "date", "duration")
        )
        or frontmatter["type"] != "meeting"
    ):
        raise GenerationPending("minutes_incomplete_metadata", delay=300)
    status = frontmatter.get("status")
    warnings = frontmatter.get("processing_warnings", [])
    source = frontmatter.get("source")
    if (
        not isinstance(status, str)
        or status not in {"complete", "degraded"}
        or not isinstance(source, str)
        or not source.strip()
        or not isinstance(warnings, list)
    ):
        raise GenerationPending("minutes_incomplete", delay=300)
    if status == "degraded" and not warnings:
        raise GenerationPending("minutes_incomplete", delay=300)
    for warning in warnings:
        if (
            not isinstance(warning, dict)
            or not isinstance(warning.get("step"), str)
            or not isinstance(warning.get("reason"), str)
            or (warning["step"], warning["reason"]) not in SPEAKER_WARNINGS
        ):
            raise GenerationPending("minutes_processing_warning", delay=300)
    sections: dict[str, str] = {}
    tokens = MarkdownIt().parse(body)
    headings = [
        (token, tokens[index + 1])
        for index, token in enumerate(tokens[:-1])
        if token.type == "heading_open" and token.tag == "h2"
    ]
    lines = body.splitlines(keepends=True)
    for index, (heading, inline) in enumerate(headings):
        name = inline.content
        if name in sections:
            raise GenerationPending("minutes_duplicate_section", delay=300)
        start = heading.map[1] if heading.map else 0
        next_heading = headings[index + 1][0] if index + 1 < len(headings) else None
        end = (
            next_heading.map[0]
            if next_heading is not None and next_heading.map
            else len(lines)
        )
        sections[name] = "".join(lines[start:end]).strip()
    if any(
        not sections.get(name)
        for name in ("Summary", "Edited Transcript", "Transcript")
    ):
        raise GenerationPending("minutes_missing_section", delay=300)
    original_labels = set(
        re.findall(r"(?m)^\[([^\s\]]+)\s+[^\]]+\]", sections["Transcript"])
    )
    speaker_map = frontmatter.get("speaker_map", [])
    if not isinstance(speaker_map, list):
        raise GenerationPending("minutes_invalid_speaker_map", delay=300)
    mapped_labels: set[str] = set()
    for attribution in speaker_map:
        if not isinstance(attribution, dict) or not isinstance(
            attribution.get("speaker_label"), str
        ):
            raise GenerationPending("minutes_invalid_speaker_map", delay=300)
        label = attribution["speaker_label"]
        if not label or label in mapped_labels:
            raise GenerationPending("minutes_invalid_speaker_map", delay=300)
        mapped_labels.add(label)
        original_labels.add(label)
    edited_labels = re.findall(r"(?m)^\s*- ([^:\n]+):", sections["Edited Transcript"])
    if not edited_labels or any(
        label not in original_labels and label != "話者不明" for label in edited_labels
    ):
        raise GenerationPending("minutes_speaker_label_mismatch", delay=300)
