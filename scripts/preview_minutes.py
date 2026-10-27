"""保存済みTranscriptからMinutesの再要約プレビューだけを実行する。"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tomllib
from pathlib import Path

# ファイル指定で起動しても隣接の補助モジュールを利用する。
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._minutes_preview_snapshot import (  # noqa: E402
    digest,
    prepare,
    read_regular,
    validate_transcript,
    validate_auth,
    validate_version,
    write_private,
)
from voice_minutes.clients.processes import run_private  # noqa: E402


class PrivateArgumentParser(argparse.ArgumentParser):
    """不正な引数の値をstderrへ再掲しない。"""

    def error(self, message: str) -> None:
        """argparseの診断を固定エラーへ置換する。"""
        raise ValueError("preview_invalid_arguments")


def run(prepared: Path) -> None:
    """固定入力を検証し非適用のresummarize結果だけを私有保存する。

    Args:
        prepared: prepareが作成したディレクトリ。

    Raises:
        ValueError: 改変、実行済み、または不正な結果を検知した場合。
        OSError: 非公開保存に失敗した場合。
    """
    if any(p.is_symlink() for p in (prepared, *prepared.parents)):
        raise ValueError("preview_invalid_directory")
    root = prepared.resolve(strict=True)
    if (
        (root / "attempted").exists()
        or (root / "result.json").exists()
        or (root / "preview.md").exists()
    ):
        raise ValueError("preview_already_attempted")
    manifest_bytes = read_regular(root / "manifest.json")
    if digest(manifest_bytes) != read_regular(root / "manifest.sha256").decode():
        raise ValueError("preview_changed_manifest")
    manifest = json.loads(manifest_bytes)
    slug = manifest["template"]
    expected = {
        "input.md",
        "config.toml",
        "native-original.toml",
        f"work/.minutes/templates/{slug}.md",
    }
    if (
        manifest["root"] != str(root)
        or manifest["version"] != 1
        or set(manifest["files"]) != expected
    ):
        raise ValueError("preview_invalid_manifest")
    for relative, checksum in manifest["files"].items():
        candidate = root / relative
        if (
            not candidate.resolve().is_relative_to(root)
            or digest(read_regular(candidate)) != checksum
        ):
            raise ValueError("preview_changed_snapshot")
    for path in root.rglob("*"):
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError("preview_invalid_permissions")
    if root.stat().st_mode & 0o077:
        raise ValueError("preview_invalid_permissions")
    if digest(read_regular(Path(manifest["binary"]))) != manifest["binary_sha256"]:
        raise ValueError("preview_changed_binary")
    timeout = manifest["timeout"]
    if (
        not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError("preview_invalid_timeout")
    current = tomllib.loads(read_regular(Path(manifest["source_config"])).decode())
    if current.get("privacy", {}).get("cloud_enabled") is not True:
        raise ValueError("preview_cloud_disabled")
    validate_auth(manifest["environment"])
    if (
        validate_version(manifest["binary"], manifest["environment"], root / "work")
        != manifest["binary_version"]
    ):
        raise ValueError("preview_changed_version")
    validate_transcript(read_regular(root / "input.md"))
    write_private(root / "attempted", b"preview_started\n")
    previous_umask = os.umask(0o077)
    try:
        raw = run_private(
            [
                manifest["binary"],
                "resummarize",
                str(root / "input.md"),
                "--template",
                slug,
                "--json",
            ],
            timeout=timeout,
            env=manifest["environment"],
            cwd=root / "work",
        )
    finally:
        os.umask(previous_umask)
    result = json.loads(raw)
    if (
        not isinstance(result, dict)
        or result.get("ok") is not True
        or result.get("command") != "resummarize"
    ):
        raise ValueError("preview_invalid_result")
    data = result.get("data")
    if (
        not isinstance(data, dict)
        or data.get("applied") is not False
        or data.get("model_invoked") is not True
    ):
        raise ValueError("preview_invalid_result")
    body = data.get("new_ai_body")
    if not isinstance(body, str) or not body.strip():
        raise ValueError("preview_invalid_result")
    for relative, checksum in manifest["files"].items():
        if digest(read_regular(root / relative)) != checksum:
            raise ValueError("preview_changed_snapshot")
    write_private(
        root / "result.json", json.dumps(result, ensure_ascii=False, indent=2).encode()
    )
    write_private(root / "preview.md", body.encode())


def main(argv: list[str] | None = None) -> int:
    """固定statusのみを表示し任意の例外内容や本文を通常出力へ出さない。"""
    parser = PrivateArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    preparation = subparsers.add_parser("prepare")
    for flag in ("config", "source", "template", "destination"):
        preparation.add_argument("--" + flag, type=Path, required=True)
    execution = subparsers.add_parser("run")
    execution.add_argument("prepared", type=Path)
    try:
        args = parser.parse_args(argv)
        if args.command == "prepare":
            prepare(args.config, args.source, args.template, args.destination)
            print("preview_prepared")
        else:
            run(args.prepared)
            print("preview_saved")
        return 0
    except Exception:
        print("preview_failed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
