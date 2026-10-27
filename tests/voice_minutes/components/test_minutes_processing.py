"""保存済みnative成果物の生成完了判定を検証する。"""

import json
from datetime import datetime, timezone

import pytest

from tests.voice_minutes.clients.test_minutes_client import (
    native_minutes,
    prepare_client,
)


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


def whole_named_minutes():
    """確認情報と異なる呼び名を持つ架空の新形式成果物を返す。"""
    value = native_minutes()
    value["frontmatter"]["meeting_record"] = {
        "format": "whole-named-v1",
        "speakers": ["架空担当", "同僚"],
    }
    value["body"] = """## Summary
内部の概要。
## Key Points
- 内部の要点。
## Decisions
- 延期する。
## Action Items
- [ ] 架空担当: 試験する（期限: 未定）
## Open Questions
- 内部の未決。
## Commitments
- 内部の実施表明。
## Edited Transcript
### 公開日
- **架空担当**: 延期しましょう。
  - **同僚:** 了解です。
    - 架空担当: 試験します。
## Transcript
[SPEAKER_00 00:00] 非公開の原文。
"""
    return value


def test_whole_named_artifact_is_saved_without_promoting_names(tmp_path, monkeypatch):
    """Given 新形式の名前 / When 受入と再利用 / Then native値を変更せずCLIを再実行しない。"""
    value = whole_named_minutes()
    component, recording, calls = process_component(tmp_path, monkeypatch, value)
    first = component.process(recording)
    count = len(calls.read_text().splitlines())
    assert component.process(recording) == first
    assert len(calls.read_text().splitlines()) == count
    assert json.loads(first.path.read_text()) == value
    assert "attendees" not in value["frontmatter"]
    assert value["frontmatter"]["speaker_map"] == []


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {},
        {"format": "future", "speakers": ["架空担当"]},
        {"format": "whole-named-v1", "speakers": []},
        {"format": "whole-named-v1", "speakers": ["架空担当", "架空担当"]},
        {"format": "whole-named-v1", "speakers": [""]},
        {"format": "whole-named-v1", "speakers": [3]},
        {"format": "whole-named-v1", "speakers": ["**架空担当**"]},
    ],
)
def test_whole_named_invalid_metadata_is_pending(metadata):
    """Given 不正・未知の形式 / When 完成検査 / Then 旧形式へ戻さず保留する。"""
    from voice_minutes.models.job import GenerationPending
    from voice_minutes.models.minutes_validation import validate_minutes

    value = native_minutes()
    value["frontmatter"]["meeting_record"] = metadata
    with pytest.raises(GenerationPending):
        validate_minutes(value)


@pytest.mark.parametrize(
    "edited",
    [
        "- **未宣言**: 発言です。",
        "話者なしの本文。",
        "- 名前のない発言。",
        "```\n- 架空担当: code内の偽発言\n```",
        "- **架空担当**:",
        "- **架空担当**: 発言\n\n  話者なしの継続段落。",
        "- **架空担当**: 発言\n  - 同僚: 応答\n    - 架空担当: 再応答\n      - 同僚: 深すぎる。",
    ],
)
def test_whole_named_every_utterance_requires_declared_speaker(edited):
    """Given 未宣言・無話者・構造違反 / When 検査 / Then 欠落成功を拒否する。"""
    from voice_minutes.models.job import GenerationPending
    from voice_minutes.models.minutes_validation import validate_minutes

    value = whole_named_minutes()
    value["body"] = value["body"].split("## Edited Transcript")[0] + (
        "## Edited Transcript\n"
        + edited
        + "\n## Transcript\n[SPEAKER_00 00:00] 原文。\n"
    )
    with pytest.raises(GenerationPending):
        validate_minutes(value)


@pytest.mark.parametrize("owner", ["未宣言", "担当者"])
def test_whole_named_undeclared_todo_owner_is_pending(owner):
    """Given 未宣言の担当名 / When TODO検査 / Then 固定語を担当として許可しない。"""
    from voice_minutes.models.job import GenerationPending
    from voice_minutes.models.minutes_validation import validate_minutes

    value = whole_named_minutes()
    value["body"] = value["body"].replace("架空担当: 試験する", owner + ": 試験する")
    with pytest.raises(GenerationPending):
        validate_minutes(value)


def test_whole_named_undecided_todo_owner_is_accepted():
    """Given 担当未定の引受け / When 完成検査 / Then 未定を人物一覧へ追加せず受け入れる。"""
    from voice_minutes.models.minutes_validation import validate_minutes

    value = whole_named_minutes()
    value["body"] = value["body"].replace("架空担当: 試験する", "未定: 試験する")
    validate_minutes(value)
    assert value["frontmatter"]["meeting_record"]["speakers"] == ["架空担当", "同僚"]
