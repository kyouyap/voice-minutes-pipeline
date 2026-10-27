"""旧成果物の公開識別子と再開を検証する。"""

import copy
import json

from tests.voice_minutes.components.test_minutes_rendering import publication
from tests.voice_minutes.services.test_pipeline import summary
from tests.voice_minutes.components.test_records import record_fixture
from voice_minutes.models.minutes import ArtifactRef


def legacy_publication(tmp_path, monkeypatch, *, version=2):
    """旧JSONと対応する元textを保存する。"""
    component, recording, _, fake = publication(tmp_path, monkeypatch)
    value = record_fixture() if version == 2 else summary()
    path = component.settings.data / "summaries/job.json"
    path.parent.mkdir()
    path.write_text(json.dumps(value))
    if version == 2:
        transcript = component.settings.data / "transcripts/job.json"
        transcript.parent.mkdir()
        transcript.write_text(
            json.dumps({"text": "".join(u["text"] for u in value["sources"])})
        )
    return (
        component,
        recording,
        ArtifactRef("job", path, "legacy_record" if version == 2 else "legacy_summary"),
        fake,
        value,
    )


def test_legacy_manifest_keeps_original_fingerprint(tmp_path, monkeypatch):
    """Given 旧v2manifest、When 新Component再開、Then 元日時と操作識別子を維持する。"""
    from dataclasses import replace
    from tests.voice_minutes.components.test_publishing import NotionClient

    component, recording, artifact, fake, value = legacy_publication(
        tmp_path, monkeypatch
    )
    original_date = "2026-10-24T09:00:00Z"
    old_client = NotionClient(component.settings, "synthetic", fake)
    old_client.publish("job", original_date, value)
    path = component.settings.data / "summaries/job.publish.json"
    original_manifest = json.loads(path.read_text())
    # BASEの旧JSON・元日時文字列・data sourceに対する固定期待値。
    assert (
        original_manifest["fingerprint"]
        == "c0d607a89b5b6bcf8ed2f41e1c50aff35ab1e1f7e7d12f4d66614c680baaf4cc"
    )
    recording = replace(recording, recorded_at_text=original_date)
    assert component.publish(recording, artifact, resume=True).status == "complete"
    actual_manifest = json.loads(path.read_text())
    assert actual_manifest["fingerprint"] == original_manifest["fingerprint"]
    assert actual_manifest["operations"] == original_manifest["operations"]
    assert fake.pages[0]["properties"]["録音日時"] == {"date": {"start": "2026-10-24"}}


def test_v1_existing_page_is_verified_before_completion(tmp_path, monkeypatch):
    """Given 旧v1既存page、When 未完了から再開、Then 旧表示を照合する。"""
    from tests.voice_minutes.components.test_publishing import NotionClient

    component, recording, artifact, fake, value = legacy_publication(
        tmp_path, monkeypatch, version=1
    )
    NotionClient(component.settings, "synthetic", fake).create(
        "job", recording.recorded_at.isoformat(), value
    )
    assert component.publish(recording, artifact, resume=True).status == "complete"
    node = fake.blocks[fake.children["page-1"][1]]
    node[node["type"]]["rich_text"][0]["text"]["content"] = "手動編集"
    assert component.publish(recording, artifact, resume=True).status == "blocked"
    assert len(fake.pages) == 1


def test_v1_missing_uncertain_page_is_not_recreated(tmp_path, monkeypatch):
    """Given 旧v1送信不明、When pageが見つからない、Then 再作成しない。"""
    component, recording, artifact, fake, _ = legacy_publication(
        tmp_path, monkeypatch, version=1
    )
    assert component.publish(recording, artifact, resume=True).status == "reconcile"
    assert len(fake.pages) == 0


def test_legacy_source_mismatch_blocks_before_remote_io(tmp_path, monkeypatch):
    """Given 旧原文の不一致、When 公開、Then 再生成や送信をしない。"""
    component, recording, artifact, fake, _ = legacy_publication(tmp_path, monkeypatch)
    (component.settings.data / "transcripts/job.json").write_text('{"text":"変更"}')
    assert component.publish(recording, artifact).status == "blocked"
    assert fake.requests == []


def test_existing_native_manifest_uses_frozen_plan_after_renderer_changes(
    tmp_path, monkeypatch
):
    """Given 保存済み計画、When 表示規則変更後に再開、Then 予定本文を再生成しない。"""
    component, recording, artifact, fake = publication(tmp_path, monkeypatch)
    fake.fail_after_append = True
    assert component.publish(recording, artifact).status == "reconcile"
    path = component.settings.data / "summaries/job.publish.json"
    before = copy.deepcopy(json.loads(path.read_text()))
    monkeypatch.setattr(
        "voice_minutes.components.notion_publishing.render_minutes",
        lambda *a: (_ for _ in ()).throw(AssertionError("must not render")),
    )
    assert component.publish(recording, artifact, resume=True).status == "complete"
    after = json.loads(path.read_text())
    assert after["fingerprint"] == before["fingerprint"]
    assert [op["blocks"] for op in after["operations"]] == [
        op["blocks"] for op in before["operations"]
    ]


def test_v1_unexpected_child_is_not_accepted_as_complete(tmp_path, monkeypatch):
    """Given 旧pageに予定外の子block、When 再開照合、Then 完了へ進めない。"""
    from tests.voice_minutes.components.test_publishing import NotionClient
    from voice_minutes.components.legacy_records import block

    component, recording, artifact, fake, value = legacy_publication(
        tmp_path, monkeypatch, version=1
    )
    NotionClient(component.settings, "synthetic", fake).create(
        "job", recording.recorded_at.isoformat(), value
    )
    fake.add(fake.children["page-1"][1], [block("paragraph", "予定外の子")])
    assert component.publish(recording, artifact, resume=True).status == "blocked"


def test_invalid_legacy_summary_returns_safe_blocked_result(tmp_path, monkeypatch):
    """Given 必須項目不足の旧v1、When 再開、Then 本文を含まない結果で保留する。"""
    component, recording, artifact, fake, _ = legacy_publication(
        tmp_path, monkeypatch, version=1
    )
    artifact.path.write_text(json.dumps({"title": "synthetic-private-title"}))
    result = component.publish(recording, artifact, resume=True)
    assert result.status == "blocked"
    assert result.error_code == "legacy_invalid_summary"
    assert "synthetic-private-title" not in repr(result)
    assert fake.requests == []
