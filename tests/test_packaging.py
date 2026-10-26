"""src配置と配布資源を検証する。"""

from importlib.resources import files
from pathlib import Path


def test_distribution_uses_src_and_includes_native_template():
    """Given インストール済みpackage、When 資源読取、Then schemaとtemplateを取得できる。"""
    import voice_minutes

    assert Path(voice_minutes.__file__).parent.parent.name == "src"
    resources = files("voice_minutes")
    assert resources.joinpath("summary.schema.json").is_file()
    assert (
        "MEETING_RECORD_V1"
        in resources.joinpath("templates/minutes/meeting-record.md").read_text()
    )


def test_clean_wheel_runs_outside_checkout(tmp_path):
    """Given 別環境のwheel、When repo外で入口と資源を使う、Then 正常に動く。"""
    import os
    import subprocess

    repository = Path(__file__).resolve().parents[1]
    import shutil

    uv = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
    wheel_dir = tmp_path / "wheels"
    environment = tmp_path / "venv"
    outside = tmp_path / "outside"
    outside.mkdir()
    subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(wheel_dir)],
        cwd=repository,
        check=True,
        capture_output=True,
    )
    wheel = next(wheel_dir.glob("*.whl"))
    subprocess.run(
        [uv, "venv", "--python", "3.11", str(environment)],
        check=True,
        capture_output=True,
    )
    python = environment / "bin/python"
    subprocess.run(
        [uv, "pip", "install", "--python", str(python), str(wheel)],
        check=True,
        capture_output=True,
    )
    env = {
        key: os.environ[key]
        for key in ("HOME", "PATH", "TMPDIR", "LANG")
        if key in os.environ
    }
    for command in (
        [str(python), "-m", "voice_minutes", "--help"],
        [str(environment / "bin/vmp"), "--help"],
    ):
        result = subprocess.run(
            command, cwd=outside, env=env, capture_output=True, text=True, check=True
        )
        assert "usage:" in result.stdout
    result = subprocess.run(
        [
            str(python),
            "-c",
            "from importlib.resources import files; import voice_minutes; from voice_minutes.clients.minutes import MinutesClient; r=files('voice_minutes'); assert 'MEETING_RECORD_V1' in r.joinpath('templates/minutes/meeting-record.md').read_text(); assert all(r.joinpath(n).is_file() for n in ['summary.schema.json','record-summary.schema.json','record-part.schema.json','record-reconcile.schema.json']); print(voice_minutes.__file__)",
        ],
        cwd=outside,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert str(repository) not in result.stdout
    assert "site-packages" in result.stdout


def test_new_layers_depend_only_on_lower_layers():
    """Given 新しい層、When import解析、Then 上位層や旧pipelineへ逆依存しない。"""
    import ast

    root = Path(__file__).resolve().parents[1] / "src/voice_minutes"
    forbidden = {
        "models": {
            "config",
            "components",
            "clients",
            "services",
            "commands",
            "pipeline",
            "integrations",
            "os",
            "subprocess",
        },
        "clients": {
            "config",
            "components",
            "services",
            "commands",
            "pipeline",
            "integrations",
        },
        "components": {"config", "services", "commands", "pipeline", "integrations"},
    }
    for layer, names in forbidden.items():
        for path in (root / layer).glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom):
                    assert not names.intersection((node.module or "").split(".")), path
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert not names.intersection(alias.name.split(".")), path
