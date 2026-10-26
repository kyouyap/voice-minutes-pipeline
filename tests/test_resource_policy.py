"""通常ASRのメモリ保護と再試行予算を検証する。"""

import os
from collections.abc import Iterator
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from voice_minutes.integrations import LocalASR, run_private
from voice_minutes.pipeline import Config, Pipeline, Retryable

from voice_minutes.resource_policy import MemoryPolicy, MemoryStatus, memory_status


class ResourcePolicyTests(unittest.TestCase):
    def test_memory_status_parses_macos_commands(self) -> None:
        """Given 正常なOS応答、When 取得、Then 空き割合と圧迫状態を返す。"""
        import subprocess

        with patch(
            "voice_minutes.resource_policy.subprocess.run",
            side_effect=[
                subprocess.CompletedProcess(
                    [], 0, "System-wide memory free percentage: 42%\n"
                ),
                subprocess.CompletedProcess([], 0, "1\n"),
            ],
        ):
            self.assertEqual(memory_status(), {"free_percent": 42, "pressure_level": 1})

    def test_unavailable_memory_status_defers_processing(self) -> None:
        """Given OS状態が不明、When 取得、Then 300秒の資源待ちにする。"""
        import subprocess

        failures = [
            OSError("synthetic command failure"),
            subprocess.CompletedProcess([], 0, "unexpected output"),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                with patch(
                    "voice_minutes.resource_policy.subprocess.run",
                    side_effect=[
                        failure,
                        subprocess.CompletedProcess([], 0, "1\n"),
                    ],
                ):
                    with self.assertRaises(Retryable) as error:
                        memory_status()
                self.assertEqual(
                    error.exception.code, "resource_memory_status_unavailable"
                )
                self.assertEqual(error.exception.delay, 300)

    def test_configured_threshold_controls_asr_start(self) -> None:
        """Given 設定済み下限、When 起動確認、Then 設定下限で待機する。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = Config(
                root / "inbox",
                root / "data",
                root / "logs",
                resource_start_free_percent=30,
                resource_running_free_percent=10,
                resource_check_seconds=0.1,
            )
            with patch("voice_minutes.resource_policy.sys.platform", "darwin"):
                policy = MemoryPolicy.for_config(cfg)
                self.assertIsNotNone(policy)
                assert policy is not None
                policy.query = lambda: {"free_percent": 25, "pressure_level": 1}
                with self.assertRaises(Retryable):
                    policy.check(starting=True)
                policy.check(starting=False)
                cfg.resource_guard_enabled = False
                self.assertIsNone(MemoryPolicy.for_config(cfg))
            with patch("voice_minutes.resource_policy.sys.platform", "linux"):
                cfg.resource_guard_enabled = True
                self.assertIsNone(MemoryPolicy.for_config(cfg))

    def test_invalid_policy_cannot_disable_monitoring_accidentally(self) -> None:
        """Given 不正な下限・間隔、When 初期化、Then 設定を拒否する。"""
        for settings in (
            {"check_seconds": 0},
            {"check_seconds": float("nan")},
            {"start_percent": 101},
            {"running_percent": 21},
        ):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                MemoryPolicy(**settings)

    def test_resource_waits_preserve_retry_budget_and_recover(self) -> None:
        """Given 資源待ち、When 再実行、Then 予算を消費せず復帰する。"""
        for code in ("resource_memory_pressure", "resource_memory_status_unavailable"):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                cfg = Config(
                    root / "inbox", root / "data", root / "logs", max_attempts=2
                )
                unavailable = True

                def transcribe(path: Path) -> dict[str, object]:
                    """合成文字起こしを資源待ちの後に返す。"""
                    if unavailable:
                        raise Retryable(code, delay=300)
                    return {"text": "合成音声", "segments": []}

                pipeline = Pipeline(cfg, transcribe, None, None)
                self.addCleanup(pipeline.state.close)
                with pipeline.state.db:
                    pipeline.state.db.execute(
                        "INSERT INTO jobs(id,audio,recorded_at,visibility,attempts) "
                        "VALUES('r','r.wav','2026-10-25','local',1)"
                    )
                for now in range(0, 1505, 301):
                    with patch("voice_minutes.pipeline.time.time", return_value=now):
                        pipeline.tick(now)
                    row = pipeline.state.rows()[0]
                    self.assertEqual(row["blocked"], 0)
                    self.assertEqual(row["attempts"], 1)
                    self.assertEqual(row["stage"], "queued")
                    self.assertGreaterEqual(row["next_attempt"], now + 300)
                unavailable = False
                pipeline.tick(row["next_attempt"])
                self.assertEqual(pipeline.state.rows()[0]["stage"], "local_done")

    def test_resource_wait_starts_when_long_running_asr_stops(self) -> None:
        """Given ASR中に時間経過、When 資源待ち、Then 中断後300秒待機する。"""
        for code in ("resource_memory_pressure", "resource_memory_status_unavailable"):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                cfg = Config(
                    root / "inbox", root / "data", root / "logs", max_attempts=2
                )
                calls: list[Path] = []
                with patch(
                    "voice_minutes.pipeline.time.time", return_value=1000
                ) as clock:

                    def transcribe(path: Path) -> dict[str, object]:
                        """初回ASR中に800秒進み、次の実行では復帰する。"""
                        calls.append(path)
                        if len(calls) == 1:
                            clock.return_value = 1800
                            raise Retryable(code, delay=300)
                        return {"text": "合成音声", "segments": []}

                    pipeline = Pipeline(cfg, transcribe, None, None)
                    self.addCleanup(pipeline.state.close)
                    with pipeline.state.db:
                        pipeline.state.db.execute(
                            "INSERT INTO jobs(id,audio,recorded_at,visibility,attempts) "
                            "VALUES('r','r.wav','2026-10-25','local',1)"
                        )
                    pipeline.tick()
                    row = pipeline.state.rows()[0]
                    self.assertEqual(row["next_attempt"], 2100)
                    self.assertEqual(row["attempts"], 1)
                    self.assertEqual(row["blocked"], 0)
                    clock.return_value = 2099
                    pipeline.tick()
                    self.assertEqual(len(calls), 1)
                    clock.return_value = 2100
                    pipeline.tick()
                    self.assertEqual(len(calls), 2)
                    self.assertEqual(pipeline.state.rows()[0]["stage"], "local_done")

    def test_low_memory_never_starts_the_speech_process(self) -> None:
        """Given 空きメモリ不足、When 起動、Then 子プロセスを開始しない。"""
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "started"
            policy = MemoryPolicy(
                query=lambda: {"free_percent": 13, "pressure_level": 1}
            )
            with self.assertRaises(Retryable) as error:
                run_private(
                    [sys.executable, "-c", f'open({str(marker)!r},"w").close()'],
                    timeout=2,
                    memory_policy=policy,
                )
            self.assertEqual(error.exception.code, "resource_memory_pressure")
            self.assertFalse(marker.exists())

    def test_memory_pressure_kills_the_running_process_group(self) -> None:
        """Given 実行中に圧迫、When 監視、Then 子プロセス群を終了する。"""
        states: Iterator[MemoryStatus] = iter(
            [
                {"free_percent": 40, "pressure_level": 1},
                {"free_percent": 8, "pressure_level": 4},
            ]
        )
        policy = MemoryPolicy(query=lambda: next(states), check_seconds=0.02)
        with patch("voice_minutes.integrations.os.killpg", wraps=os.killpg) as kill:
            with self.assertRaises(Retryable) as error:
                run_private(
                    [sys.executable, "-c", "import time;time.sleep(5)"],
                    timeout=2,
                    memory_policy=policy,
                )
            self.assertEqual(error.exception.code, "resource_memory_pressure")
            kill.assert_called_once()

    def test_monitor_failure_cleans_up_running_process(self) -> None:
        """Given 監視が例外、When 実行中、Then 子プロセスを残さない。"""
        calls = 0

        def query() -> MemoryStatus:
            """開始後の監視失敗を再現する。"""
            nonlocal calls
            calls += 1
            if calls > 1:
                raise RuntimeError("synthetic monitor failure")
            return {"free_percent": 40, "pressure_level": 1}

        policy = MemoryPolicy(query=query, check_seconds=0.02)
        with patch("voice_minutes.integrations.os.killpg", wraps=os.killpg) as kill:
            with self.assertRaises(RuntimeError):
                run_private(
                    [sys.executable, "-c", "import time;time.sleep(5)"],
                    timeout=2,
                    memory_policy=policy,
                )
            kill.assert_called_once()

    def test_normal_asr_uses_the_resource_policy(self) -> None:
        """Given 通常ASR、When 空き不足、Then Minutes起動を待つ。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = Config(root / "inbox", root / "data", root / "logs")
            (cfg.data / "audio").mkdir(parents=True)
            (cfg.data / "transcripts").mkdir()
            policy = MemoryPolicy(
                query=lambda: {"free_percent": 13, "pressure_level": 1}
            )
            with (
                patch.object(MemoryPolicy, "for_config", return_value=policy),
                patch.object(LocalASR, "probe", return_value=1),
            ):
                with self.assertRaises(Retryable) as error:
                    LocalASR(cfg)(cfg.data / "audio" / "sample.wav")
                self.assertEqual(error.exception.code, "resource_memory_pressure")


class MinutesProcessBoundaryTests(unittest.TestCase):
    """新Minutes経路でも子孫停止と資源待機の契約を維持する。"""

    def test_minutes_child_and_grandchild_are_stopped(self) -> None:
        """Given 子孫を持つMinutes、When 時間切れ、Then プロセス群を止める。"""
        from voice_minutes.clients.processes import run_private as minutes_run
        from voice_minutes.models.job import Retryable as PublicRetryable

        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "grandchild-finished"
            grandchild = f"import time; from pathlib import Path; time.sleep(0.5); Path({str(marker)!r}).touch()"
            command = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c'," + repr(grandchild) + "]); time.sleep(5)"
            with self.assertRaises(PublicRetryable) as error:
                minutes_run([sys.executable, "-c", command], timeout=0.15)
            self.assertEqual(error.exception.code, "command_timeout")
            time.sleep(0.6)
            self.assertFalse(marker.exists())

    def test_minutes_resource_pressure_is_delayed_without_process_start(self) -> None:
        """Given 開始資源不足、When Minutes起動、Then 300秒待ち、子を起動しない。"""
        from voice_minutes.clients.processes import run_private as minutes_run
        policy = MemoryPolicy(query=lambda: {"free_percent": 5, "pressure_level": 4})
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "started"
            with self.assertRaises(Retryable) as error:
                minutes_run([sys.executable, "-c", f"open({str(marker)!r},'w').close()"], timeout=1, memory_policy=policy)
            self.assertGreaterEqual(error.exception.delay, 300)
            self.assertFalse(marker.exists())

    def test_minutes_resource_unknown_stops_running_group(self) -> None:
        """Given 実行中の資源状態不明、When 監視、Then 子孫停止して300秒待つ。"""
        from voice_minutes.clients.processes import run_private as minutes_run
        calls = 0

        def query() -> MemoryStatus:
            """開始後に監視不能を再現する。"""
            nonlocal calls
            calls += 1
            if calls > 1:
                raise Retryable("resource_memory_status_unavailable", delay=300)
            return {"free_percent": 50, "pressure_level": 1}

        with patch("voice_minutes.clients.processes.os.killpg", wraps=os.killpg) as kill:
            with self.assertRaises(Retryable) as error:
                minutes_run([sys.executable, "-c", "import time;time.sleep(5)"], timeout=2, memory_policy=MemoryPolicy(query=query, check_seconds=0.02))
            self.assertGreaterEqual(error.exception.delay, 300)
            kill.assert_called_once()

    def test_exited_minutes_parent_does_not_leave_grandchild_running(self) -> None:
        """Given 親だけ終了してpipeを子が保持、When 時間切れ、Then 子孫も停止する。"""
        from voice_minutes.clients.processes import run_private as minutes_run
        started = time.monotonic()
        command = "import subprocess,sys;subprocess.Popen([sys.executable,'-c','import time;time.sleep(1.5)'])"
        with self.assertRaises(Retryable):
            minutes_run([sys.executable, "-c", command], timeout=0.1)
        self.assertLess(time.monotonic() - started, 0.8)

    def test_exited_minutes_parent_stops_detached_stdio_grandchild(self) -> None:
        """Given 子の入出力がDEVNULL、When 親が正常または異常終了、Then 子孫も停止する。"""
        from voice_minutes.clients.processes import run_private as minutes_run

        for exit_code in (0, 7):
            with self.subTest(exit_code=exit_code), tempfile.TemporaryDirectory() as temp:
                marker = Path(temp) / "grandchild-finished"
                pid_file = Path(temp) / "parent-pid"
                grandchild = f"import time;from pathlib import Path;time.sleep(0.4);Path({str(marker)!r}).touch()"
                command = (
                    "import os,subprocess,sys;from pathlib import Path;"
                    f"Path({str(pid_file)!r}).write_text(str(os.getpid()));"
                    "subprocess.Popen([sys.executable,'-c'," + repr(grandchild) + "],"
                    "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);"
                    f"print('synthetic-success');sys.exit({exit_code})"
                )
                try:
                    if exit_code:
                        with self.assertRaises(Retryable) as error:
                            minutes_run([sys.executable, "-c", command], timeout=2)
                        self.assertEqual(error.exception.code, "command_exit_7")
                    else:
                        self.assertEqual(minutes_run([sys.executable, "-c", command], timeout=2).strip(), "synthetic-success")
                    time.sleep(0.6)
                    self.assertFalse(marker.exists())
                finally:
                    if pid_file.exists():
                        try:
                            os.killpg(int(pid_file.read_text()), 9)
                        except ProcessLookupError:
                            pass
