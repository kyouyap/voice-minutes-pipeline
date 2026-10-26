"""既存SQLiteスキーマを維持する永続化。"""

from __future__ import annotations
import os
import sqlite3
import time
from pathlib import Path
from typing import Any


class State:
    """既存状態の技術操作を実行する。"""

    def __init__(self, path: Path):
        """操作に必要な設定と資源を準備する。"""
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        PRAGMA busy_timeout=5000;
        CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY, audio TEXT NOT NULL, recorded_at TEXT NOT NULL,
          visibility TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'queued',
          attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0,
          error_code TEXT, notion_id TEXT, notion_url TEXT,
          blocked INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS sources (
          path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, changed REAL, hash TEXT
        );
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS private_intents (id TEXT PRIMARY KEY);
        """)
        os.chmod(path, 0o600)

    def rows(self) -> list[dict[str, Any]]:
        """既存ジョブを録音日時の順で取得する。"""
        return [
            dict(r)
            for r in self.db.execute("SELECT * FROM jobs ORDER BY recorded_at,id")
        ]

    def update(self, job_id: str, **values: Any) -> None:
        """許可された既存列だけを更新する。"""
        allowed = {
            "stage",
            "attempts",
            "next_attempt",
            "error_code",
            "notion_id",
            "notion_url",
            "blocked",
            "visibility",
            "updated_at",
        }
        if not set(values) <= allowed:
            raise ValueError("invalid_state_field")
        values["updated_at"] = time.time()
        with self.db:
            self.db.execute(
                "UPDATE jobs SET " + ",".join(k + "=?" for k in values) + " WHERE id=?",
                [*values.values(), job_id],
            )

    def close(self) -> None:
        """所有するSQLite接続を閉じる。"""
        self.db.close()

    def register(self, job_id: str, audio: str, recorded_at: str) -> None:
        """同じIDの既存行を変更せず登録する。"""
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO jobs(id,audio,recorded_at,visibility) VALUES(?,?,?,?)",
                (job_id, audio, recorded_at, "normal"),
            )

    def has_private_intent(self, job_id: str) -> bool:
        """既存の非公開意図を読取専用で確認する。"""
        return (
            self.db.execute(
                "SELECT 1 FROM private_intents WHERE id=?", (job_id,)
            ).fetchone()
            is not None
        )

    def meta(self, key: str) -> str | None:
        """指定キーの既存値を取得する。"""
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row else None

    def save_meta(self, values: dict[str, str]) -> None:
        """指定キーだけを一度に保存する。"""
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO meta VALUES(?,?)", values.items()
            )
