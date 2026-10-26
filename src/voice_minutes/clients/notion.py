"""Notion HTTPの技術I/O。公開可否と再送判断はComponentが担う。"""

import getpass
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .processes import run_private
from ..models.job import Permanent, Retryable, Uncertain
from ..models.settings import ConfigValues


class NotionClient:
    """一回のHTTP操作を実行し、技術的な失敗だけを公開例外へ変換する。"""

    def __init__(
        self,
        cfg: ConfigValues,
        token: str | None = None,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        """確定済み設定とHTTP接続を準備する。"""
        self.cfg, self._token = cfg, token
        self.opener = opener or urllib.request.urlopen
        self.last_request = 0.0

    def token(self) -> str:
        """専用keychainの認証情報を非公開で取得する。"""
        if self._token is None:
            self._token = run_private(
                [
                    "/usr/bin/security",
                    "find-generic-password",
                    "-s",
                    "voice-minutes-pipeline.notion",
                    "-a",
                    getpass.getuser(),
                    "-w",
                ],
                timeout=30,
            ).strip()
        if not self._token:
            raise Permanent("notion_missing_token")
        return self._token

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        write: bool = False,
    ) -> dict[str, Any]:
        """HTTPを一回だけ実行し、書込成否不明を区別する。"""
        wait = max(0, 0.4 - (time.monotonic() - self.last_request))
        if wait:
            time.sleep(wait)
        req = urllib.request.Request(
            "https://api.notion.com/v1/" + path,
            data=json.dumps(body, ensure_ascii=False).encode()
            if body is not None
            else None,
            method=method,
            headers={
                "Authorization": "Bearer " + self.token(),
                "Notion-Version": "2026-03-11",
                "Content-Type": "application/json",
            },
        )
        self.last_request = time.monotonic()
        try:
            with self.opener(req, timeout=45) as r:
                value: dict[str, Any] = json.load(r)
                return value
        except urllib.error.HTTPError as e:
            if e.code in {429, 529}:
                try:
                    delay = float(e.headers.get("Retry-After", "60"))
                except ValueError:
                    delay = 60
                raise Retryable("notion_rate_limit", delay=delay) from None
            if e.code >= 500 or e.code == 408:
                raise (Uncertain if write else Retryable)(
                    "notion_http_" + str(e.code)
                ) from None
            raise Permanent("notion_http_" + str(e.code)) from None
        except (OSError, TimeoutError, ValueError):
            raise (Uncertain if write else Retryable)("notion_transport") from None

    def query(self, job_id: str) -> list[dict[str, Any]]:
        """処理IDで問い合わせ、一意性の判断をせず応答を返す。"""
        result = self.request(
            "POST",
            f"data_sources/{self.cfg.data_source_id}/query",
            {
                "filter": {"property": "処理ID", "rich_text": {"equals": job_id}},
                "page_size": 2,
            },
        )
        pages: list[dict[str, Any]] = result["results"]
        if result.get("has_more"):
            # 問い合わせ結果が途中で切れた状態を、一件だけの結果と混同しない。
            raise Permanent("notion_query_truncated")
        return pages
