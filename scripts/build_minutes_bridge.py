#!/usr/bin/env python3
"""Build only the pinned Minutes adapter using a project-specific Rust toolchain."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MINUTES_REV = "8f4aa2fbeea7e7563341c334949d016053403d33"
RUST_VERSION = "1.99.1"


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build_bridge(data, *, cargo=None, rustc=None, manifest=None):
    data = Path(data)
    tool = data / "tools/rust"
    cargo = cargo or tool / "cargo/bin/cargo"
    rustc = rustc or tool / "cargo/bin/rustc"
    manifest = manifest or ROOT / "native/minutes-bridge/Cargo.toml"
    env = {
        **os.environ,
        "RUSTUP_HOME": str(tool / "rustup"),
        "CARGO_HOME": str(tool / "cargo"),
    }
    version = subprocess.run(
        [str(rustc), "--version"], env=env, check=True, text=True, capture_output=True
    ).stdout.strip()
    if not version.startswith(f"rustc {RUST_VERSION} "):
        raise ValueError("bridge_toolchain_version_mismatch")
    subprocess.run(
        [
            str(cargo),
            "build",
            "--release",
            "--locked",
            "--manifest-path",
            str(manifest),
        ],
        env=env,
        check=True,
    )
    binary = manifest.parent / "target/release/vmp-minutes-bridge"
    target = data / "tools/minutes-bridge" / MINUTES_REV
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    installed = target / binary.name
    shutil.copy2(binary, installed)
    installed.chmod(0o700)
    for name in ("NOTICE.md", "LICENSE-Minutes"):
        shutil.copy2(ROOT / "native/minutes-bridge" / name, target / name)
    # ORT is statically linked in the pinned build; the receipt protects the installed artifact.
    receipt = {
        "minutes_revision": MINUTES_REV,
        "rustc": version,
        "binary": str(installed),
        "binary_sha256": digest(installed),
        "cargo_lock_sha256": digest(manifest.with_name("Cargo.lock")),
    }
    (target / "build.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return installed


def verified_bridge(data):
    receipt_path = Path(data) / "tools/minutes-bridge" / MINUTES_REV / "build.json"
    receipt = json.loads(receipt_path.read_text())
    binary = receipt_path.with_name("vmp-minutes-bridge")
    if (
        receipt["minutes_revision"] != MINUTES_REV
        or digest(binary) != receipt["binary_sha256"]
    ):
        raise ValueError("minutes_bridge_hash_mismatch")
    return binary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    print(build_bridge(args.data))
