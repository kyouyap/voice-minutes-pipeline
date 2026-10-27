"""子プロセス群を非公開で実行・停止する。"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from threading import Lock

from ..models.job import Permanent, Retryable
from .resource_policy import MemoryPolicy

ACTIVE_CHILD: subprocess.Popen[str] | None = None
_RETIRE_LOCK = Lock()


def _process_table(timeout: float) -> dict[int, tuple[int, str]]:
    """引数や本文を取得せず、親子関係と停止状態だけを有限時間で読む。"""
    try:
        result = subprocess.run(
            ["/bin/ps", "-axo", "pid=,ppid=,stat="],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=True,
        )
        return {
            int(pid): (int(parent), state)
            for pid, parent, state in (
                line.split() for line in result.stdout.splitlines()
            )
        }
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def _retire_child(process: subprocess.Popen[str]) -> None:
    """親を止めて所有する子孫を捕捉し、別groupも含めて終了する。

    捕捉前に親が終了して別groupの子が親を失った場合は追跡できない。
    停止を確認した親だけを辿り、所有関係が不明なPIDには触れない。
    psで所有関係を取得できない場合も別groupの停止は保証せず、
    自身のgroup終了と有限時間の後始末を優先する。
    """
    if not _RETIRE_LOCK.acquire(blocking=False):
        return
    stopped: list[int] = []
    try:
        if process.returncode is None:
            try:
                os.kill(process.pid, signal.SIGSTOP)
            except (ProcessLookupError, PermissionError):
                pass
            else:
                pending = {process.pid: os.getpid()}
                deadline = time.monotonic() + 0.8
                while pending and time.monotonic() < deadline:
                    table = _process_table(min(0.2, deadline - time.monotonic()))
                    if not table:
                        break
                    ready = {
                        pid
                        for pid, parent in pending.items()
                        if pid in table
                        and table[pid][0] == parent
                        and table[pid][1].startswith(("T", "Z"))
                    }
                    pending = {
                        pid: parent
                        for pid, parent in pending.items()
                        if pid in table and pid not in ready
                    }
                    for pid, (parent, _) in table.items():
                        if parent in ready:
                            try:
                                os.kill(pid, signal.SIGSTOP)
                            except (ProcessLookupError, PermissionError):
                                continue
                            stopped.append(pid)
                            pending[pid] = parent
    finally:
        try:
            for pid in reversed(stopped):
                try:
                    os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        finally:
            _RETIRE_LOCK.release()


def cancel_active_child() -> None:
    """現在の子プロセスとその子孫を停止する。"""
    process = ACTIVE_CHILD
    if process is not None:
        _retire_child(process)


def run_private(
    args: Sequence[str],
    *,
    timeout: float,
    env: Mapping[str, str] | None = None,
    input: str | None = None,
    cwd: str | Path | None = None,
    memory_policy: MemoryPolicy | None = None,
) -> str:
    """子プロセスの出力を非公開で取得し、時間とメモリを監視する。

    Args:
        args: 実行するコマンドと引数。
        timeout: 実行時間の上限秒数。
        env: 子プロセスに渡す環境変数。
        input: 標準入力へ渡すテキスト。
        cwd: 子プロセスの作業ディレクトリ。
        memory_policy: 通常ASRのメモリ監視設定。

    Returns:
        子プロセスの標準出力。

    Raises:
        Permanent: コマンドを開始できない場合。
        Retryable: 時間上限、メモリ不足、コマンド失敗を検知した場合。
    """
    global ACTIVE_CHILD
    if memory_policy:
        memory_policy.check(starting=True)
    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=cwd,
            start_new_session=True,
        )
    except OSError:
        raise Permanent("command_unavailable") from None
    ACTIVE_CHILD = process
    try:
        deadline = time.monotonic() + timeout
        pending_input = input
        while True:
            remaining = deadline - time.monotonic()
            try:
                stdout, _ = process.communicate(
                    input=pending_input,
                    timeout=min(remaining, memory_policy.check_seconds)
                    if memory_policy
                    else remaining,
                )
                break
            except subprocess.TimeoutExpired:
                pending_input = None
                if time.monotonic() >= deadline:
                    raise Retryable("command_timeout") from None
                if memory_policy:
                    memory_policy.check(starting=False)
        if process.returncode:
            raise Retryable("command_exit_" + str(process.returncode))
        return stdout
    finally:
        try:
            _retire_child(process)
            try:
                process.communicate(timeout=0.2)
            except subprocess.TimeoutExpired:
                # 追跡できない子がpipeを保持していても元の終了理由を保つ。
                for stream in (process.stdin, process.stdout, process.stderr):
                    if stream is not None:
                        stream.close()
                try:
                    process.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if ACTIVE_CHILD is process:
                ACTIVE_CHILD = None
