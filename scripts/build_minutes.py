#!/usr/bin/env python3
"""固定Minutesソースと検証済み公式共有ライブラリからローカルarchiveを作る。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "patches/minutes/upstream.json"
PINNED_COMMIT = "8f4aa2fbeea7e7563341c334949d016053403d33"


def sha256(path: Path) -> str:
    """ファイルのSHA256を返す。"""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_manifest(path: Path = MANIFEST) -> tuple[dict[str, Any], str]:
    """固定commitとpatch内容を検証して来歴と識別子を返す。"""
    manifest = json.loads(path.read_text())
    if manifest["commit"] != PINNED_COMMIT:
        raise ValueError("Minutes commit mismatch")
    patches = manifest["patches"]
    if not patches or len(set(patches)) != len(patches):
        raise ValueError("Invalid patch list")
    digests = {}
    for name in patches:
        patch = path.parent / name
        if Path(name).name != name or patch.is_symlink() or not patch.is_file():
            raise ValueError("Invalid patch path")
        digests[name] = sha256(patch)
        if digests[name] != manifest.get("patch_sha256", {}).get(name):
            raise ValueError("Minutes patch digest mismatch")
    identity = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    return manifest, identity


def build_minutes(
    output: Path, work: Path, official_archive: Path | None = None
) -> Path:
    """隔離作業先へ取得・適用・ビルドし、archiveと来歴を保存する。

    Args:
        output: 新規archiveの保存先。
        work: 存在しないGit管理外の作業ディレクトリ。
        official_archive: 同版公式のSHA検証対象archive。

    Returns:
        作成したarchiveの絶対パス。
    """
    if __package__ in {None, ""}:
        sys.path.insert(0, str(ROOT))
    from scripts import install

    manifest, identity = read_manifest()
    output = output.resolve()
    work = work.resolve()
    if output.exists() or Path(str(output) + ".build.json").exists() or work.exists():
        raise ValueError("Build output/work already exists")
    for artifact in (work, output):
        if subprocess.run(
            ["git", "check-ignore", "--quiet", str(artifact)], cwd=ROOT
        ).returncode:
            raise ValueError("Build work and output must be Git-ignored")
    work.mkdir(parents=True)
    libraries = work / "official"
    if official_archive is None:
        installed = install.install_minutes(work / "official-home")
        shutil.copytree(installed.parent, libraries)
    else:
        install.unpack_minutes(official_archive, libraries, install.MINUTES_SHA256)
    source = work / "source"
    subprocess.run(
        ["git", "clone", "--no-checkout", manifest["repository"], str(source)],
        check=True,
    )
    subprocess.run(
        ["git", "checkout", "--detach", manifest["commit"]], cwd=source, check=True
    )
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=source, text=True
    ).strip()
    if commit != PINNED_COMMIT:
        raise ValueError("Minutes source commit mismatch")
    for name in manifest["patches"]:
        subprocess.run(
            ["git", "apply", "--check", str(MANIFEST.parent / name)],
            cwd=source,
            check=True,
        )
        subprocess.run(
            ["git", "apply", str(MANIFEST.parent / name)], cwd=source, check=True
        )
    subprocess.run(["git", "diff", "--check"], cwd=source, check=True)
    env = {
        **os.environ,
        "CARGO_BUILD_JOBS": "2",
        "CARGO_INCREMENTAL": "0",
        "VMP_MINUTES_PATCH_DIGEST": identity,
    }
    command = [
        "cargo",
        "build",
        "--locked",
        "--release",
        "-p",
        "minutes-cli",
        "--features",
        ",".join(manifest["build_features"]),
        "--target",
        "aarch64-apple-darwin",
    ]
    subprocess.run(command, cwd=source, env=env, check=True)
    stage = work / "minutes-macos-arm64-sherpa"
    stage.mkdir()
    shutil.copy2(
        source / "target/aarch64-apple-darwin/release/minutes", stage / "minutes"
    )
    for name in sorted(install.MINUTES_FILES - {"minutes"}):
        shutil.copy2(libraries / name, stage / name)
    for args in (["--version"], ["process", "--help"], ["get", "--help"]):
        subprocess.run(
            [str(stage / "minutes"), *args], cwd=work, check=True, capture_output=True
        )
    subprocess.run(
        [
            sys.executable,
            str(source / "scripts/verify_sherpa_plugin_loads.py"),
            str(stage / "libminutes_sherpa.dylib"),
        ],
        cwd=work,
        check=True,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as pending:
        pending_path = Path(pending.name)
    try:
        with tarfile.open(pending_path, "w:gz") as archive:
            for name in sorted(install.MINUTES_FILES):
                archive.add(stage / name, arcname=stage.name + "/" + name)
        pending_path.replace(output)
    finally:
        pending_path.unlink(missing_ok=True)
    provenance = {
        **manifest,
        "patch_digest": identity,
        "archive_sha256": sha256(output),
        "official_archive_sha256": install.MINUTES_SHA256,
        "build_command": command,
        "rustc": subprocess.check_output(["rustc", "-Vv"], cwd=source, text=True),
        "cargo": subprocess.check_output(["cargo", "-V"], cwd=source, text=True),
    }
    Path(str(output) + ".build.json").write_text(
        json.dumps(provenance, indent=2) + "\n"
    )
    return output


def main() -> None:
    """コマンド引数からローカルビルドを実行する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--work", type=Path, default=ROOT / ".runtime/minutes-local-build"
    )
    parser.add_argument("--official-archive", type=Path)
    args = parser.parse_args()
    print(build_minutes(args.output, args.work, args.official_archive))


if __name__ == "__main__":
    main()
