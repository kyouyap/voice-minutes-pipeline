"""最終配置の層間依存とServiceのI/O境界。"""

import ast
from pathlib import Path


def test_all_layers_follow_approved_dependencies():
    """Given 全src / When import解析 / Then 承認した下位層だけに依存する。"""
    root = Path(__file__).resolve().parents[1] / "src/voice_minutes"
    allowed = {
        "commands": {"services", "models", "config"},
        "services": {"components", "models"},
        "components": {"components", "clients", "models"},
        "clients": {"clients", "models"},
        "models": {"models"},
        "config": {"models", "config"},
    }
    for layer, targets in allowed.items():
        for path in (root / layer).glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom):
                    parts = (node.module or "").split(".")
                    if node.level == 1:
                        destination = layer
                    elif node.level == 2:
                        destination = parts[0]
                    elif parts[0] == "voice_minutes":
                        destination = parts[1]
                    else:
                        continue
                    assert destination in targets, (path, destination)
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("voice_minutes."):
                            assert alias.name.split(".")[1] in targets, path


def test_service_passes_references_without_opening_files_or_connections():
    """Given Service / When AST解析 / Then SQL・ファイル操作を持たない。"""
    root = Path(__file__).resolve().parents[1] / "src/voice_minutes/services"
    for path in root.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                assert not {"sqlite3", "subprocess", "tomllib", "urllib"}.intersection(
                    alias.name.split(".")[0] for alias in node.names
                ), path
            if isinstance(node, ast.Call):
                name = (
                    node.func.attr
                    if isinstance(node.func, ast.Attribute)
                    else node.func.id
                    if isinstance(node.func, ast.Name)
                    else ""
                )
                assert name not in {
                    "open",
                    "read_text",
                    "read_bytes",
                    "write_text",
                    "write_bytes",
                    "execute",
                    "executemany",
                    "connect",
                    "load",
                }, (path, name)
