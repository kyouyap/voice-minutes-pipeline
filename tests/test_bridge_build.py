import json
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from scripts.build_minutes_bridge import build_bridge, verified_bridge
except ImportError:
    build_bridge = verified_bridge = None


class BridgeBuildTests(unittest.TestCase):
    def test_build_receipt_detects_replaced_executable(self):
        self.assertIsNotNone(build_bridge, 'reproducible bridge builder is missing')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / 'source/Cargo.toml'
            manifest.parent.mkdir()
            manifest.write_text('[package]\nname="fixture"\n')
            manifest.with_name('Cargo.lock').write_text('locked dependencies')
            cargo = root / 'cargo'
            cargo.write_text(f'#!{sys.executable}\nimport sys,pathlib\n'
                             'if "--version" in sys.argv: print("cargo 1.99.1 (fixture)")\n'
                             'else:\n'
                             ' p=pathlib.Path(sys.argv[sys.argv.index("--manifest-path")+1]).parent/"target/release/vmp-minutes-bridge"\n'
                             ' p.parent.mkdir(parents=True);p.write_bytes(b"binary fixture")\n')
            cargo.chmod(0o700)
            rustc = root / 'rustc'
            rustc.write_text(f'#!{sys.executable}\nprint("rustc 1.99.1 (fixture)")\n')
            rustc.chmod(0o700)
            dest = build_bridge(root / 'data', cargo=cargo, rustc=rustc, manifest=manifest)
            self.assertEqual(verified_bridge(root / 'data'), dest)
            dest.write_bytes(b'replaced')
            with self.assertRaisesRegex(ValueError, 'hash'):
                verified_bridge(root / 'data')

    def test_wrong_compiler_stops_before_build(self):
        self.assertIsNotNone(build_bridge, 'reproducible bridge builder is missing')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            compiler = root / 'rustc'
            compiler.write_text('#!/bin/sh\nprintf "rustc 1.84.0"\n')
            compiler.chmod(0o700)
            with self.assertRaisesRegex(ValueError, 'toolchain'):
                build_bridge(root / 'data', cargo=root / 'absent-cargo', rustc=compiler)
            self.assertFalse((root / 'data').exists())
