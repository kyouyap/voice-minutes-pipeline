"""Installer regression tests: verified binaries and a project-local uv environment."""

import hashlib
import io
import os
from pathlib import Path
import plistlib
import tarfile
import tempfile
import unittest
import shutil
from unittest.mock import patch

from scripts import install


class InstallTests(unittest.TestCase):
    def test_worker_plist_uses_standard_policy_and_preserves_its_execution_boundary(
        self,
    ) -> None:
        """Given 架空HOME / When plist生成 / Then 標準優先度と専用実行先を保持する。"""
        home = Path("/synthetic/home")
        python = Path("/synthetic/repository/.venv/bin/python")
        binaries = {"minutes": "/synthetic/tools/minutes"}

        _, _, definition = install.render(home, python, binaries)
        plist = plistlib.loads(plistlib.dumps(definition))

        assert plist["ProcessType"] == "Standard"
        assert plist["Label"] == install.LABEL
        assert plist["ProgramArguments"] == [
            str(python),
            "-m",
            "voice_minutes",
            "--config",
            str(home / "Library/Application Support/voice-minutes-pipeline/config.toml"),
            "run",
        ]
        assert plist["WorkingDirectory"] == str(install.ROOT)
        assert plist["EnvironmentVariables"]["HOME"] == str(home)
        assert plist["Umask"] == 0o077

    def archive(self, root, *, link=False):
        archive = root / "minutes.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for name in [
                "minutes",
                "libminutes_sherpa.dylib",
                "libsherpa-onnx-c-api.dylib",
                "libonnxruntime.dylib",
            ]:
                info = tarfile.TarInfo("minutes-macos-arm64-sherpa/" + name)
                data = b"test binary"
                info.mode = 0o755
                if link and name == "minutes":
                    info.type = tarfile.SYMTYPE
                    info.linkname = "../../outside"
                else:
                    info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return archive, hashlib.sha256(archive.read_bytes()).hexdigest()

    def test_complete_verified_cli_keeps_companion_libraries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, digest = self.archive(root)
            binary = install.unpack_minutes(archive, root / "tools/0.30.10", digest)
            self.assertEqual(binary.read_bytes(), b"test binary")
            self.assertTrue(os.access(binary, os.X_OK))
            self.assertTrue((binary.parent / "libonnxruntime.dylib").is_file())

    def test_corrupt_download_never_replaces_an_existing_install(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, _ = self.archive(root)
            target = root / "tools/0.30.10"
            target.mkdir(parents=True)
            (target / "minutes").write_text("working version")
            with self.assertRaisesRegex(SystemExit, "SHA256"):
                install.unpack_minutes(archive, target, "0" * 64)
            self.assertEqual((target / "minutes").read_text(), "working version")

    def test_archive_links_cannot_write_outside_the_tool_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, digest = self.archive(root, link=True)
            with self.assertRaises(SystemExit):
                install.unpack_minutes(archive, root / "tools/0.30.10", digest)
            self.assertFalse((root / "tools/0.30.10").exists())

    def test_uv_ignores_an_unrelated_active_environment(self):
        with tempfile.TemporaryDirectory(prefix="uv 日本語 ") as temp:
            root = Path(temp).resolve()
            uv = root / "uv"
            uv.write_text(
                '#!/bin/sh\n[ "$1" = sync ] && [ "$2" = --locked ] || exit 7\n[ "$UV_PROJECT_ENVIRONMENT" = "$PWD/.venv" ] || exit 8\nmkdir -p "$UV_PROJECT_ENVIRONMENT/bin"\ntouch "$UV_PROJECT_ENVIRONMENT/bin/python"\n'
            )
            uv.chmod(0o700)
            with (
                patch.object(install, "ROOT", root),
                patch.dict(
                    os.environ,
                    {
                        "UV_PROJECT_ENVIRONMENT": "/unrelated",
                        "VIRTUAL_ENV": "/unrelated",
                    },
                ),
            ):
                python = install.sync_environment(str(uv))
            self.assertEqual(python, root / ".venv/bin/python")
            self.assertTrue(python.is_file())

    def test_minutes_install_downloads_a_binary_without_invoking_a_build(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, digest = self.archive(root)

            def download(command, **kwargs):
                if command[0] != "/usr/bin/curl":
                    self.fail(
                        "Minutes installation must not invoke brew/cargo/compiler"
                    )
                shutil.copyfile(archive, command[command.index("--output") + 1])

            with (
                patch.object(install.subprocess, "run", side_effect=download),
                patch.object(install.platform, "machine", return_value="arm64"),
                patch.object(install, "MINUTES_SHA256", digest),
            ):
                binary = install.install_minutes(root / "home")
            self.assertTrue(binary.is_file())
            self.assertTrue((binary.parent / "libminutes_sherpa.dylib").is_file())

    def test_verified_homebrew_download_is_reused_without_network(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, digest = self.archive(root)
            downloads = root / "home/Library/Caches/Homebrew/downloads"
            downloads.mkdir(parents=True)
            shutil.copyfile(
                archive, downloads / "cached--minutes-macos-arm64-sherpa-shared.tar.gz"
            )
            with (
                patch.object(
                    install.subprocess,
                    "run",
                    side_effect=AssertionError(
                        "cached archive must not require a network download"
                    ),
                ),
                patch.object(install.platform, "machine", return_value="arm64"),
                patch.object(install, "MINUTES_SHA256", digest),
            ):
                binary = install.install_minutes(root / "home")
            self.assertTrue(binary.is_file())

    def test_invalid_patch_digest_preserves_installed_minutes(self) -> None:
        """Given 不正patch When ローカル導入 Then 稼働binaryを保つ。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, digest = self.archive(root)
            installed_binary = (
                root
                / "home/Library/Application Support/voice-minutes-pipeline/tools/minutes/0.30.10/minutes"
            )
            installed_binary.parent.mkdir(parents=True)
            original_binary = b"working binary"
            installed_binary.write_bytes(original_binary)
            (Path(str(archive) + ".build.json")).write_text('{"patch_digest":"bad"}')
            with self.assertRaises((ValueError, SystemExit)):
                install.install_local_minutes(root / "home", archive, digest)
            assert installed_binary.read_bytes() == original_binary

    def test_archive_only_install_preserves_configuration(self) -> None:
        """Given 設定済みHOME When archive導入 Then 設定とLaunchAgentを保つ。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, digest = self.archive(root)
            config_path = (
                root
                / "home/Library/Application Support/voice-minutes-pipeline/config.toml"
            )
            config_path.parent.mkdir(parents=True)
            original_config = b"existing = true\n"
            config_path.write_bytes(original_config)
            previous = config_path.parent / "tools/minutes/0.30.10"
            previous.mkdir(parents=True)
            for name in install.MINUTES_FILES:
                (previous / name).write_bytes(b"previous official bytes")
            from scripts import build_minutes

            manifest, patch_digest = build_minutes.read_manifest()
            import json

            Path(str(archive) + ".build.json").write_text(
                json.dumps(
                    {
                        "commit": manifest["commit"],
                        "patch_digest": patch_digest,
                        "patch_sha256": manifest["patch_sha256"],
                        "archive_sha256": digest,
                    }
                )
            )
            with patch.object(install.subprocess, "run") as run:
                run.return_value.stdout = "minutes 0.30.10-vmp." + patch_digest
                binary = install.install_local_minutes(root / "home", archive, digest)
            self.assertTrue(binary.is_file())
            assert config_path.read_bytes() == original_config
            for name in install.MINUTES_FILES:
                self.assertEqual(
                    (previous / name).read_bytes(), b"previous official bytes"
                )
            self.assertFalse((root / "home/Library/LaunchAgents").exists())

    def test_external_archive_member_is_rejected(self) -> None:
        """Given 外部path入りarchive When 展開 Then 外部へ書き込まない。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "external.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                info = tarfile.TarInfo("../outside")
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            with self.assertRaisesRegex(SystemExit, "layout"):
                install.unpack_minutes(archive, root / "tools", digest)
            self.assertFalse((root / "outside").exists())
