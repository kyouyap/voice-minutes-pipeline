"""worker停止が生成部品の寿命へ届くことを検証する。"""

from pathlib import Path
from unittest.mock import Mock

import pytest
from voice_minutes.models.settings import ConfigValues
from voice_minutes.services.recording_pipeline import RecordingPipeline


def test_worker_stop_delegates_to_owned_minutes_component(tmp_path):
    """Given 準備済みworker / When 停止 / Then 所有部品が後始末する。"""
    pipeline = RecordingPipeline(ConfigValues(tmp_path, tmp_path, tmp_path))
    pipeline.processing = Mock()
    pipeline.cancel()
    pipeline.processing.cancel.assert_called_once_with()


@pytest.mark.parametrize("named", [False, True])
def test_minutes_process_restart_publishes_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    named: bool,
) -> None:
    """Given JPR到着と追記成否不明 / When 再起動 / Then 一度の生成と一ページで全文を保存する。"""
    import logging

    caplog.set_level(logging.INFO)
    import hashlib
    import json
    import sys
    import time

    from tests.voice_minutes.services.test_jpr import atom
    from tests.voice_minutes.clients.test_minutes_client import native_minutes
    from tests.voice_minutes.components.test_publishing import FakeNotion

    cfg = ConfigValues(
        tmp_path / "inbox",
        tmp_path / "data",
        tmp_path / "logs",
        input_mode="jpr",
        jpr_since="2026-10-24T00:00:00+09:00",
        cloud_enabled=True,
        data_source_id="synthetic-source",
        resource_guard_enabled=False,
    )
    arrival = cfg.inbox / "2026-10-24/14-03-18.m4a"
    arrival.parent.mkdir(parents=True)
    arrival.write_bytes(
        atom(b"ftyp") + atom(b"moov") + atom(b"mdat") + atom(b"JPR2", b"{}")
    )
    job_id = hashlib.sha256(arrival.read_bytes()).hexdigest()
    # ffprobeも実プロセスの代替にし、実メディアやモデルを必要としない。
    probe = tmp_path / "ffprobe"
    probe.write_text(
        f'#!{sys.executable}\nprint(\'{{"format":{{"duration":"120"}}}}\')\n'
    )
    probe.chmod(0o700)
    cfg.ffprobe_bin = str(probe)
    native = native_minutes()
    utterances = [
        f"SPEAKER_00: 架空の発言{i:03d}。条件が成立しなければ{i}件を実施しません。"
        for i in range(220)
    ]
    native["body"] = (
        "## Summary\n架空のまとめ。\n\n## Edited Transcript\n### 架空の論点\n"
        + "\n".join(
            ("- " if i % 3 == 0 else "  - " if i % 3 == 1 else "    - ") + value
            for i, value in enumerate(utterances)
        )
        + "\n\n> Agent input coverage: complete. 2/2 source chunks; 16001 transcript bytes and 0 user-note bytes. All source chunks were processed in 3 model calls. Delivery coverage does not guarantee factual completeness; verify important claims against the transcript.\n\n## Transcript\n[SPEAKER_00 00:00] 生の架空発言。\n"
    )
    if named:
        native["frontmatter"]["meeting_record"] = {
            "format": "whole-named-v1",
            "speakers": ["架空担当"],
        }
        native["body"] = (
            native["body"]
            .replace("- SPEAKER_00:", "- **架空担当**:")
            .replace(
                "All source chunks were processed in 3 model calls. Delivery coverage does not guarantee factual completeness; verify important claims against the transcript.",
                "Whole input delivered in one model call; factual completeness is not guaranteed.",
            )
            .replace("complete. 2/2 source chunks;", "complete. 1/1 source chunks;")
        )
    snapshot = tmp_path / "native.json"
    snapshot.write_text(json.dumps(native, ensure_ascii=False))
    executable = tmp_path / "minutes"
    calls = tmp_path / "process-count"
    output = cfg.data / "meetings/native.md"
    executable.write_text(
        f"#!{sys.executable}\nimport json, pathlib, sys\n"
        "if sys.argv[1] == '--version': print('minutes 0.30.10-vmp.' + 'a'*64)\n"
        "elif sys.argv[1] == 'process':\n"
        f' pathlib.Path({str(calls)!r}).open("a").write("process\\n")\n'
        f' pathlib.Path({str(output)!r}).write_text("# synthetic native")\n'
        f" print({json.dumps({'status': 'done', 'file': str(output)})!r})\n"
        f'elif sys.argv[1] == "get": print(pathlib.Path({str(snapshot)!r}).read_text())\n'
    )
    executable.chmod(0o700)
    cfg.minutes_bin = str(executable)
    fake = FakeNotion()
    fake.fail_after_append = True
    monkeypatch.setattr("voice_minutes.clients.notion.time.sleep", lambda _: None)
    pipeline = RecordingPipeline(cfg)
    pipeline.publishing.client._token = "synthetic"
    pipeline.publishing.client.opener = fake
    now = time.time()
    pipeline.run_once(now=now)
    pipeline.run_once(now=now + 70)
    manifest = cfg.data / f"summaries/{job_id}.publish.json"
    assert manifest.is_file()
    assert not json.loads(manifest.read_text())["complete"]
    with StateForRead(cfg.data / "state.sqlite3") as db:
        assert db.execute("SELECT stage FROM jobs").fetchone()[0] == "publishing"
    pipeline.cancel()
    restarted = RecordingPipeline(cfg)
    restarted.publishing.client._token = "synthetic"
    restarted.publishing.client.opener = fake
    restarted.run_once(now=now + 1000)
    restarted.run_once(now=now + 2000)
    process_calls, created_pages = len(calls.read_text().splitlines()), len(fake.pages)
    assert (process_calls, created_pages) == (1, 1)
    assert (cfg.data / f"audio/{job_id}.m4a").read_bytes() == arrival.read_bytes()
    assert (cfg.data / f"minutes_artifacts/{job_id}.minutes.json").is_file()
    published = fake.text(fake.pages[0]["id"])
    label = "架空担当" if named else "話者1"
    actual = [text for text in published if text.startswith(label + ":")]
    assert actual == [text.replace("SPEAKER_00:", label + ":") for text in utterances]
    assert any(cursor > 0 for cursor in fake.read_cursors)
    assert any(fake.children[node] for node in fake.blocks)
    assert json.loads(manifest.read_text())["complete"]
    with StateForRead(cfg.data / "state.sqlite3") as db:
        assert db.execute("SELECT stage FROM jobs").fetchone()[0] == "done"
    messages = [record.getMessage() for record in caplog.records]
    for phase in ("generation", "publish", "attempt"):
        assert any(f"phase={phase} event=start" in value for value in messages)
        assert any(
            f"phase={phase} event=end" in value and "elapsed_seconds=" in value
            for value in messages
        )
    assert any("outcome=complete" in value for value in messages)
    assert any("outcome=pending" in value for value in messages)
    assert any("outcome=cached" in value for value in messages)
    assert str(arrival) not in caplog.text
    assert "架空" not in caplog.text


class StateForRead:
    """テストでDBを変更せず観測し、確実に閉じる。"""

    def __init__(self, path):
        """観測するDBの場所を保持する。"""
        self.path = path

    def __enter__(self):
        """読取専用接続を開く。"""
        import sqlite3

        self.db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        return self.db

    def __exit__(self, *args):
        """観測接続を閉じる。"""
        self.db.close()


@pytest.mark.parametrize(
    "reason,blocked_first",
    [
        ("meeting_input_limit_exceeded", 1),
        ("meeting_notes_limit_exceeded", 1),
        ("meeting_response_limit_exceeded", 1),
        ("future_unknown_reason", 0),
        ("summary_coverage_incomplete", 0),
    ],
)
def test_structured_summary_failure_blocks_or_retries_without_publication(
    tmp_path, monkeypatch, reason, blocked_first
):
    """Given 構造化失敗 / When 複数poll / Then 上限は即停止、他は回数上限まで待機し投稿しない。"""
    import json
    import time
    from datetime import datetime, timezone

    from tests.voice_minutes.clients.test_minutes_client import (
        native_minutes,
        prepare_client,
    )
    from tests.voice_minutes.components.test_publishing import FakeNotion
    from voice_minutes.models.recording import Recording

    _, cfg, calls, _, snapshot = prepare_client(tmp_path, monkeypatch)
    cfg.cloud_enabled, cfg.max_attempts = True, 2
    value = native_minutes()
    value["frontmatter"].update(
        status="transcript-only",
        processing_warnings=[
            {
                "step": "summarize",
                "reason": reason,
                "message": "synthetic private details",
            }
        ],
    )
    snapshot.write_text(json.dumps(value))
    recording = Recording("a" * 64, tmp_path / "audio.wav", datetime.now(timezone.utc))
    pipeline = RecordingPipeline(cfg)
    pipeline.tracking.register(recording)
    monkeypatch.setattr(pipeline.intake, "scan", lambda now: [])
    fake = FakeNotion()
    pipeline.publishing.client._token = "synthetic"
    pipeline.publishing.client.opener = fake
    now = time.time()
    pipeline.run_once(now=now)
    job = pipeline.tracking.get_unfinished(recording.job_id)
    assert (job.blocked, job.attempts) == (blocked_first, 1)
    if blocked_first:
        assert job.error_code == reason
    first_calls = len(calls.read_text().splitlines())
    pipeline.run_once(now=now + 10000)
    assert not fake.requests
    job = pipeline.tracking.get_unfinished(recording.job_id)
    assert job.blocked == 1
    assert job.attempts == (1 if blocked_first else 2)
    second_calls = len(calls.read_text().splitlines())
    assert (second_calls == first_calls) == bool(blocked_first)
    pipeline.run_once(now=now + 20000)
    assert len(calls.read_text().splitlines()) == second_calls
    assert not fake.requests
    assert not (
        cfg.data / "minutes_artifacts" / (recording.job_id + ".minutes.json")
    ).exists()
