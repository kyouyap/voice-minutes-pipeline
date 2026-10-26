"""Exercise launchd lifecycle failures without changing the real login session."""

import contextlib
import io
import subprocess
import unittest
from unittest.mock import patch

from voice_minutes.cli import service


class ServiceTests(unittest.TestCase):
    def run_service(self, action, *, loaded=True, failures=(), kill_code=0):
        calls = []
        pending = iter(failures)

        def launchctl(command, **kwargs):
            calls.append(command[1:])
            operation = command[1]
            code = 0
            if operation == "print":
                code = 0 if loaded else 113
            elif operation == "bootstrap":
                code = next(pending, 0)
            elif operation == "kill":
                code = kill_code
            return subprocess.CompletedProcess(command, code, "", "")

        with (
            patch(
                "voice_minutes.clients.maintenance.subprocess.run",
                side_effect=launchctl,
            ),
            patch("voice_minutes.clients.maintenance.time.sleep") as sleep,
            patch("voice_minutes.clients.maintenance.Path.is_file", return_value=True),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            code = service(action)
        return code, calls, sleep

    def test_restart_retains_registration_and_allows_child_cleanup(self):
        code, calls, _ = self.run_service("restart")
        self.assertEqual(code, 0)
        self.assertIn("kill", [call[0] for call in calls])
        self.assertIn("SIGTERM", next(call for call in calls if call[0] == "kill"))
        self.assertFalse(any(call[0] in {"bootout", "bootstrap"} for call in calls))

    def test_restart_recovers_an_unregistered_service_after_transient_eio(self):
        code, calls, sleep = self.run_service(
            "restart", loaded=False, failures=[5, 5, 0]
        )
        self.assertEqual(code, 0)
        self.assertEqual(sum(call[0] == "bootstrap" for call in calls), 3)
        self.assertEqual(sleep.call_count, 2)

    def test_start_is_safe_when_the_service_is_already_registered(self):
        code, calls, _ = self.run_service("start")
        self.assertEqual(code, 0)
        self.assertFalse(
            any(call[0] in {"bootout", "bootstrap", "kill"} for call in calls)
        )

    def test_restart_of_registered_but_idle_service_starts_it(self):
        code, calls, _ = self.run_service("restart", kill_code=3)
        self.assertEqual(code, 0)
        self.assertIn("kickstart", [call[0] for call in calls])
        self.assertFalse(any("-k" in call for call in calls))

    def test_persistent_bootstrap_failure_is_bounded_and_reported(self):
        code, calls, sleep = self.run_service("start", loaded=False, failures=[5] * 100)
        self.assertEqual(code, 5)
        self.assertLessEqual(sum(call[0] == "bootstrap" for call in calls), 8)
        self.assertLessEqual(sum(call.args[0] for call in sleep.call_args_list), 30)

    def test_non_transient_failure_is_not_retried(self):
        code, calls, sleep = self.run_service("start", loaded=False, failures=[1])
        self.assertEqual(code, 1)
        self.assertEqual(sum(call[0] == "bootstrap" for call in calls), 1)
        sleep.assert_not_called()
