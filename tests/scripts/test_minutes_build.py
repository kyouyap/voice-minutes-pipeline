"""Minutes の固定ソースとパッチのビルドを検証する。"""

import json
from pathlib import Path
import tempfile
import unittest

from scripts import build_minutes


class MinutesBuildTests(unittest.TestCase):
    def test_manifest_rejects_changed_patch(self) -> None:
        """Given 改変patch When 検証 Then digest不一致で拒否する。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "one.patch").write_text("changed")
            (root / "upstream.json").write_text(
                json.dumps(
                    {
                        "commit": "8f4aa2fbeea7e7563341c334949d016053403d33",
                        "patches": ["one.patch"],
                        "patch_sha256": {"one.patch": "0" * 64},
                    }
                )
            )
            with self.assertRaisesRegex(ValueError, "patch"):
                build_minutes.read_manifest(root / "upstream.json")

    def test_manifest_rejects_external_patch_path(self) -> None:
        """Given 外部path When 検証 Then 読み込まず拒否する。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "upstream.json").write_text(
                json.dumps(
                    {
                        "commit": "8f4aa2fbeea7e7563341c334949d016053403d33",
                        "patches": ["../outside.patch"],
                        "patch_sha256": {},
                    }
                )
            )
            with self.assertRaisesRegex(ValueError, "patch"):
                build_minutes.read_manifest(root / "upstream.json")

    def test_manifest_rejects_symlink_patch(self) -> None:
        """Given symlink When 検証 Then 外部ファイルを拒否する。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "real").write_text("patch")
            (root / "one.patch").symlink_to(root / "real")
            (root / "upstream.json").write_text(
                json.dumps(
                    {
                        "commit": build_minutes.PINNED_COMMIT,
                        "patches": ["one.patch"],
                    }
                )
            )
            with self.assertRaisesRegex(ValueError, "patch"):
                build_minutes.read_manifest(root / "upstream.json")

    def test_manifest_rejects_unpinned_commit(self) -> None:
        """Given 別commit When 検証 Then ビルド前に拒否する。"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "upstream.json"
            path.write_text(json.dumps({"commit": "f" * 40}))
            with self.assertRaisesRegex(ValueError, "commit"):
                build_minutes.read_manifest(path)

    def test_failed_fake_build_preserves_existing_install(self) -> None:
        """Given ビルド失敗 When 実行 Then 既存binaryとdylibを保つ。"""
        import subprocess
        from unittest.mock import patch
        from scripts import install
        from tests.scripts.test_install import InstallTests

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, digest = InstallTests().archive(root)
            existing = root / "installed"
            existing.mkdir()
            for name in install.MINUTES_FILES:
                (existing / name).write_bytes(b"original")
            commands = []

            def fake_run(command, **kwargs):
                """取得とcargoを代替し、cargo失敗を再現する。"""
                commands.append(command)
                if command[:2] == ["git", "clone"]:
                    Path(command[-1]).mkdir()
                if command[0] == "cargo":
                    raise subprocess.CalledProcessError(1, command)
                return subprocess.CompletedProcess(command, 0)

            with (
                patch.object(build_minutes.subprocess, "run", side_effect=fake_run),
                patch.object(
                    build_minutes.subprocess,
                    "check_output",
                    return_value=build_minutes.PINNED_COMMIT,
                ),
                patch.object(install, "MINUTES_SHA256", digest),
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    build_minutes.build_minutes(
                        root / "result.tar.gz", root / "work", archive
                    )
            self.assertTrue(
                any(
                    command[0] == "cargo" and "--locked" in command
                    for command in commands
                )
            )
            self.assertFalse((root / "result.tar.gz").exists())
            for name in install.MINUTES_FILES:
                self.assertEqual((existing / name).read_bytes(), b"original")

    def test_fake_build_packages_four_files_and_provenance(self) -> None:
        """Given 代替cargo When ビルド Then 4ファイルと来歴を保存する。"""
        import subprocess
        from unittest.mock import patch
        from scripts import install
        from tests.scripts.test_install import InstallTests
        import tarfile

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            official, digest = InstallTests().archive(root)

            def fake_run(command, **kwargs):
                """外部取得を代替し、生成binaryだけを用意する。"""
                if any("verify_sherpa_plugin_loads.py" in str(arg) for arg in command):
                    import sys

                    self.assertEqual(command[0], sys.executable)
                if command[:2] == ["git", "clone"]:
                    Path(command[-1]).mkdir()
                if command[0] == "cargo":
                    binary = (
                        kwargs["cwd"] / "target/aarch64-apple-darwin/release/minutes"
                    )
                    binary.parent.mkdir(parents=True)
                    binary.write_bytes(b"local binary")
                    self.assertEqual(kwargs["env"]["CARGO_BUILD_JOBS"], "2")
                    self.assertEqual(kwargs["env"]["CARGO_INCREMENTAL"], "0")
                return subprocess.CompletedProcess(command, 0)

            with (
                patch.object(build_minutes.subprocess, "run", side_effect=fake_run),
                patch.object(
                    build_minutes.subprocess,
                    "check_output",
                    return_value=build_minutes.PINNED_COMMIT,
                ),
                patch.object(install, "MINUTES_SHA256", digest),
            ):
                output = build_minutes.build_minutes(
                    root / "result.tar.gz", root / "work", official
                )
            with tarfile.open(output) as archive:
                self.assertEqual(
                    set(archive.getnames()),
                    {
                        "minutes-macos-arm64-sherpa/" + name
                        for name in install.MINUTES_FILES
                    },
                )
            record = json.loads(Path(str(output) + ".build.json").read_text())
            self.assertEqual(record["archive_sha256"], build_minutes.sha256(output))
            self.assertEqual(record["official_archive_sha256"], digest)
            self.assertEqual(record["commit"], build_minutes.PINNED_COMMIT)
