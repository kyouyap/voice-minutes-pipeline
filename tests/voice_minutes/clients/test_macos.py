"""Verify the actual Darwin I/O policy in a child, without downloading user data."""

import subprocess
import sys
import unittest


@unittest.skipUnless(sys.platform == "darwin", "Darwin kernel API")
class MaterializationTests(unittest.TestCase):
    def test_background_default_can_download_after_explicit_opt_in(self):
        code = """
import ctypes
from voice_minutes.macos import enable_icloud_downloads
lib = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
assert lib.setiopolicy_np(3, 0, 1) == 0
assert lib.getiopolicy_np(3, 0) == 1
before, after = enable_icloud_downloads()
assert before == 1 and after == 2, (before, after)
assert lib.getiopolicy_np(3, 0) == 2
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
