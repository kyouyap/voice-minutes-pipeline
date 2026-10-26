"""設定ファイルを入口で一度だけ読み込む。"""

from __future__ import annotations

import tomllib
import os
from pathlib import Path

from ..models.settings import ConfigValues


class Config(ConfigValues):
    """旧入口のload互換を持つ設定読込型。"""

    @classmethod
    def load(cls, path: Path) -> Config:
        """旧memory設定を読み込まず、基本処理の設定を取得する。

        Args:
            path: TOML設定ファイルのパス。

        Returns:
            基本パイプラインの設定。
        """
        d = tomllib.loads(path.read_text())
        p, q, n = d["paths"], d.get("processing", {}), d.get("notion", {})
        data = Path(p["data"]).expanduser().resolve()
        native_path = data / "minutes-config.toml"
        native_text = native_path.read_text() if native_path.is_file() else ""
        tomllib.loads(native_text)
        return cls(
            inbox=Path(p["inbox"]).expanduser().resolve(),
            data=Path(p["data"]).expanduser().resolve(),
            logs=Path(p["logs"]).expanduser().resolve(),
            **q,
            cloud_enabled=d.get("privacy", {}).get("cloud_enabled", False),
            data_source_id=n.get("data_source_id", ""),
            database_id=n.get("database_id", ""),
            minutes_config_text=native_text,
            parent_environment={
                key: os.environ[key]
                for key in ("HOME", "PATH", "TMPDIR", "LANG", "SSL_CERT_FILE")
                if key in os.environ
            },
        )
