"""Minutesプレビュー専用の架空素材を必要なテストだけへ提供する。"""

from pathlib import Path
import sys

import pytest

from scripts import preview_minutes

PreviewInputs = tuple[Path, Path, Path, Path, Path, Path]

VERSION_RESPONSE = 'if sys.argv[1:] == ["--version"]: print("minutes 0.30.10-vmp." + "a" * 64); sys.exit(0)\n'


@pytest.fixture
def preview_inputs(tmp_path: Path) -> PreviewInputs:
    """架空の入力と外部サービスを呼ばない代替Minutesを用意する。"""
    production = tmp_path / "production"
    production.mkdir()
    (production / "keep").write_text("unchanged")
    binary = tmp_path / "minutes"
    binary.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys, tomllib\n"
        + VERSION_RESPONSE
        + "p = pathlib.Path.cwd()\n"
        '(p.parent / "native-data/generated").write_text("fiction")\n'
        'assert sys.argv[1] == "resummarize"\n'
        'assert sys.argv[3:] == ["--template", "sample", "--json"]\n'
        "assert pathlib.Path(sys.argv[2]).parent == p.parent\n"
        'cfg = tomllib.loads(pathlib.Path(os.environ["MINUTES_CONFIG_PATH"]).read_text())\n'
        'assert pathlib.Path(sys.argv[2]).is_relative_to(pathlib.Path(cfg["output_dir"]))\n'
        'assert os.environ["MINUTES_CONFIG_PATH"] == str(p.parent / "config.toml")\n'
        'assert os.environ["MINUTES_DATA_DIR"] == str(p.parent / "native-data")\n'
        'assert os.environ["CODEX_HOME"].endswith("production/codex")\n'
        'assert "NOTION_TOKEN" not in os.environ\n'
        'print(json.dumps({"ok": True, "command": "resummarize", '
        '"data": {"applied": False, "model_invoked": True, "new_ai_body": "## Summary\\n架空の結果"}}))\n'
    )
    binary.chmod(0o700)
    config = tmp_path / "vmp.toml"
    config.write_text(
        f'[paths]\ndata="{production}"\ninbox="{tmp_path / "inbox"}"\n'
        f'logs="{tmp_path / "logs"}"\n[privacy]\ncloud_enabled=true\n[processing]\nminutes_bin="{binary}"\n'
    )
    source = tmp_path / "source.md"
    source.write_text(
        "---\ntitle: Fiction\n---\n## Transcript\n[SPEAKER_00 0:00] 架空の発言\n"
    )
    template = tmp_path / "sample.md"
    template.write_text("---\nname: Sample\n---\n架空の指示")
    return config, source, template, tmp_path / "experiment", production, binary


def prepare(inputs: PreviewInputs) -> Path:
    """指定の合成素材をモデル呼出しなしで固定する。"""
    config, source, template, destination, *_ = inputs
    preview_minutes.prepare(config, source, template, destination)
    return destination
