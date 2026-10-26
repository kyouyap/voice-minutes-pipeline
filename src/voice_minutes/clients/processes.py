"""子プロセス群を非公開で実行・停止する。"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from ..models.job import Permanent, Retryable
from .resource_policy import MemoryPolicy

ACTIVE_CHILD: subprocess.Popen[str] | None = None


def cancel_active_child() -> None:
    """現在の子プロセスとその子孫を停止する。"""
    process = ACTIVE_CHILD
    if process is not None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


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
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
        finally:
            if ACTIVE_CHILD is process:
                ACTIVE_CHILD = None
