"""保存済みnative成果物の生成完了判定を検証する。"""

import json
from datetime import datetime, timezone

import pytest

from tests.voice_minutes.clients.test_minutes_client import native_minutes, prepare_client


def process_component(tmp_path, monkeypatch, value=None):
    """架空CLIを使う実Componentと録音を用意する。"""
    from voice_minutes.components.minutes_processing import MinutesProcessing
    from voice_minutes.models.recording import Recording

    _, cfg, calls, _, snapshot = prepare_client(tmp_path, monkeypatch)
    if value is not None:
        snapshot.write_text(json.dumps(value))
    recording = Recording("a" * 64, tmp_path / "audio.wav", datetime.now(timezone.utc))
    return MinutesProcessing(cfg), recording, calls


def test_saved_minutes_artifact_is_reused(tmp_path, monkeypatch):
    """Given 保存済み成果物、When 同録音を再実行、Then 再生成しない。"""
    component, recording, calls = process_component(tmp_path, monkeypatch)
    first_ref = component.process(recording)
    second_ref = component.process(recording)
    process_calls = sum(
        json.loads(line)["args"][0] == "process"
        for line in calls.read_text().splitlines()
    )
    assert process_calls == 1
    assert second_ref == first_ref
    assert first_ref.path.name == recording.job_id + ".minutes.json"
    assert json.loads(first_ref.path.read_text()) == native_minutes()
    assert first_ref.path.stat().st_mode & 0o077 == 0


def test_speaker_warning_does_not_block_publication(tmp_path, monkeypatch):
    """Given 話者分離だけ失敗、When 完成判定、Then 匿名で公開可能。"""
    value = native_minutes()
    value["frontmatter"].update(
        status="degraded",
        processing_warnings=[
            {
                "step": "attribution",
                "reason": "diarization_collapsed",
                "message": "synthetic private detail",
            }
        ],
    )
    component, recording, _ = process_component(tmp_path, monkeypatch, value)
    artifact = component.process(recording)
    assert artifact.kind == "minutes"
    assert (
        json.loads(artifact.path.read_text())["frontmatter"]["processing_warnings"]
        == value["frontmatter"]["processing_warnings"]
    )


@pytest.mark.parametrize(
    "change",
    [
        "summary",
        "edited",
        "duplicate",
        "status",
        "warning",
        "complete-warning",
        "source-type",
        "labels",
        "malformed",
    ],
)
def test_successful_process_with_incomplete_summary_is_pending(
    tmp_path, monkeypatch, change
):
    """Given process成功でも未完成、When 完成判定、Then 保留する。"""
    from voice_minutes.models.job import GenerationPending

    value = native_minutes()
    if change == "summary":
        value["body"] = value["body"].replace("## Summary", "## Missing")
    if change == "edited":
        value["body"] = value["body"].replace("## Edited Transcript", "## Missing")
    if change == "duplicate":
        value["body"] += "\n## Summary\n重複\n"
    if change == "status":
        value["frontmatter"]["status"] = "transcript-only"
    if change in {"warning", "complete-warning"}:
        value["frontmatter"].update(
            status="complete" if change == "complete-warning" else "degraded",
            processing_warnings=[
                {"step": "summarize", "reason": "summary_coverage_incomplete"}
            ],
        )
    if change == "source-type":
        value["frontmatter"]["source"] = []
    if change == "labels":
        value["body"] = value["body"].replace("- SPEAKER_00", "- SPEAKER_99")
    if change == "malformed":
        value = {"frontmatter": []}
    component, recording, _ = process_component(tmp_path, monkeypatch, value)
    with pytest.raises(GenerationPending):
        component.process(recording)


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", []),
        ("processing_warnings", [{"step": [], "reason": "x"}]),
        (
            "speaker_map",
            [{"speaker_label": "SPEAKER_00"}, {"speaker_label": "SPEAKER_00"}],
        ),
    ],
)
def test_malformed_native_fields_are_pending(tmp_path, monkeypatch, field, value):
    """Given native項目の型や対応表が不正、When 完成判定、Then 安全に保留する。"""
    from voice_minutes.models.job import GenerationPending

    native = native_minutes()
    native["frontmatter"][field] = value
    component, recording, _ = process_component(tmp_path, monkeypatch, native)
    with pytest.raises(GenerationPending):
        component.process(recording)


@pytest.mark.parametrize(
    "warning",
    [
        {"step": "diarize", "reason": reason}
        for reason in (
            "engine_unresolved",
            "engine_failed",
            "system_stem_only_failed",
            "worker_busy",
            "worker_timed_out",
            "worker_panicked",
            "capability_rejected",
        )
    ],
)
def test_known_diarization_warnings_allow_anonymous_publication(
    tmp_path, monkeypatch, warning
):
    """Given 許可済み話者警告、When 本文完成、Then 元ラベルを保って保存する。"""
    value = native_minutes()
    value["frontmatter"].update(status="degraded", processing_warnings=[warning])
    component, recording, _ = process_component(tmp_path, monkeypatch, value)
    artifact = component.process(recording)
    assert artifact.kind == "minutes"
    assert json.loads(artifact.path.read_text())["body"] == value["body"]


def test_partial_speaker_map_does_not_reject_unmapped_raw_label(tmp_path, monkeypatch):
    """Given 一部だけ名前対応、When 元ラベル確認、Then 匿名話者も許可する。"""
    value = native_minutes()
    value["frontmatter"]["speaker_map"] = [
        {
            "speaker_label": "SPEAKER_01",
            "name": "架空の人",
            "confidence": "high",
            "source": "llm",
        }
    ]
    component, recording, _ = process_component(tmp_path, monkeypatch, value)
    assert component.process(recording).kind == "minutes"


@pytest.mark.parametrize("field", ["title", "type", "date", "duration"])
def test_incomplete_native_metadata_is_pending(tmp_path, monkeypatch, field):
    """Given 必須のnative基本情報欠落、When 完成判定、Then 公開を保留する。"""
    from voice_minutes.models.job import GenerationPending

    value = native_minutes()
    value["frontmatter"].pop(field)
    component, recording, _ = process_component(tmp_path, monkeypatch, value)
    with pytest.raises(GenerationPending):
        component.process(recording)


@pytest.mark.parametrize("source", [None, "voice-memos", ""])
def test_optional_capture_source_is_preserved(tmp_path, monkeypatch, source):
    """Given 任意のcapture由来 / When processと保存 / Then 元の任意値を変更しない。"""
    value = native_minutes()
    if source is not None:
        value["frontmatter"]["source"] = source
    component, recording, _ = process_component(tmp_path, monkeypatch, value)
    artifact = component.process(recording)
    assert json.loads(artifact.path.read_text()) == value
