"""保存後の外部送信許可と専用実行環境を検証する。"""

import sys

import pytest

from scripts import preview_minutes

from .conftest import PreviewInputs, prepare


@pytest.mark.parametrize("stage", ["prepare", "run"])
def test_rejects_api_key_authentication(
    preview_inputs: PreviewInputs, stage: str
) -> None:
    """Given APIキー認証 When 準備または実行 Then モデル起動前に拒否する。"""
    if stage == "run":
        root = prepare(preview_inputs)
    auth = preview_inputs[4] / "codex/auth.json"
    auth.parent.mkdir()
    auth.write_text('{"auth_mode": "apikey", "OPENAI_API_KEY": "DUMMY"}')
    with pytest.raises(ValueError):
        prepare(preview_inputs) if stage == "prepare" else preview_minutes.run(root)
    assert not (preview_inputs[3] / "attempted").exists()
    assert auth.read_text() == '{"auth_mode": "apikey", "OPENAI_API_KEY": "DUMMY"}'


def test_prepare_rejects_unpatched_minutes(preview_inputs: PreviewInputs) -> None:
    """Given 標準版Minutes When 準備 Then snapshot作成前に拒否する。"""
    preview_inputs[5].write_text(f'#!{sys.executable}\nprint("minutes 0.30.10")\n')
    with pytest.raises(ValueError):
        prepare(preview_inputs)
    assert not preview_inputs[3].exists()


def test_run_rechecks_cloud_permission_after_prepare(
    preview_inputs: PreviewInputs,
) -> None:
    """Given 固定後に送信停止 When 実行 Then モデル起動前に拒否する。"""
    root = prepare(preview_inputs)
    config = preview_inputs[0]
    config.write_text(
        config.read_text().replace("cloud_enabled=true", "cloud_enabled=false")
    )
    with pytest.raises(ValueError):
        preview_minutes.run(root)
    assert not (root / "attempted").exists()
    assert not (root / "result.json").exists()


def test_prepare_rejects_disabled_cloud(preview_inputs: PreviewInputs) -> None:
    """Given 外部送信停止 When 準備 Then 保存前に拒否する。"""
    config = preview_inputs[0]
    config.write_text(
        config.read_text().replace("cloud_enabled=true", "cloud_enabled=false")
    )
    with pytest.raises(ValueError):
        prepare(preview_inputs)
    assert not preview_inputs[3].exists()
