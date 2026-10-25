"""Installer regression tests: verified binaries and a project-local uv environment."""

import hashlib
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
import shutil
from unittest.mock import patch

from scripts import install


class InstallTests(unittest.TestCase):
    def test_update_downloads_the_configured_speech_model_without_downgrading(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            config = data / "minutes-config.toml"
            config.write_text('[transcription]\nmodel="large-v3"\n')
            calls = []
            with patch.object(
                install.subprocess,
                "run",
                side_effect=lambda args, **kw: calls.append((args, kw)),
            ):
                install.setup_speech_model(data, "minutes-test")
            self.assertEqual(
                calls[0][0],
                ["minutes-test", "setup", "--model", "large-v3", "--download-only"],
            )
            self.assertEqual(config.read_text(), '[transcription]\nmodel="large-v3"\n')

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
