#!/usr/bin/env python3
"""One-time local installation. No sudo; no Minutes bundled services."""

from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LABEL = "local.voice-minutes-pipeline"
MINUTES_VERSION = "0.30.10"
MINUTES_URL = f"https://github.com/silverstein/minutes/releases/download/v{MINUTES_VERSION}/minutes-macos-arm64-sherpa-shared.tar.gz"
# Official silverstein/homebrew-tap Formula/minutes.rb sherpa-plugin resource.
MINUTES_SHA256 = "a84222cea047b77141cb473216570abf4e4eb34e1336fd21a72e901f301656df"
MINUTES_FILES = {
    "minutes",
    "libminutes_sherpa.dylib",
    "libsherpa-onnx-c-api.dylib",
    "libonnxruntime.dylib",
}


def sync_environment(uv):
    """Never install into the caller's active or system environment."""
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(ROOT / ".venv")}
    env.pop("VIRTUAL_ENV", None)
    subprocess.run(
        [uv, "sync", "--locked", "--project", str(ROOT)],
        cwd=ROOT,
        env=env,
        check=True,
    )
    return ROOT / ".venv/bin/python"


def unpack_minutes(archive, target, expected_sha):
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != expected_sha:
        raise SystemExit(
            "Minutes SHA256 mismatch; nothing installed. Retry the download."
        )
    prefix = "minutes-macos-arm64-sherpa/"
    with tarfile.open(archive, "r:gz") as tar:
        members = [m for m in tar.getmembers() if not m.isdir()]
        expected = {prefix + name for name in MINUTES_FILES}
        if (
            {m.name for m in members} != expected
            or len(members) != len(expected)
            or any(not m.isfile() or m.size > 512 * 1024 * 1024 for m in members)
        ):
            raise SystemExit("Unexpected Minutes archive layout; nothing installed.")
        if target.exists():
            raise SystemExit(f"Minutes destination already exists: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".minutes-", dir=target.parent) as temp:
            payload = Path(temp) / "payload"
            payload.mkdir()
            for member in members:
                dest = payload / member.name.removeprefix(prefix)
                with tar.extractfile(member) as source, dest.open("wb") as output:
                    shutil.copyfileobj(source, output)
                dest.chmod(0o700 if dest.name == "minutes" else 0o600)
            (payload / "archive.sha256").write_text(expected_sha + "\n")
            payload.rename(target)
    return target / "minutes"


def minutes_path(home):
    bundled = (
        home
        / "Library/Application Support/voice-minutes-pipeline/tools/minutes"
        / MINUTES_VERSION
        / "minutes"
    )
    return str(bundled) if bundled.is_file() else shutil.which("minutes")


def install_minutes(home):
    if platform.machine() != "arm64":
        raise SystemExit("The prebuilt Minutes installer requires Apple Silicon.")
    target = (
        home
        / "Library/Application Support/voice-minutes-pipeline/tools/minutes"
        / MINUTES_VERSION
    )
    # A failed formula build can still have downloaded this exact release resource.
    downloads = home / "Library/Caches/Homebrew/downloads"
    for cached in sorted(downloads.glob("*--minutes-macos-arm64-sherpa-shared.tar.gz")):
        with cached.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest == MINUTES_SHA256:
            print(
                "Reusing verified official Minutes archive from Homebrew cache",
                flush=True,
            )
            return unpack_minutes(cached, target, MINUTES_SHA256)
    print(
        f"Downloading official Minutes CLI {MINUTES_VERSION} (no source build)",
        flush=True,
    )
    with tempfile.TemporaryDirectory(prefix="vmp-minutes-") as temp:
        archive = Path(temp) / "minutes.tar.gz"
        subprocess.run(
            [
                "/usr/bin/curl",
                "--fail",
                "--location",
                "--retry",
                "3",
                "--connect-timeout",
                "20",
                "--max-time",
                "600",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--output",
                str(archive),
                MINUTES_URL,
            ],
            check=True,
        )
        return unpack_minutes(archive, target, MINUTES_SHA256)


def install_local_minutes(home: Path, archive: Path, expected_sha: str) -> Path:
    """検証済みローカルarchiveだけを別版ディレクトリへ導入する。

    設定・認証・LaunchAgentは変更しない。
    """
    if __package__ in {None, ""}:
        sys.path.insert(0, str(ROOT))
    from scripts.build_minutes import read_manifest, sha256

    manifest, identity = read_manifest()
    provenance = json.loads(Path(str(archive) + ".build.json").read_text())
    if (
        provenance.get("commit") != manifest["commit"]
        or provenance.get("patch_digest") != identity
        or provenance.get("patch_sha256") != manifest["patch_sha256"]
    ):
        raise ValueError("Minutes patch digest mismatch; nothing installed")
    if (
        provenance.get("archive_sha256") != expected_sha
        or sha256(archive) != expected_sha
    ):
        raise ValueError("Minutes archive SHA256 mismatch; nothing installed")
    parent = home / "Library/Application Support/voice-minutes-pipeline/tools/minutes"
    target = parent / (MINUTES_VERSION + "-vmp." + identity)
    if target.exists():
        raise ValueError("Minutes destination already exists")
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".local-minutes-", dir=parent) as temp:
        payload = Path(temp) / "payload"
        binary = unpack_minutes(archive, payload, expected_sha)
        version = subprocess.run(
            [str(binary), "--version"], check=True, capture_output=True, text=True
        ).stdout
        if MINUTES_VERSION + "-vmp." + identity not in version:
            raise ValueError(
                "Minutes binary patch identity mismatch; nothing installed"
            )
        shutil.copyfile(Path(str(archive) + ".build.json"), payload / "build.json")
        payload.rename(target)
    return target / "minutes"


def quoted(s):
    return json.dumps(str(s), ensure_ascii=False)


def render(
    home: Path, python: Path, binaries: dict[str, str]
) -> tuple[str, str, dict[str, object]]:
    """専用の保存先と標準実行優先度を持つ設定・サービス定義を生成する。

    Args:
        home: 導入先利用者のHOME。
        python: workerを実行する仮想環境のPython。
        binaries: 各外部コマンドの実行パス。

    Returns:
        VMP設定、Minutes設定、LaunchAgent定義の順。
    """
    data = home / "Library/Application Support/voice-minutes-pipeline"
    logs = home / "Library/Logs/voice-minutes-pipeline"
    inbox = home / "Library/Mobile Documents/com~apple~CloudDocs/minutes-inbox"
    config = (ROOT / "config.example.toml").read_text()
    replacements = {
        '"~/Library/Mobile Documents/com~apple~CloudDocs/minutes-inbox"': quoted(inbox),
        '"~/Library/Application Support/voice-minutes-pipeline"': quoted(data),
        '"~/Library/Logs/voice-minutes-pipeline"': quoted(logs),
    }
    for name, binary in binaries.items():
        replacements[f'{name}_bin = "{name}"'] = f"{name}_bin = {quoted(binary)}"
    for a, b in replacements.items():
        config = config.replace(a, b)
    minutes = f"""output_dir = {quoted(data / "transcripts")}
[transcription]
engine = "whisper"
model = "medium"
model_path = {quoted(data / "minutes/models")}
language = "ja"
vad_model = "silero-v6.2.0"
[summarization]
engine = "none"
[diarization]
engine = "none"
[daily_notes]
enabled = false
[calendar]
enabled = false
[call_detection]
enabled = false
[screen_context]
enabled = false
[voice_live]
enabled = false
allow_cloud = false
[retention]
auto_cleanup = false
cleanup_on_startup = false
[notifications]
completion_enabled = false
"""
    path_entries = list(
        dict.fromkeys(
            [str(Path(b).parent) for b in binaries.values()]
            + ["/opt/homebrew/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
        )
    )
    plist = {
        "Label": LABEL,
        "ProgramArguments": [
            str(python),
            "-m",
            "voice_minutes",
            "--config",
            str(data / "config.toml"),
            "run",
        ],
        "WorkingDirectory": str(ROOT),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        # 常駐であっても、音声変換・推論へBackgroundの強い制限を掛けない。
        "ProcessType": "Standard",
        "Umask": 0o077,
        "EnvironmentVariables": {
            "HOME": str(home),
            "PATH": ":".join(path_entries),
            "LANG": "ja_JP.UTF-8",
        },
        "StandardOutPath": str(logs / "launchd.out.log"),
        "StandardErrorPath": str(logs / "launchd.err.log"),
    }
    return config, minutes, plist


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--install-deps",
        action="store_true",
        help="Install the official prebuilt Minutes CLI; use Homebrew only for missing ffmpeg",
    )
    parser.add_argument(
        "--render-only",
        type=Path,
        help="Write preview configs to this directory; do not install",
    )
    parser.add_argument("--no-start", action="store_true")
    parser.add_argument("--minutes-only", action="store_true")
    parser.add_argument("--minutes-archive", type=Path)
    parser.add_argument("--minutes-sha256")
    parser.add_argument("--home", type=Path, help="導入先HOME（archive専用導入のみ）")
    args = parser.parse_args()
    if args.minutes_only:
        if (
            not args.minutes_archive
            or not args.minutes_sha256
            or args.install_deps
            or args.render_only
        ):
            parser.error(
                "--minutes-only requires --minutes-archive and --minutes-sha256 only"
            )
        print(
            install_local_minutes(
                args.home or Path.home(), args.minutes_archive, args.minutes_sha256
            )
        )
        return
    if args.minutes_archive or args.minutes_sha256 or args.home:
        parser.error("local archive / --home requires --minutes-only")
    home = Path.home()
    if not args.render_only:
        if sys.platform != "darwin":
            raise SystemExit("macOS required")
        uv = shutil.which("uv")
        if not uv:
            raise SystemExit(
                "uv is required. Install uv first: https://docs.astral.sh/uv/getting-started/installation/"
            )
        python = sync_environment(uv)
        if args.install_deps:
            if not minutes_path(home):
                install_minutes(home)
            if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
                if not shutil.which("brew"):
                    raise SystemExit(
                        "Install ffmpeg and ffprobe first (Homebrew is not available)."
                    )
                subprocess.run(["brew", "install", "--formula", "ffmpeg"], check=True)
        missing = [
            name
            for name in ["minutes", "codex", "ffmpeg", "ffprobe"]
            if not (minutes_path(home) if name == "minutes" else shutil.which(name))
        ]
        if missing:
            raise SystemExit(
                "Missing dependencies: "
                + ", ".join(missing)
                + ". Run --install-deps / install Codex first."
            )
        help_text = subprocess.run(
            [minutes_path(home), "process", "--help"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        if "--content-type" not in help_text:
            raise SystemExit("Update Minutes: process --content-type is required")
    else:
        python = ROOT / ".venv/bin/python"
    binaries = {
        k: shutil.which(k) or k for k in ["minutes", "codex", "ffmpeg", "ffprobe"]
    }
    binaries["minutes"] = minutes_path(home) or "minutes"
    config, minutes, plist = render(home, python, binaries)
    if args.render_only:
        dest = args.render_only
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "config.toml").write_text(config)
        (dest / "minutes-config.toml").write_text(minutes)
        (dest / (LABEL + ".plist")).write_bytes(plistlib.dumps(plist))
        print("Rendered preview:", dest)
        return
    data = home / "Library/Application Support/voice-minutes-pipeline"
    logs = home / "Library/Logs/voice-minutes-pipeline"
    inbox = home / "Library/Mobile Documents/com~apple~CloudDocs/minutes-inbox"
    if not inbox.parent.is_dir():
        raise SystemExit("Enable iCloud Drive first")
    for d in [
        data,
        logs,
        inbox,
        data / "audio",
        data / "transcripts",
        data / "summaries",
        data / "minutes_artifacts",
        data / "codex/work",
    ]:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, text in [("config.toml", config), ("minutes-config.toml", minutes)]:
        dest = data / name
        if not dest.exists():
            dest.write_text(text)
    # Do not overwrite a refreshed dedicated login on subsequent installs.
    auth = data / "codex/auth.json"
    if not auth.exists() and (home / ".codex/auth.json").is_file():
        source_auth = home / ".codex/auth.json"
        credentials = json.loads(source_auth.read_text())
        if not credentials.get("OPENAI_API_KEY") and credentials.get(
            "auth_mode"
        ) not in {"apikey", "api_key"}:
            shutil.copyfile(source_auth, auth)
            auth.chmod(0o600)
    if not auth.exists():
        print(
            "専用のChatGPT認証が必要です。docs/operations/setup.mdのCodexログイン手順を実行してください。"
        )
    # Config is isolated from an existing Minutes installation.
    env = {
        **os.environ,
        "MINUTES_CONFIG_PATH": str(data / "minutes-config.toml"),
        "MINUTES_DATA_DIR": str(data / "minutes"),
    }
    subprocess.run(
        [binaries["minutes"], "setup", "--model", "medium", "--download-only"],
        env=env,
        check=True,
    )
    versions = {
        k: subprocess.run(
            [v, "--version"], capture_output=True, text=True
        ).stdout.splitlines()[:1]
        for k, v in binaries.items()
    }
    (data / "runtime-versions.json").write_text(json.dumps(versions, indent=2))
    launch = home / "Library/LaunchAgents" / (LABEL + ".plist")
    launch.parent.mkdir(parents=True, exist_ok=True)
    launch.write_bytes(plistlib.dumps(plist))
    if not args.no_start:
        domain = f"gui/{os.getuid()}"
        subprocess.run(
            ["/bin/launchctl", "bootout", domain + "/" + LABEL], capture_output=True
        )
        subprocess.run(["/bin/launchctl", "bootstrap", domain, str(launch)], check=True)
    print(
        "Installed. Run set-token, confirm ChatGPT training opt-out, then enable-cloud. See docs/operations/setup.md."
    )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        program = Path(error.cmd[0]).name
        raise SystemExit(
            f"Installation stopped: {program} exited with status {error.returncode}. See the error above, then rerun the installer."
        ) from None
    except OSError as error:
        raise SystemExit(
            f"Installation stopped: {error}. Resolve the access/network issue, then rerun the installer."
        ) from None
