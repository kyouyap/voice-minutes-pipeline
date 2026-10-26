"""取り込みと新Service接続の回帰。"""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

from voice_minutes.config.settings import Config
from voice_minutes.clients.sqlite import State
from voice_minutes.models.minutes import ArtifactRef
from voice_minutes.models.publication import PublishResult
from voice_minutes.services.recording_pipeline import RecordingPipeline


def summary():
    return dict(
        title="テスト会話",
        overview="自動化の確認",
        category="アイデア",
        participants=[],
        topics=["ローカルで処理する"],
        decisions=[],
        todos=[],
        open_questions=[],
        ideas=[],
        uncertainties=[],
    )


def test_duplicate_snapshot_registers_only_once(tmp_path):
    """Given 同じ原音 / When 二度走査 / Then IDと保存値を維持する。"""
    cfg = Config(
        tmp_path / "inbox",
        tmp_path / "data",
        tmp_path / "logs",
        settle_seconds=1,
        cloud_enabled=True,
    )
    cfg.inbox.mkdir()
    audio = cfg.inbox / "sample.wav"
    audio.write_bytes(b"synthetic-audio")
    identity = hashlib.sha256(audio.read_bytes()).hexdigest()
    audio.with_suffix(".wav.ready.json").write_text(
        json.dumps(dict(sha256=identity, recorded_at="2026-10-24T10:00:00+09:00"))
    )
    p = RecordingPipeline(cfg)
    p.processing = Mock()
    p.processing.process.return_value = ArtifactRef(identity, Path("saved"), "minutes")
    p.publishing = Mock()
    p.publishing.saved_artifact.return_value = None
    p.publishing.publish.return_value = PublishResult(
        "complete", "existing-page", "url"
    )
    p.run_once(100)
    p.run_once(102)
    p.run_once(104)
    state = State(cfg.data / "state.sqlite3")
    try:
        rows = state.rows()
        assert len(rows) == 1
        assert rows[0]["stage"] == "done"
        assert rows[0]["notion_id"] == "existing-page"
        assert not Path(rows[0]["audio"]).is_absolute()
        assert p.processing.process.call_count == p.publishing.publish.call_count == 1
    finally:
        state.close()


def test_incomplete_or_symlink_audio_never_registers(tmp_path):
    """Given 未同期原音 / When 走査 / Then jobを登録しない。"""
    cfg = Config(
        tmp_path / "inbox", tmp_path / "data", tmp_path / "logs", settle_seconds=1
    )
    cfg.inbox.mkdir()
    (cfg.inbox / "unmarked.wav").write_bytes(b"incomplete")
    (cfg.inbox / "link.wav").symlink_to(cfg.inbox / "unmarked.wav")
    p = RecordingPipeline(cfg)
    p.run_once(100)
    p.run_once(102)
    assert p.tracking.list_ready(1000) == []


def test_private_marker_arriving_during_generation_prevents_publication(tmp_path):
    """Given 処理中に非公開marker到着 / When 生成終了 / Then Notionへ送らない。"""
    from datetime import datetime, timezone
    from voice_minutes.models.recording import Recording

    cfg = Config(
        tmp_path / "inbox", tmp_path / "data", tmp_path / "logs", cloud_enabled=True
    )
    cfg.inbox.mkdir()
    p = RecordingPipeline(cfg)
    identity = "a" * 64
    p.tracking.register(
        Recording(identity, Path(identity + ".wav"), datetime.now(timezone.utc))
    )
    p.processing = Mock()
    p.publishing = Mock()
    p.publishing.saved_artifact.return_value = None

    def generated(recording):
        folder = cfg.inbox / "local-only"
        folder.mkdir()
        (folder / "sample.wav.ready.json").write_text(
            json.dumps(dict(sha256=identity, recorded_at="2026-10-24T10:00:00+09:00"))
        )
        return ArtifactRef(identity, Path("saved"), "minutes")

    p.publishing.publish.return_value = PublishResult("complete")
    p.processing.process.side_effect = generated
    p.run_once(100)
    p.publishing.publish.assert_not_called()


def test_scan_survives_stop_before_registration(tmp_path):
    """Given snapshot後に停止 / When 再走査 / Then 未登録の原音を再通知する。"""
    from voice_minutes.components.recording_intake import RecordingIntake

    cfg = Config(
        tmp_path / "inbox", tmp_path / "data", tmp_path / "logs", settle_seconds=1
    )
    cfg.inbox.mkdir()
    audio = cfg.inbox / "sample.wav"
    audio.write_bytes(b"synthetic")
    identity = hashlib.sha256(audio.read_bytes()).hexdigest()
    audio.with_suffix(".wav.ready.json").write_text(
        json.dumps(dict(sha256=identity, recorded_at="2026-10-24T10:00:00Z"))
    )
    intake = RecordingIntake(cfg)
    assert intake.scan(100) == []
    first = intake.scan(102)
    assert len(first) == 1
    assert intake.scan(104) == first


def test_private_marker_before_audio_blocks_normal_duplicate(tmp_path):
    """Given 非公開markerだけ先着 / When 通常コピー同期 / Then 新規送信しない。"""
    cfg = Config(
        tmp_path / "inbox",
        tmp_path / "data",
        tmp_path / "logs",
        settle_seconds=1,
        cloud_enabled=True,
    )
    cfg.inbox.mkdir()
    identity = hashlib.sha256(b"synthetic").hexdigest()
    private = cfg.inbox / "local-only"
    private.mkdir()
    meta = json.dumps(dict(sha256=identity, recorded_at="2026-10-24T10:00:00Z"))
    (private / "pending.wav.ready.json").write_text(meta)
    audio = cfg.inbox / "normal.wav"
    audio.write_bytes(b"synthetic")
    audio.with_suffix(".wav.ready.json").write_text(meta)
    pipeline = RecordingPipeline(cfg)
    pipeline.processing = Mock()
    pipeline.publishing = Mock()
    pipeline.run_once(100)
    pipeline.run_once(102)
    pipeline.processing.process.assert_not_called()
    pipeline.publishing.publish.assert_not_called()


def test_late_private_marker_for_second_job_prevents_generation(tmp_path):
    """Given A公開中にBの旧非公開marker到着 / When Bの順番 / Then 生成も公開も始めない。"""
    from contextlib import closing

    cfg = Config(
        tmp_path / "inbox", tmp_path / "data", tmp_path / "logs", cloud_enabled=True
    )
    cfg.inbox.mkdir()
    identity_a, identity_b = "a" * 64, "b" * 64
    with closing(State(cfg.data / "state.sqlite3")) as state:
        state.register(identity_a, "a.wav", "2026-10-24T10:00:00Z")
        state.register(identity_b, "b.wav", "2026-10-24T10:01:00Z")
    pipeline = RecordingPipeline(cfg)
    pipeline.processing = Mock()
    pipeline.processing.process.side_effect = lambda recording: ArtifactRef(
        recording.job_id, Path("saved"), "minutes"
    )
    pipeline.publishing = Mock()
    pipeline.publishing.saved_artifact.return_value = None

    def publish_a(recording, artifact, *, resume=False):
        """Aの公開中に、同期後着したBの非公開意図を再現する。"""
        assert recording.job_id == identity_a
        private = cfg.inbox / "local-only"
        private.mkdir()
        (private / "b.wav.ready.json").write_text(
            json.dumps({"sha256": identity_b, "recorded_at": "2026-10-24T10:01:00Z"})
        )
        return PublishResult("complete", "page-a", "url-a")

    pipeline.publishing.publish.side_effect = publish_a
    pipeline.run_once(100)
    assert [
        call.args[0].job_id for call in pipeline.processing.process.call_args_list
    ] == [identity_a]
    assert [
        call.args[0].job_id for call in pipeline.publishing.publish.call_args_list
    ] == [identity_a]
    with closing(State(cfg.data / "state.sqlite3")) as state:
        assert state.has_private_intent(identity_b)
        assert state.rows()[1]["stage"] == "queued"
