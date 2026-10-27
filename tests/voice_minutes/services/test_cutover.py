"""切替時の送信境界と予定保存を確認する。"""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from voice_minutes.models.job import Retryable
from voice_minutes.models.recording import Recording
from voice_minutes.models.minutes import ArtifactRef
from voice_minutes.models.publication import PublishResult
from voice_minutes.models.settings import ConfigValues


def pipeline_fixture(tmp_path, stage="queued", visibility="normal", cloud=True):
    """Given 架空ジョブ / When Serviceを準備 / Then 外部送信を代替する。"""
    from voice_minutes.services.recording_pipeline import RecordingPipeline
    from voice_minutes.models.job import Job

    cfg = ConfigValues(
        tmp_path / "inbox", tmp_path / "data", tmp_path / "logs", cloud_enabled=cloud
    )
    recording = Recording("sample", Path("sample.wav"), datetime.now(timezone.utc))
    job = Job(
        "sample", "sample.wav", recording.recorded_at.isoformat(), visibility, stage
    )
    pipeline = RecordingPipeline(cfg)
    pipeline.intake = Mock()
    pipeline.intake.scan.return_value = []
    pipeline.tracking = Mock()
    pipeline.tracking.list_ready.return_value = [job]
    pipeline.tracking.is_private.return_value = visibility == "local"
    pipeline.tracking.cooldown.return_value = 0
    pipeline.processing = Mock()
    pipeline.publishing = Mock()
    pipeline.publishing.saved_artifact.return_value = ArtifactRef(
        "sample", Path("saved.json"), "legacy_summary"
    )
    pipeline.publishing.publish.return_value = PublishResult("complete", "page", "url")
    return pipeline, job


@pytest.mark.parametrize("stage", ["queued", "transcribed", "summarized", "publishing"])
def test_pending_legacy_artifact_resumes_without_minutes_process(tmp_path, stage):
    """Given 保存成果物 / When 再開 / Then stageに関係なく再生成しない。"""
    p, job = pipeline_fixture(tmp_path, stage)
    p.run_once(100)
    minutes_process_calls = p.processing.process.call_count
    assert minutes_process_calls == 0
    assert job.stage == "done"
    assert p.publishing.publish.call_args.kwargs["resume"] == (stage == "publishing")


def test_completed_job_preserves_existing_notion_page(tmp_path):
    """Given 完了ジョブ / When 再走査 / Then Notionへ書き込まない。"""
    p, _ = pipeline_fixture(tmp_path, "done")
    p.run_once(100)
    notion_write_calls = p.publishing.publish.call_count
    assert notion_write_calls == 0


@pytest.mark.parametrize(
    "stage,visibility,cloud",
    [
        ("queued", "local", True),
        ("local_done", "normal", True),
        ("queued", "normal", False),
    ],
)
def test_legacy_local_job_never_enters_cloud_or_notion(
    tmp_path, stage, visibility, cloud
):
    """Given 旧非公開または全体停止 / When 実行 / Then 送信しない。"""
    p, _ = pipeline_fixture(tmp_path, stage, visibility, cloud)
    p.run_once(100)
    codex_calls, notion_write_calls = (
        p.processing.process.call_count,
        p.publishing.publish.call_count,
    )
    assert (codex_calls, notion_write_calls) == (0, 0)


def test_publishing_without_artifact_never_regenerates(tmp_path):
    """Given 投稿途中の成果物欠損 / When 再開 / Then 保留する。"""
    p, job = pipeline_fixture(tmp_path, "publishing")
    p.publishing.saved_artifact.return_value = None
    p.run_once(100)
    assert job.stage == "publishing"
    assert p.processing.process.call_count == p.publishing.publish.call_count == 0
    assert job.next_attempt >= 400


def test_resource_wait_preserves_attempts_from_stop_time(tmp_path):
    """Given 長い処理中の資源停止 / When 待機 / Then 停止時から300秒待つ。"""
    p, job = pipeline_fixture(tmp_path)
    p.publishing.saved_artifact.return_value = None
    job.attempts = 4
    p.processing.process.side_effect = Retryable("resource_memory_pressure", 300)
    with patch(
        "voice_minutes.services.recording_pipeline.time.time", return_value=1000
    ):
        p.run_once(100)
    assert job.attempts == 4
    assert job.next_attempt >= 1300


def test_publication_retry_after_reaches_job_schedule(tmp_path):
    """Given 429待ち / When 公開結果を保存 / Then 秒数を予定へ伝える。"""
    p, job = pipeline_fixture(tmp_path)
    p.publishing.publish.return_value = PublishResult(
        "waiting", error_code="notion_rate_limit", retry_after_seconds=900
    )
    p.run_once(100)
    assert job.next_attempt >= 1000
    assert job.stage == "summarized"


def test_private_intent_protects_publishing_job(tmp_path):
    """Given 投稿途中でも旧非公開意図 / When 再開 / Then 全送信を禁止する。"""
    p, job = pipeline_fixture(tmp_path, "publishing")
    p.tracking.is_private.return_value = True
    p.run_once(100)
    assert p.processing.process.call_count == p.publishing.publish.call_count == 0
    assert job.stage == "publishing"


def test_publication_intent_is_saved_before_external_call(tmp_path):
    """Given 生成済み / When 公開 / Then 全体状態を先に保存する。"""
    p, job = pipeline_fixture(tmp_path)
    events = []
    p.tracking.save.side_effect = lambda value: events.append(value.stage)
    p.publishing.publish.side_effect = lambda *args, **kwargs: (
        events.append("remote"),
        PublishResult("complete"),
    )[1]
    p.run_once(100)
    assert events == ["summarized", "publishing", "remote", "done"]


def test_worker_cancellation_prevents_later_jobs(tmp_path):
    """Given 停止済みworker / When 次回走査 / Then 新処理を開始しない。"""
    p, _ = pipeline_fixture(tmp_path)
    p.cancel()
    p.run_once(100)
    p.intake.scan.assert_not_called()


def test_recording_registration_closes_sqlite_on_failure(tmp_path):
    """Given 登録失敗 / When Component終了 / Then 接続を閉じる。"""
    from voice_minutes.components.job_tracking import JobTracking

    cfg = ConfigValues(tmp_path, tmp_path, tmp_path)
    recording = Recording("sample", Path("sample.wav"), datetime.now(timezone.utc))
    with patch("voice_minutes.components.job_tracking.State") as state_type:
        state = state_type.return_value
        state.register.side_effect = RuntimeError("synthetic")
        with pytest.raises(RuntimeError):
            JobTracking(cfg).register(recording)
        state.close.assert_called_once_with()


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("stage", ["queued", "transcribed", "summarized", "publishing"])
def test_saved_legacy_sqlite_job_uses_original_artifact(
    tmp_path, monkeypatch, version, stage
):
    """Given SQLiteと旧v1/v2成果物 / When 切替 / Then 元の成果物だけで完了する。"""
    from tests.voice_minutes.components.test_legacy_publication import legacy_publication
    from voice_minutes.clients.sqlite import State
    from voice_minutes.services.recording_pipeline import RecordingPipeline

    component, recording, artifact, fake, _ = legacy_publication(
        tmp_path, monkeypatch, version=version
    )
    cfg = component.settings
    cfg.cloud_enabled = True
    original = artifact.path.read_bytes()
    if stage == "publishing":
        assert component.publish(recording, artifact).status == "complete"
    state = State(cfg.data / "state.sqlite3")
    state.register(recording.job_id, "job.wav", recording.recorded_at.isoformat())
    state.update(recording.job_id, stage=stage)
    state.close()
    p = RecordingPipeline(cfg)
    p.publishing = component
    p.processing = Mock()
    p.run_once(100)
    state = State(cfg.data / "state.sqlite3")
    try:
        assert state.rows()[0]["stage"] == "done"
    finally:
        state.close()
    assert p.processing.process.call_count == 0
    assert artifact.path.read_bytes() == original
    assert len(fake.pages) == 1


def test_competing_artifacts_require_matching_manifest(tmp_path, monkeypatch):
    """Given 両形式の保存成果物 / When 選択 / Then manifest対応が必要になる。"""
    import json
    from tests.voice_minutes.components.test_legacy_publication import legacy_publication
    from tests.voice_minutes.clients.test_minutes_client import native_minutes
    from voice_minutes.models.job import Uncertain

    component, recording, legacy, _, _ = legacy_publication(tmp_path, monkeypatch)
    native = component.settings.data / "minutes_artifacts/job.minutes.json"
    native.parent.mkdir()
    native.write_text(json.dumps(native_minutes()))
    with pytest.raises(Uncertain, match="notion_artifact_ambiguous"):
        component.saved_artifact(recording)
    assert component.publish(recording, legacy).status == "complete"
    assert component.saved_artifact(recording) == legacy


def test_stop_after_publication_reconciles_persisted_checkpoint(tmp_path, monkeypatch):
    """Given 公開完了直後の停止 / When worker再起動 / Then 再送せず照合する。"""
    from tests.voice_minutes.components.test_legacy_publication import legacy_publication
    from voice_minutes.clients.sqlite import State
    from voice_minutes.services.recording_pipeline import RecordingPipeline

    component, recording, _, fake, _ = legacy_publication(tmp_path, monkeypatch)
    cfg = component.settings
    cfg.cloud_enabled = True
    state = State(cfg.data / "state.sqlite3")
    state.register(recording.job_id, "job.wav", recording.recorded_at.isoformat())
    state.close()
    pipeline = RecordingPipeline(cfg)
    pipeline.publishing = component
    pipeline.processing = Mock()
    save = pipeline.tracking.save

    def stop_before_done(job):
        if job.stage == "done":
            raise SystemExit("synthetic stop")
        save(job)

    pipeline.tracking.save = stop_before_done
    with pytest.raises(SystemExit):
        pipeline.run_once(100)
    state = State(cfg.data / "state.sqlite3")
    assert state.rows()[0]["stage"] == "publishing"
    state.close()
    before = (len(fake.pages), len(fake.blocks))
    pipeline.tracking.save = save
    pipeline.run_once(200)
    state = State(cfg.data / "state.sqlite3")
    assert state.rows()[0]["stage"] == "done"
    state.close()
    assert (len(fake.pages), len(fake.blocks)) == before
    assert pipeline.processing.process.call_count == 0


def test_retry_after_begins_when_long_generation_finishes(tmp_path):
    """Given 生成中に900秒経過 / When 429待機900秒 / Then 失敗時から待つ。"""
    p, job = pipeline_fixture(tmp_path)
    p.publishing.saved_artifact.return_value = None
    p.processing.process.return_value = ArtifactRef(
        "sample", Path("saved.json"), "minutes"
    )
    p.publishing.publish.return_value = PublishResult(
        "waiting", error_code="notion_rate_limit", retry_after_seconds=900
    )
    with patch(
        "voice_minutes.services.recording_pipeline.time.time", return_value=1000
    ):
        p.run_once(100)
    assert job.next_attempt >= 1900
    p.tracking.set_cooldown.assert_called_once_with(job.next_attempt)


def test_management_service_connects_missing_confirmation_before_retry(tmp_path):
    """Given 投稿途中の手動不在確認 / When 再試行予約 / Then 公開工程の確認後だけ更新する。"""
    from voice_minutes.services.maintenance import Maintenance
    from voice_minutes.models.job import Job

    service = Maintenance(ConfigValues(tmp_path, tmp_path, tmp_path))
    service.tracking = Mock()
    service.publishing = Mock()
    job = Job(
        "sample",
        "sample.wav",
        "2026-10-24T10:00:00Z",
        "normal",
        "publishing",
        attempts=3,
        blocked=1,
    )
    service.tracking.get_unfinished.return_value = job
    events = []
    service.publishing.confirm_missing.side_effect = lambda identity: events.append(
        ("confirm", identity)
    )
    service.tracking.save.side_effect = lambda value: events.append(
        ("save", value.stage)
    )
    service.retry("sam", resolve_missing=True)
    assert events == [("confirm", "sample"), ("save", "summarized")]
    assert (job.attempts, job.next_attempt, job.error_code, job.blocked) == (
        0,
        0,
        None,
        0,
    )


def test_management_failed_confirmation_preserves_job_state(tmp_path):
    """Given 不在確認拒否 / When 手動再開 / Then 全体状態を変更しない。"""
    from voice_minutes.services.maintenance import Maintenance
    from voice_minutes.models.job import Job

    service = Maintenance(ConfigValues(tmp_path, tmp_path, tmp_path))
    service.tracking = Mock()
    service.publishing = Mock()
    job = Job(
        "sample",
        "sample.wav",
        "2026-10-24T10:00:00Z",
        "normal",
        "publishing",
        attempts=3,
        blocked=1,
    )
    service.tracking.get_unfinished.return_value = job
    service.publishing.confirm_missing.side_effect = ValueError(
        "page_exists_use_retry_to_reconcile"
    )
    with pytest.raises(ValueError):
        service.retry("sam", resolve_missing=True)
    service.tracking.save.assert_not_called()
    assert (job.stage, job.attempts, job.blocked) == ("publishing", 3, 1)
