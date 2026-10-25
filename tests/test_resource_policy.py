import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from voice_minutes.integrations import run_private
from voice_minutes.pipeline import Retryable, Config, Pipeline
from voice_minutes.integrations import LocalASR
from voice_minutes.minutes_bridge import MinutesBridge

try:
    from voice_minutes.resource_policy import MemoryPolicy
except ImportError:
    MemoryPolicy = None


class ResourcePolicyTests(unittest.TestCase):
    def policy(self, query):
        self.assertIsNotNone(MemoryPolicy)
        return MemoryPolicy(
            query=query, check_seconds=0.02, start_percent=20, running_percent=15
        )

    def test_low_memory_never_starts_the_speech_process(self):
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "started"
            policy = self.policy(lambda: {"free_percent": 13, "pressure_level": 1})
            with self.assertRaises(Retryable) as error:
                run_private(
                    [sys.executable, "-c", f'open({str(marker)!r},"w").close()'],
                    timeout=2,
                    memory_policy=policy,
                )
            self.assertEqual(error.exception.code, "resource_memory_pressure")
            self.assertFalse(marker.exists())

    def test_memory_pressure_during_inference_kills_its_process_group(self):
        states = iter(
            [
                {"free_percent": 40, "pressure_level": 1},
                {"free_percent": 8, "pressure_level": 4},
            ]
        )
        policy = self.policy(lambda: next(states))
        with patch(
            "voice_minutes.integrations.os.killpg", wraps=__import__("os").killpg
        ) as kill:
            with self.assertRaises(Retryable) as error:
                run_private(
                    [sys.executable, "-c", "import time;time.sleep(5)"],
                    timeout=2,
                    memory_policy=policy,
                )
            self.assertEqual(error.exception.code, "resource_memory_pressure")
            kill.assert_called_once()

    def test_resource_waits_do_not_exhaust_the_normal_retry_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = Config(root / "inbox", root / "data", root / "logs", max_attempts=2)

            def defer(_):
                raise Retryable("resource_memory_pressure", delay=300)

            p = Pipeline(cfg, defer, None, None)
            self.addCleanup(p.state.close)
            with p.state.db:
                p.state.db.execute(
                    "INSERT INTO jobs(id,audio,recorded_at,visibility) VALUES('r','r.wav','2026-10-25','normal')"
                )
            for i in range(5):
                p.tick(i * 301)
            row = p.state.rows()[0]
            self.assertEqual(row["blocked"], 0)
            self.assertEqual(row["attempts"], 0)

    def test_monitor_failure_cannot_leave_an_inference_process_running(self):
        calls = []

        def query():
            calls.append(True)
            if len(calls) > 1:
                raise RuntimeError("monitor unavailable")
            return {"free_percent": 40, "pressure_level": 1}

        policy = self.policy(query)
        with patch(
            "voice_minutes.integrations.os.killpg", wraps=__import__("os").killpg
        ) as kill:
            with self.assertRaises(RuntimeError):
                run_private(
                    [sys.executable, "-c", "import time;time.sleep(5)"],
                    timeout=2,
                    memory_policy=policy,
                )
            kill.assert_called_once()

    def test_speech_and_native_models_use_the_resource_policy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = Config(root / "inbox", root / "data", root / "logs")
            (cfg.data / "audio").mkdir(parents=True)
            (cfg.data / "transcripts").mkdir()
            policy = self.policy(lambda: {"free_percent": 13, "pressure_level": 1})
            with (
                patch.object(MemoryPolicy, "for_config", return_value=policy),
                patch.object(LocalASR, "probe", return_value=1),
            ):
                with self.assertRaises(Retryable) as error:
                    LocalASR(cfg)(cfg.data / "audio" / "sample.wav")
                self.assertEqual(error.exception.code, "resource_memory_pressure")
                for operation in ("analyze", "enroll"):
                    with self.assertRaises(Retryable) as error:
                        MinutesBridge(cfg)._request("normal", op=operation)
                    self.assertEqual(error.exception.code, "resource_memory_pressure")
