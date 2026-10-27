"""合成子プロセスで所有する子孫の停止と待機上限を確認する。"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from voice_minutes.clients import processes
from voice_minutes.clients.resource_policy import MemoryPolicy, MemoryStatus
from voice_minutes.models.job import Retryable


@pytest.mark.parametrize("ending", ["timeout", "cancel", "interrupt"])
def test_retirement_stops_descendant_in_separate_group(
    tmp_path: Path, ending: str
) -> None:
    """Given 別groupの子孫、When 時間切れ・取消・割込、Then 書込前に停止する。"""
    marker = tmp_path / "late-write"
    child_pid = tmp_path / "child-pid"
    descendant = (
        "import time;from pathlib import Path;time.sleep(1.5);"
        f"Path({str(marker)!r}).touch();time.sleep(5)"
    )
    command = (
        "import subprocess,sys,time;from pathlib import Path;"
        f"child=subprocess.Popen([sys.executable,'-c',{descendant!r}],"
        "start_new_session=True);"
        f"Path({str(child_pid)!r}).write_text(str(child.pid));time.sleep(6)"
    )
    errors: list[BaseException] = []

    def check_memory() -> MemoryStatus:
        """子孫の起動後に割込を発生させる。"""
        if ending == "interrupt" and child_pid.exists():
            raise KeyboardInterrupt
        return {"free_percent": 50, "pressure_level": 1}

    def run() -> None:
        """有限時間の合成処理を実行して終了理由を保持する。"""
        try:
            processes.run_private(
                [sys.executable, "-c", command],
                timeout=0.3 if ending == "timeout" else 4,
                memory_policy=MemoryPolicy(query=check_memory, check_seconds=0.05),
            )
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=run)
    started = time.monotonic()
    thread.start()
    try:
        deadline = time.monotonic() + 2
        while not child_pid.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert child_pid.exists()
        if ending == "cancel":
            processes.cancel_active_child()
        thread.join(timeout=2)
        assert not thread.is_alive()
        assert time.monotonic() - started < 1.4
        assert len(errors) == 1
        if ending == "interrupt":
            assert isinstance(errors[0], KeyboardInterrupt)
        else:
            assert isinstance(errors[0], Retryable)
        time.sleep(1.6)
        assert not marker.exists()
    finally:
        if child_pid.exists():
            try:
                os.killpg(int(child_pid.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass
        processes.cancel_active_child()
        thread.join(timeout=7)
        assert not thread.is_alive()


def test_cleanup_does_not_wait_forever_for_inherited_pipe() -> None:
    """Given 閉じないpipe、When 時間切れの後始末、Then 元の例外で有限に戻る。"""
    process = Mock(pid=99999999, returncode=None)
    process.communicate.side_effect = subprocess.TimeoutExpired("synthetic", 0.01)
    with (
        patch.object(processes.subprocess, "Popen", return_value=process),
        pytest.raises(Retryable, match="command_timeout"),
    ):
        processes.run_private(["synthetic"], timeout=0)


def test_cleanup_returns_when_detached_orphan_keeps_pipe(tmp_path: Path) -> None:
    """Given 既に親を失った別group子がpipeを保持、When 時間切れ、Then 有限に戻る。"""
    child_pid = tmp_path / "orphan-pid"
    command = (
        "import subprocess,sys;from pathlib import Path;"
        "child=subprocess.Popen([sys.executable,'-c',"
        "'import time;time.sleep(5)'],start_new_session=True);"
        f"Path({str(child_pid)!r}).write_text(str(child.pid))"
    )
    started = time.monotonic()
    try:
        with pytest.raises(Retryable, match="command_timeout"):
            processes.run_private([sys.executable, "-c", command], timeout=0.15)
        assert time.monotonic() - started < 1
        assert processes.ACTIVE_CHILD is None
    finally:
        if child_pid.exists():
            try:
                os.killpg(int(child_pid.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_retirement_leaves_unrelated_child_running(tmp_path: Path) -> None:
    """Given 所有外の並行子process、When 所有する子を停止、Then 並行子は完了する。"""
    marker = tmp_path / "unrelated-finished"
    unrelated = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time;from pathlib import Path;time.sleep(0.4);"
            f"Path({str(marker)!r}).touch()",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        with pytest.raises(Retryable, match="command_timeout"):
            processes.run_private(
                [sys.executable, "-c", "import time;time.sleep(2)"], timeout=0.05
            )
        unrelated.wait(timeout=2)
        assert unrelated.returncode == 0
        assert marker.exists()
    finally:
        if unrelated.poll() is None:
            unrelated.kill()
        unrelated.wait(timeout=2)


def test_process_scan_failure_still_retires_owned_group() -> None:
    """Given 親子関係の読取失敗、When 時間切れ、Then 元の例外を保ち有限に戻る。"""
    started = time.monotonic()
    with (
        patch.object(processes, "_process_table", return_value={}),
        pytest.raises(Retryable, match="command_timeout"),
    ):
        processes.run_private(
            [sys.executable, "-c", "import time;time.sleep(2)"], timeout=0.05
        )
    assert time.monotonic() - started < 1
    assert processes.ACTIVE_CHILD is None
