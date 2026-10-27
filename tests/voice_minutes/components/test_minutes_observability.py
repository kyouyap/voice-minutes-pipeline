"""音声メタデータの観測が生成と秘匿を損なわないことを検証する。"""

import logging
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.voice_minutes.components.test_minutes_processing import process_component


@pytest.mark.parametrize(
    "duration", [120.0, 0.0, -1.0, float("nan"), float("inf"), None]
)
def test_audio_metrics_are_optional_and_never_probe_cached_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    duration: float | None,
) -> None:
    """Given 不明を含む音声時間 / When 生成と再利用 / Then 生成成功と秘匿を保つ。"""
    caplog.set_level(logging.INFO)
    component, recording, calls = process_component(tmp_path, monkeypatch)
    recording.audio_path.write_bytes(b"synthetic audio")
    probe = Mock(return_value=duration)
    if duration is None:
        probe.side_effect = RuntimeError("PRIVATE_EXCEPTION_STDOUT_STDERR")
    monkeypatch.setattr(
        "voice_minutes.components.minutes_processing.probe", probe, raising=False
    )
    artifact = component.process(recording)
    assert component.process(recording) == artifact
    assert probe.call_count == 1
    messages = [record.getMessage() for record in caplog.records]
    assert any("minutes_audio" in value and "bytes=15" in value for value in messages)
    assert any("outcome=cached" in value for value in messages)
    if duration == 120.0:
        assert any("audio_seconds=120.0" in value for value in messages)
    else:
        assert any("audio_seconds=unknown" in value for value in messages)
    assert "PRIVATE_" not in caplog.text
    assert str(recording.audio_path) not in caplog.text
    assert "架空" not in caplog.text
    assert len(calls.read_text().splitlines()) == 3
    assert sum("phase=generation event=start" in value for value in messages) == 1
    assert (
        sum(
            "outcome=complete" in value and "elapsed_seconds=" in value
            for value in messages
        )
        == 1
    )


def test_generation_failure_keeps_original_exception_and_logs_fixed_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Given 秘密を含む生成例外 / When 生成失敗 / Then 例外を保ちログへ本文を出さない。"""
    caplog.set_level(logging.INFO)
    component, recording, _ = process_component(tmp_path, monkeypatch)
    recording.audio_path.write_bytes(b"synthetic")
    monkeypatch.setattr(
        "voice_minutes.components.minutes_processing.probe",
        lambda *_: 120.0,
        raising=False,
    )
    component.client.process = Mock(
        side_effect=RuntimeError("PRIVATE_EXCEPTION_STDOUT_STDERR")
    )
    ticks = iter([10.0, 70.0])
    monkeypatch.setattr(
        "voice_minutes.components.minutes_processing.time.monotonic",
        lambda: next(ticks),
    )
    with pytest.raises(RuntimeError, match="PRIVATE_EXCEPTION"):
        component.process(recording)
    assert "phase=generation event=start" in caplog.text
    assert "elapsed_seconds=60.000 outcome=failed reason=internal_error" in caplog.text
    assert "rtf=0.500" in caplog.text
    assert "PRIVATE_" not in caplog.text


def test_generation_rtf_uses_monotonic_elapsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Given 120秒の音声 / When 30秒で生成 / Then RTFは0.25となる。"""
    from tests.voice_minutes.clients.test_minutes_client import native_minutes

    caplog.set_level(logging.INFO)
    component, recording, _ = process_component(tmp_path, monkeypatch)
    recording.audio_path.write_bytes(b"synthetic")
    monkeypatch.setattr(
        "voice_minutes.components.minutes_processing.probe", lambda *_: 120.0
    )
    component.client.process = Mock(return_value=tmp_path / "native.md")
    component.client.get = Mock(return_value=native_minutes())
    ticks = iter([10.0, 40.0])
    monkeypatch.setattr(
        "voice_minutes.components.minutes_processing.time.monotonic",
        lambda: next(ticks),
    )
    component.process(recording)
    assert "elapsed_seconds=30.000 outcome=complete reason=none" in caplog.text
    assert "rtf=0.250" in caplog.text


def test_native_process_output_is_not_in_generation_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Given CLIのstdoutとstderrに架空秘密 / When 失敗 / Then 固定理由だけ記録する。"""
    from voice_minutes.models.job import Retryable

    caplog.set_level(logging.INFO)
    component, recording, _ = process_component(tmp_path, monkeypatch)
    recording.audio_path.write_bytes(b"synthetic")
    monkeypatch.setattr(
        "voice_minutes.components.minutes_processing.probe", lambda *_: 120.0
    )
    executable = Path(component.settings.minutes_bin)
    script = executable.read_text()
    branch = "elif sys.argv[1] == 'process':"
    script = script.replace(
        branch,
        branch
        + " print('PRIVATE_STDOUT'); print('PRIVATE_STDERR', file=sys.stderr); sys.exit(7);",
        1,
    )
    executable.write_text(script)
    with pytest.raises(Retryable) as caught:
        component.process(recording)
    assert caught.value.code == "command_exit_7"
    assert "outcome=failed reason=generation_pending" in caplog.text
    assert "PRIVATE_" not in caplog.text


@pytest.mark.parametrize("cancel_at", ["before", "probe", "process"])
def test_cancellation_does_not_launch_next_generation_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    cancel_at: str,
) -> None:
    """Given 停止要求 / When 開始前・probe中・process中 / Then 次のCLIを起動しない。"""
    from voice_minutes.models.job import Retryable

    caplog.set_level(logging.INFO)
    component, recording, _ = process_component(tmp_path, monkeypatch)
    recording.audio_path.write_bytes(b"synthetic")
    monkeypatch.setattr(
        "voice_minutes.components.minutes_processing.cancel_active_child", Mock()
    )

    def probe_after_cancel(*_: object) -> float:
        """停止したprobeの公開例外を再現する。"""
        if cancel_at == "probe":
            component.cancel()
            raise Retryable("command_exit_-9")
        return 120.0

    def process_after_cancel(*_: object) -> Path:
        """process完了の直前に入った停止要求を再現する。"""
        if cancel_at == "process":
            component.cancel()
        return tmp_path / "native.md"

    probe_call = Mock(side_effect=probe_after_cancel)
    monkeypatch.setattr("voice_minutes.components.minutes_processing.probe", probe_call)
    component.client.process = Mock(side_effect=process_after_cancel)
    component.client.get = Mock(side_effect=AssertionError("get_after_cancel"))
    if cancel_at == "before":
        component.cancel()
    with pytest.raises(Retryable) as caught:
        component.process(recording)
    assert caught.value.code == "generation_cancelled"
    assert component.client.process.call_count == int(cancel_at == "process")
    component.client.get.assert_not_called()
    assert probe_call.call_count == int(cancel_at != "before")
    assert "phase=generation event=start" in caplog.text
    assert "outcome=cancelled reason=generation_cancelled" in caplog.text
