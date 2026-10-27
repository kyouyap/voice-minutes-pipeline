"""保存済みTranscriptの隔離プレビューを合成子processで検証する。"""

import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import preview_minutes

from .conftest import VERSION_RESPONSE, PreviewInputs, prepare


def test_prepare_and_run_isolate_native_preview(
    preview_inputs: PreviewInputs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Given 架空入力 When 準備と実行 Then previewだけを呼び本番と入力を保つ。"""
    monkeypatch.setenv("NOTION_TOKEN", "forbidden")
    root = prepare(preview_inputs)
    assert not (root / "result.json").exists()
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    preview_minutes.run(root)
    assert "架空の結果" in (root / "preview.md").read_text()
    assert json.loads((root / "result.json").read_text())["data"]["applied"] is False
    assert all(p.read_bytes() == content for p, content in before.items())
    assert (preview_inputs[4] / "keep").read_text() == "unchanged"
    assert list(preview_inputs[4].iterdir()) == [preview_inputs[4] / "keep"]
    assert all(p.stat().st_mode & 0o077 == 0 for p in root.rglob("*"))
    with pytest.raises(ValueError):
        preview_minutes.run(root)


@pytest.mark.parametrize(
    "content",
    ["", "## Summary\ntext", "## Transcript\n", "## Transcript\na\n## Transcript\nb"],
)
def test_prepare_rejects_missing_or_duplicate_transcript(
    preview_inputs: PreviewInputs, content: str
) -> None:
    """Given 不十分な入力 When 準備 Then モデルを起動せず拒否する。"""
    preview_inputs[1].write_text(content)
    with pytest.raises(ValueError):
        prepare(preview_inputs)
    assert not preview_inputs[3].exists()


@pytest.mark.parametrize("index", [1, 2])
def test_prepare_rejects_missing_or_symlink_input(
    preview_inputs: PreviewInputs, index: int
) -> None:
    """Given 欠落またはsymlink When 準備 Then 入力を拒否する。"""
    path = preview_inputs[index]
    path.unlink()
    with pytest.raises((OSError, ValueError)):
        prepare(preview_inputs)
    path.symlink_to(preview_inputs[0])
    with pytest.raises(ValueError):
        prepare(preview_inputs)


@pytest.mark.parametrize(
    "relative",
    ["input.md", "config.toml", "work/.minutes/templates/sample.md", "manifest.json"],
)
def test_run_rejects_tampered_snapshot(
    preview_inputs: PreviewInputs, relative: str
) -> None:
    """Given 固定後の改変 When 実行 Then process開始前に拒否する。"""
    root = prepare(preview_inputs)
    (root / relative).write_text("tampered")
    with pytest.raises(ValueError):
        preview_minutes.run(root)
    assert not (root / "result.json").exists()


def test_prepare_preserves_existing_destination(preview_inputs: PreviewInputs) -> None:
    """Given 既存の保存先 When 準備 Then 上書きしない。"""
    root = prepare(preview_inputs)
    before = (root / "input.md").read_bytes()
    with pytest.raises((OSError, ValueError)):
        prepare(preview_inputs)
    assert (root / "input.md").read_bytes() == before


@pytest.mark.parametrize(
    "mode", ["error", "invalid", "applied", "empty", "not_invoked", "missing_invoked"]
)
def test_cli_failure_never_prints_private_output(
    preview_inputs: PreviewInputs, mode: str
) -> None:
    """Given 不正な結果か失敗 When CLI実行 Then 本文を漏らさず再実行も拒否する。"""
    binary = preview_inputs[5]
    data = {
        "applied": mode == "applied",
        "model_invoked": mode != "not_invoked",
        "new_ai_body": "" if mode == "empty" else "SECRET",
    }
    if mode == "missing_invoked":
        del data["model_invoked"]
    binary.write_text(
        f"#!{sys.executable}\nimport sys\n"
        + VERSION_RESPONSE
        + 'print("SECRET", file=sys.stderr)\n'
        + (
            'print("SECRET"); sys.exit(1)\n'
            if mode == "error"
            else f"print({json.dumps({'ok': mode != 'invalid', 'command': 'resummarize', 'data': data})!r})\n"
        )
    )
    root = prepare(preview_inputs)
    cli = Path(preview_minutes.__file__)
    result = subprocess.run(
        [sys.executable, str(cli), "run", str(root)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 1
    assert result.stdout == "preview_failed\n"
    assert result.stderr == ""
    assert not (root / "result.json").exists()
    with pytest.raises(ValueError):
        preview_minutes.run(root)


def test_cli_argument_failure_never_echoes_private_argument(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Given 任意の秘密引数 When 引数が不正 Then 値を出力へ再掲しない。"""
    assert preview_minutes.main(["SECRET"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "preview_failed\n"
    assert captured.err == ""


def test_prepare_rejects_production_and_repository_destination(
    preview_inputs: PreviewInputs,
) -> None:
    """Given 本番またはGit内保存先 When 準備 Then 書込前に拒否する。"""
    config, source, template, _, production, _ = preview_inputs
    for destination in (
        production / "experiment",
        Path(preview_minutes.__file__).resolve().parents[1] / "private-experiment",
    ):
        with pytest.raises(ValueError):
            preview_minutes.prepare(config, source, template, destination)
        assert not destination.exists()


def test_prepare_uses_effective_native_config_without_changing_it(
    preview_inputs: PreviewInputs,
) -> None:
    """Given 実効native設定 When 準備 Then 固有項目を保持して隔離設定だけを変える。"""
    import tomllib

    production = preview_inputs[4]
    (production / "minutes").mkdir()
    native = production / "minutes/config.toml"
    native.write_text('output_dir="/fiction"\n[transcription]\nmodel="fiction-model"\n')
    before = native.read_bytes()
    root = prepare(preview_inputs)
    frozen = tomllib.loads((root / "config.toml").read_text())
    assert frozen["transcription"]["model"] == "fiction-model"
    assert frozen["output_dir"] == str(root)
    assert frozen["summarization"]["engine"] == "agent"
    assert (root / "native-original.toml").read_bytes() == before
    assert native.read_bytes() == before


def test_prepare_rejects_another_git_repository(
    preview_inputs: PreviewInputs, tmp_path: Path
) -> None:
    """Given 別Gitリポジトリ When 保存先に指定 Then 作成前に拒否する。"""
    repository = tmp_path / "another-repository"
    subprocess.run(
        ["git", "init", str(repository)], check=True, capture_output=True, timeout=10
    )
    config, source, template, *_ = preview_inputs
    destination = repository / "private-experiment"
    with pytest.raises(ValueError):
        preview_minutes.prepare(config, source, template, destination)
    assert not destination.exists()


def test_prepare_rejects_unavailable_git(
    preview_inputs: PreviewInputs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Given Gitが確認不能 When 準備 Then 保存先を作らず拒否する。"""
    monkeypatch.setenv("PATH", "")
    with pytest.raises(OSError):
        prepare(preview_inputs)
    assert not preview_inputs[3].exists()
