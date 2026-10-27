"""プレビュー専用の非公開入力と実行設定を固定する。"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import tomli_w

from voice_minutes.config.settings import Config
from voice_minutes.clients.processes import run_private

REPOSITORY = Path(__file__).resolve().parents[1]


def read_regular(path: Path) -> bytes:
    """symlinkを含まない通常ファイルだけを読む。

    Raises:
        ValueError: 入力がsymlinkまたは通常ファイルでない場合。
    """
    if (
        any(parent.is_symlink() for parent in (path, *path.parents))
        or not path.is_file()
    ):
        raise ValueError("preview_invalid_file")
    return path.read_bytes()


def digest(content: bytes) -> str:
    """内容の変更検出用SHA256を返す。"""
    return hashlib.sha256(content).hexdigest()


def write_private(path: Path, content: bytes) -> None:
    """既存ファイルを上書きせず0600で保存する。"""
    import os

    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(content)


def validate_transcript(content: bytes) -> None:
    """nativeの唯一で空でないTranscript節を要求する。"""
    text = content.decode("utf-8")
    sections = re.findall(
        r"^## Transcript[ \t]*\r?\n(.*?)(?=^## |\Z)", text, re.M | re.S
    )
    if len(sections) != 1 or not sections[0].strip():
        raise ValueError("preview_invalid_transcript")


def reject_git_destination(root: Path, environment: dict[str, str]) -> None:
    """最寄りの既存親でGit管理外を確認し、確認不能も拒否する。"""
    parent = root
    while not parent.exists():
        parent = parent.parent
    result = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=parent,
        env={
            **environment,
            "LC_ALL": "C",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        },
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode != 128 or "not a git repository" not in result.stderr:
        raise ValueError("preview_git_destination_or_unknown")


def validate_auth(environment: dict[str, str]) -> None:
    """専用認証を複製せず読み、APIキー認証と不正な内容を拒否する。"""
    auth = Path(environment["CODEX_HOME"]) / "auth.json"
    if auth.exists() or auth.is_symlink():
        credentials = json.loads(read_regular(auth))
        if (
            not isinstance(credentials, dict)
            or credentials.get("OPENAI_API_KEY")
            or credentials.get("auth_mode") in ("apikey", "api_key")
        ):
            raise ValueError("preview_chatgpt_login_required")


def validate_version(binary: str, environment: dict[str, str], work: Path) -> str:
    """モデルを起動しないversionで変更版Minutesの識別子を確認する。"""
    version = run_private([binary, "--version"], timeout=30, env=environment, cwd=work)
    lines = version.splitlines()
    if not lines or not re.fullmatch(r"minutes 0\.30\.10-vmp\.[0-9a-f]{64}", lines[0]):
        raise ValueError("preview_patched_binary_required")
    return lines[0]


def prepare(config: Path, source: Path, template: Path, destination: Path) -> None:
    """モデルを起動せず既存入力と実験設定を私有ディレクトリへ固定する。

    Args:
        config: 既存VMP設定。
        source: 保存済みnative Markdown。
        template: nativeテンプレートMarkdown。
        destination: 未存在かつ本番・リポジトリ外の保存先。

    Raises:
        ValueError: 入力・保存先・設定が安全条件を満たさない場合。
        OSError: ファイルの読み書きに失敗した場合。
    """
    cfg = Config.load(config)
    if cfg.cloud_enabled is not True:
        raise ValueError("preview_cloud_disabled")
    input_bytes, template_bytes = read_regular(source), read_regular(template)
    validate_transcript(input_bytes)
    slug = template.stem
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", slug)
        or not template_bytes.strip()
    ):
        raise ValueError("preview_invalid_template")
    if any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ValueError("preview_invalid_destination")
    root = destination.resolve()
    if any(
        root.is_relative_to(p.resolve()) or p.resolve().is_relative_to(root)
        for p in (cfg.data, REPOSITORY)
    ):
        raise ValueError("preview_invalid_destination")
    reject_git_destination(root, cfg.parent_environment)
    runtime = cfg.data / "minutes/config.toml"
    native_bytes = (
        read_regular(runtime) if runtime.exists() else cfg.minutes_config_text.encode()
    )
    native = tomllib.loads(native_bytes.decode())
    native["output_dir"] = str(root)
    native.setdefault("summarization", {}).update(
        engine="agent",
        agent_command=cfg.codex_bin,
        agent_model=cfg.codex_model,
        agent_timeout_secs=cfg.agent_timeout_seconds,
    )
    binary = shutil.which(cfg.minutes_bin, path=cfg.parent_environment.get("PATH", ""))
    if binary is None:
        raise ValueError("preview_binary_missing")
    binary = str(Path(binary).resolve())
    binary_hash = digest(read_regular(Path(binary)))
    environment = dict(cfg.parent_environment)
    environment.update(
        CODEX_HOME=str(cfg.data / "codex"),
        MINUTES_CONFIG_PATH=str(root / "config.toml"),
        MINUTES_DATA_DIR=str(root / "native-data"),
    )
    validate_auth(environment)
    version = validate_version(binary, environment, source.resolve().parent)
    root.mkdir(mode=0o700)
    for relative in (
        "work",
        "work/.minutes",
        "work/.minutes/templates",
        "native-data",
    ):
        (root / relative).mkdir(mode=0o700)
    snapshots = {
        "input.md": input_bytes,
        f"work/.minutes/templates/{slug}.md": template_bytes,
        "config.toml": tomli_w.dumps(native).encode(),
        "native-original.toml": native_bytes,
    }
    for relative, content in snapshots.items():
        write_private(root / relative, content)
    manifest = {
        "version": 1,
        "root": str(root),
        "template": slug,
        "binary": binary,
        "binary_sha256": binary_hash,
        "binary_version": version,
        "timeout": cfg.minutes_timeout_seconds,
        "environment": environment,
        "source": str(source.resolve()),
        "source_config": str(config.resolve()),
        "template_source": str(template.resolve()),
        "files": {relative: digest(content) for relative, content in snapshots.items()},
    }
    content = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    write_private(root / "manifest.json", content)
    write_private(root / "manifest.sha256", digest(content).encode())
