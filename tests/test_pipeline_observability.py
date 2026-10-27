"""録音試行の経過時間と安全な失敗ログを検証する。"""

from pathlib import Path
from unittest.mock import Mock

import pytest

from voice_minutes.models.settings import ConfigValues
from voice_minutes.services.recording_pipeline import RecordingPipeline


def test_failed_attempt_logs_elapsed_without_exception_body(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Given 公開失敗 / When 二回の試行 / Then 待機を除く時間と固定理由だけ記録する。"""
    import logging
    from voice_minutes.models.job import Job

    caplog.set_level(logging.INFO)
    pipeline = RecordingPipeline(
        ConfigValues(tmp_path, tmp_path, tmp_path, cloud_enabled=True)
    )
    job = Job("a" * 64, "PRIVATE_AUDIO_PATH", "2026-10-27T00:00:00+00:00", "normal")
    pipeline.intake = Mock(scan=Mock(return_value=[]))
    pipeline.tracking = Mock(
        list_ready=Mock(return_value=[job]), is_private=Mock(return_value=False)
    )
    from voice_minutes.models.minutes import ArtifactRef

    pipeline.publishing = Mock(
        saved_artifact=Mock(
            return_value=ArtifactRef(job.id, tmp_path / "PRIVATE_BODY", "minutes")
        ),
        publish=Mock(side_effect=RuntimeError("PRIVATE_EXCEPTION_STDOUT_STDERR")),
    )
    pipeline.tracking.cooldown.return_value = 0
    ticks = iter([0.0, 1.0, 4.0, 5.0, 1000.0, 1001.0, 1004.0, 1005.0])
    monkeypatch.setattr(
        "voice_minutes.services.recording_pipeline.time.monotonic", lambda: next(ticks)
    )
    pipeline.run_once(now=100)
    pipeline.run_once(now=10**12)
    messages = [record.getMessage() for record in caplog.records]
    assert (
        sum(
            "phase=publish event=end elapsed_seconds=3.000 outcome=failed reason=internal_error"
            in value
            for value in messages
        )
        == 2
    )
    assert (
        sum(
            "phase=attempt event=end elapsed_seconds=5.000 outcome=retry reason=internal_error"
            in value
            for value in messages
        )
        == 2
    )
    assert "PRIVATE_" not in caplog.text
    assert job.stage == "publishing"
    assert job.attempts == 2
