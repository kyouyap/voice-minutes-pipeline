"""固定した公開計画をNotionへ保存・読み戻し照合して再開する。"""

import copy
import hashlib
import json
from urllib.parse import urlencode

from pathlib import Path
from typing import Any, cast, Literal
from ..models.job import Permanent, Retryable, Uncertain
from ..models.recording import Recording
from ..models.minutes import ArtifactRef
from ..models.minutes_validation import validate_minutes
from ..models.settings import ConfigValues
from ..models.publication import PublishResult
from ..clients.files import read_json, save_json
from ..clients.notion import NotionClient
from .legacy_records import block, record_blocks, page_payload, validate_summary
from .notion_rendering import render_minutes

atomic_json = save_json


def _fingerprint(value: Any) -> str:
    """保存済み入力の旧識別子を維持する。"""
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def _canonical(node: dict[str, Any]) -> tuple[Any, ...]:
    """Notionが補う既定値と隣接spanを正規化する。"""
    kind = node["type"]
    body = node[kind]
    spans: list[tuple[str, str, Any]] = []
    for item in body["rich_text"]:
        if item["type"] != "text":
            raise Permanent("notion_content_mismatch")
        annotations = {
            k: v
            for k, v in item.get("annotations", {}).items()
            if v not in (False, "default", None)
        }
        style = json.dumps(annotations, sort_keys=True)
        link = item["text"].get("link")
        content = item["text"]["content"]
        if spans and spans[-1][1:] == (style, link):
            spans[-1] = (spans[-1][0] + content, style, link)
        else:
            spans.append((content, style, link))
    return (
        kind,
        spans,
        bool(body.get("checked", False)),
        body.get("color", "default"),
        bool(body.get("is_toggleable", False)),
    )


def _operations(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """親子順を固定しNotion上限内の送信単位へ分割する。"""
    operations: list[dict[str, Any]] = []

    def visit(nodes: list[dict[str, Any]], parent: str | None) -> None:
        """親の送信計画の後へ子の計画を並べる。"""
        batch: list[dict[str, Any]] = []
        paths: list[str] = []
        size, offset = 0, 0
        for index, node in enumerate(nodes):
            kind = node["type"]
            flat = copy.deepcopy(node)
            flat[kind].pop("children", None)
            text = flat[kind]["rich_text"]
            if len(text) > 100 or any(len(t["text"]["content"]) > 2000 for t in text):
                raise Permanent("notion_payload_too_large")
            length = len(json.dumps(flat, ensure_ascii=False).encode()) + 2
            if length + 20 >= 450000:
                raise Permanent("notion_payload_too_large")
            if batch and (len(batch) == 100 or size + length + 20 >= 450000):
                operations.append(
                    {
                        "parent": parent,
                        "offset": offset,
                        "paths": paths,
                        "blocks": batch,
                        "state": "new",
                        "ids": [],
                    }
                )
                offset += len(batch)
                batch, paths, size = [], [], 0
            path = f"{parent}/{index:06}" if parent else f"{index:06}"
            batch.append(flat)
            paths.append(path)
            size += length
        if batch:
            operations.append(
                {
                    "parent": parent,
                    "offset": offset,
                    "paths": paths,
                    "blocks": batch,
                    "state": "new",
                    "ids": [],
                }
            )
        for index, node in enumerate(nodes):
            children = node[node["type"]].get("children", [])
            if children:
                path = f"{parent}/{index:06}" if parent else f"{index:06}"
                visit(children, path)

    visit(blocks, None)
    return operations


def _children(client: NotionClient, parent_id: str) -> list[dict[str, Any]]:
    """全pageを取得し循環cursorを拒否する。"""
    values: list[dict[str, Any]] = []
    cursor: str | None = None
    seen: set[str] = set()
    while True:
        query: dict[str, str | int] = {"page_size": 100}
        if cursor:
            query["start_cursor"] = cursor
        value = client.request("GET", f"blocks/{parent_id}/children?{urlencode(query)}")
        values.extend(value["results"])
        if not value.get("has_more"):
            return values
        cursor = value.get("next_cursor")
        if not cursor or cursor in seen:
            raise Retryable("notion_invalid_pagination")
        seen.add(cursor)


def _compare(
    actual: list[dict[str, Any]],
    expected: list[dict[str, Any]],
    ids: list[str] | None = None,
) -> None:
    """保存済み予定内容とIDを照合し、差異を上書きしない。"""
    if len(actual) != len(expected) or any(
        _canonical(a) != _canonical(e) for a, e in zip(actual, expected)
    ):
        raise Permanent("notion_content_mismatch")
    if ids is not None and [n["id"] for n in actual] != ids:
        raise Permanent("notion_content_mismatch")


def manifest_path(cfg: ConfigValues, job_id: str) -> Path:
    """旧位置を維持して公開manifestの参照先を返す。"""
    return cfg.data / "summaries" / (job_id + ".publish.json")


def reset_missing_root(client: NotionClient, job_id: str) -> None:
    """CLIで明示した不在確認に限り、未確定の作成意図を解除する。"""
    if find_page(client, job_id):
        raise Permanent("notion_page_exists")
    path = manifest_path(client.cfg, job_id)
    if not path.is_file():
        return
    try:
        manifest = json.loads(path.read_text())
        if (
            manifest["page_id"]
            or manifest["create_state"] != "sent"
            or any(op["state"] != "new" for op in manifest["operations"])
        ):
            raise ValueError("root is not an unconfirmed creation")
    except (KeyError, TypeError, ValueError):
        raise Permanent("notion_manifest_not_missing_root") from None
    manifest["create_state"] = "new"
    atomic_json(path, manifest)


def publish_record(
    client: NotionClient,
    job_id: str,
    recorded_at: str,
    record: dict[str, Any],
    *,
    resume: bool = False,
) -> dict[str, Any]:
    """旧呼出元の操作計画・識別子を維持して公開する。"""
    fingerprint = _fingerprint(
        {
            "record": record,
            "recorded_at": recorded_at,
            "data_source_id": client.cfg.data_source_id,
        }
    )
    payload = page_payload(client.cfg.data_source_id, job_id, recorded_at, record)
    return publish_plan(
        client,
        job_id,
        fingerprint,
        payload,
        _operations(record_blocks(record)),
        resume=resume,
    )


def publish_plan(
    client: NotionClient,
    job_id: str,
    fingerprint: str,
    payload: dict[str, Any],
    planned: list[dict[str, Any]],
    *,
    resume: bool = False,
    native: bool = False,
) -> dict[str, Any]:
    """永続化した送信意図を照合し、一回ずつ送信・読戻しする。"""
    path = manifest_path(client.cfg, job_id)
    if path.is_symlink():
        raise Permanent("notion_manifest_invalid")
    if path.is_file():
        try:
            manifest = json.loads(path.read_text())
        except (OSError, ValueError):
            raise Permanent("notion_manifest_invalid") from None
        if not isinstance(manifest, dict):
            raise Permanent("notion_manifest_invalid")
        if manifest.get("fingerprint") != fingerprint:
            raise Permanent("notion_manifest_changed")
        try:

            def frozen(op: dict[str, Any]) -> dict[str, Any]:
                """送信状態以外の固定計画を比較する。"""
                return {k: op[k] for k in ("parent", "offset", "paths", "blocks")}

            if manifest["version"] != 1 or [
                frozen(op) for op in manifest["operations"]
            ] != [frozen(op) for op in planned]:
                raise ValueError("publication plan")
            if manifest["create_state"] not in {"new", "sent", "confirmed"}:
                raise ValueError("create state")
            if bool(manifest["page_id"]) != (manifest["create_state"] == "confirmed"):
                raise ValueError("page state")
            for op in manifest["operations"]:
                if op["state"] not in {"new", "sent", "confirmed"}:
                    raise ValueError("operation state")
                if op["state"] == "confirmed" and len(op["ids"]) != len(op["paths"]):
                    raise ValueError("operation ids")
        except (KeyError, TypeError, ValueError):
            raise Permanent("notion_manifest_invalid") from None
    else:
        if resume:
            raise Uncertain("notion_manifest_missing", delay=300)
        if find_page(client, job_id):
            raise Permanent("notion_manifest_missing")
        manifest = {
            "version": 1,
            "fingerprint": fingerprint,
            "create_state": "new",
            "page_id": None,
            "page_url": None,
            "status_id": None,
            "operations": planned,
            "block_ids": {},
            "finishing": False,
            "complete": False,
        }
        if native:
            manifest["payload"] = payload
            manifest["plan_hash"] = _fingerprint(
                {
                    "payload": payload,
                    "operations": [
                        {k: op[k] for k in ("parent", "offset", "paths", "blocks")}
                        for op in planned
                    ],
                }
            )
        atomic_json(path, manifest)

    def save() -> None:
        """次の外部操作より前に状態を同期保存する。"""
        atomic_json(path, manifest)

    if not manifest["page_id"]:
        if manifest["create_state"] == "sent":
            page = find_page(client, job_id)
            if not page:
                raise Uncertain("notion_write_unconfirmed", delay=300)
        else:
            if find_page(client, job_id):
                raise Permanent("notion_manifest_missing")
            manifest["create_state"] = "sent"
            save()
            try:
                page = client.request(
                    "POST",
                    "pages",
                    payload,
                    write=True,
                )
            except Uncertain:
                raise
            except Retryable:
                manifest["create_state"] = "new"
                save()
                raise
        manifest.update(
            page_id=page["id"], page_url=page.get("url"), create_state="confirmed"
        )
        save()
    page_id = manifest["page_id"]
    verify_properties(client, page_id, payload["properties"])
    status = block("paragraph", "記録を整理中")
    if not manifest["status_id"]:
        roots = _children(client, page_id)
        _compare(roots, [status])
        manifest["status_id"] = roots[0]["id"]
        save()

    def parent_id(parent: str | None) -> str:
        """保存済みpathから送信先IDを引く。"""
        value: str = manifest["block_ids"][parent] if parent is not None else page_id
        return value

    def preceding(
        parent: str | None, offset: int
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """同じ親へ確定済みの直前blockを取得する。"""
        expected: list[dict[str, Any]] = []
        ids: list[str] = []
        if parent is None and not manifest["finishing"]:
            expected.append(status)
            ids.append(manifest["status_id"])
        for previous in manifest["operations"]:
            if previous["parent"] == parent and previous["offset"] < offset:
                if previous["state"] != "confirmed":
                    raise Permanent("notion_manifest_invalid")
                expected.extend(previous["blocks"])
                ids.extend(previous["ids"])
        return expected, ids

    for operation in manifest["operations"]:
        if operation["state"] == "confirmed":
            continue
        parent = operation["parent"]
        before, before_ids = preceding(parent, operation["offset"])
        remote = _children(client, parent_id(parent))
        _compare(remote[: len(before)], before, before_ids)
        if operation["state"] == "sent":
            if len(remote) == len(before):
                raise Uncertain("notion_append_unconfirmed", delay=300)
            appended = remote[len(before) :]
            _compare(appended, operation["blocks"])
            result = {"results": appended}
        else:
            _compare(remote, before, before_ids)
            operation["state"] = "sent"
            save()
            try:
                result = client.request(
                    "PATCH",
                    f"blocks/{parent_id(parent)}/children",
                    {"children": operation["blocks"]},
                    write=True,
                )
            except Uncertain:
                raise
            except Retryable:
                operation["state"] = "new"
                save()
                raise
        created = result.get("results", [])
        if len(created) != len(operation["paths"]) or any(
            not n.get("id") for n in created
        ):
            raise Uncertain("notion_append_unconfirmed", delay=300)
        operation["ids"] = [node["id"] for node in created]
        manifest["block_ids"].update(zip(operation["paths"], operation["ids"]))
        operation["state"] = "confirmed"
        save()

    def verify(finishing: bool) -> None:
        """全親子と余分な子の不存在を読み戻して確認する。"""
        parents = {None} | {op["parent"] for op in manifest["operations"]}
        nodes = {}
        for parent in parents:
            expected: list[dict[str, Any]] = []
            ids: list[str] = []
            if parent is None and not finishing:
                expected.append(status)
                ids.append(manifest["status_id"])
            for operation in manifest["operations"]:
                if operation["parent"] == parent:
                    expected.extend(operation["blocks"])
                    ids.extend(operation["ids"])
            actual = _children(client, parent_id(parent))
            _compare(actual, expected, ids)
            nodes.update({n["id"]: n for n in actual})
        planned_parents = {parent_id(p) for p in parents if p is not None}
        if any(
            node.get("has_children") and node_id not in planned_parents
            for node_id, node in nodes.items()
        ):
            raise Permanent("notion_content_mismatch")

    if not manifest["finishing"]:
        verify(False)
        manifest["finishing"] = True
        save()
    roots = _children(client, page_id)
    if any(node["id"] == manifest["status_id"] for node in roots):
        # Archiving a known block is idempotent, unlike appending another block.
        client.request(
            "PATCH", f"blocks/{manifest['status_id']}", {"in_trash": True}, write=True
        )
    verify(True)
    verify_properties(client, page_id, payload["properties"])
    manifest["complete"] = True
    save()
    return {"id": page_id, "url": manifest["page_url"]}


def find_page(client: NotionClient, job_id: str) -> dict[str, Any] | None:
    """同じ録音のpageが一つだけの場合に限り公開候補へ進める。"""
    pages = client.query(job_id)
    if len(pages) > 1:
        raise Permanent("notion_duplicate_existing")
    return pages[0] if pages else None


def verify_properties(
    client: NotionClient, page_id: str, expected: dict[str, Any]
) -> None:
    """pageと全属性を読み戻し、Notionの補助metadata以外を照合する。"""
    page = client.request("GET", f"pages/{page_id}")
    if page.get("id") != page_id or page.get("archived") or page.get("in_trash"):
        raise Permanent("notion_content_mismatch")
    properties = page.get("properties", {})
    for name, prop in expected.items():
        actual = properties.get(name, {})
        kind = next(iter(prop))
        if kind in {"title", "rich_text"}:

            def text(spans: list[dict[str, Any]]) -> str:
                """Notionのspan分割に依存せず文字列を照合する。"""
                return "".join(
                    item.get("text", {}).get("content", "") for item in spans
                )

            matches = text(actual.get(kind, [])) == text(prop[kind])
        elif kind == "multi_select":
            matches = sorted(v["name"] for v in actual.get(kind, [])) == sorted(
                v["name"] for v in prop[kind]
            )
        elif kind == "date":
            date = actual.get(kind)
            matches = (
                isinstance(date, dict)
                and date.get("start") == prop[kind]["start"]
                and date.get("end") is None
            )
        else:
            matches = actual.get(kind) == prop[kind]
        if not matches:
            raise Permanent("notion_properties_mismatch")


class NotionPublishing:
    """成果物の読取から公開・成否照合までを所有する。"""

    def __init__(self, settings: ConfigValues):
        """確定済みの値だけで必要なHTTP Clientを準備する。"""
        self.settings = settings
        self.client = NotionClient(settings)

    def publish(
        self, recording: Recording, artifact: ArtifactRef, *, resume: bool = False
    ) -> PublishResult:
        """同じ成果物の固定計画を保存・照合し、工程結果を返す。

        Args:
            recording: 原音の識別子と録音日時。
            artifact: 保存済みnativeまたは旧形式JSONの参照。
            resume: 書込開始済み工程からの再開か。

        Returns:
            完了、再試行待機、成否照合待ち、復旧待ちの結果。
        """
        try:
            page = self._publish(recording, artifact, resume=resume)
            return PublishResult("complete", page["id"], page.get("url"))
        except Uncertain as error:
            return self._failure(recording.job_id, "reconcile", error.code, error.delay)
        except Permanent as error:
            return self._failure(recording.job_id, "blocked", error.code, error.delay)
        except Retryable as error:
            return self._failure(recording.job_id, "waiting", error.code, error.delay)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return self._failure(
                recording.job_id, "blocked", "notion_invalid_publication"
            )

    def confirm_missing(self, job_id: str) -> None:
        """明示された不在確認だけで未確定の公開意図を解除する。"""
        if find_page(self.client, job_id):
            raise ValueError("page_exists_use_retry_to_reconcile")
        reset_missing_root(self.client, job_id)

    def saved_artifact(
        self, recording: Recording, *, resume: bool = False
    ) -> ArtifactRef | None:
        """保存済み成果物を選び、複数形式はmanifestで対応を確認する。"""
        candidates: list[ArtifactRef] = []
        native = (
            self.settings.data
            / "minutes_artifacts"
            / f"{recording.job_id}.minutes.json"
        )
        legacy = self.settings.data / "summaries" / f"{recording.job_id}.json"
        for path, kind in ((native, "minutes"), (legacy, "legacy_summary")):
            if path.is_symlink():
                raise Uncertain("notion_artifact_invalid", 300)
            if not path.exists():
                continue
            value = read_json(path)
            if kind == "minutes":
                validate_minutes(value)
            else:
                validate_summary(value)
            actual_kind: Literal["minutes", "legacy_summary", "legacy_record"] = (
                "minutes"
                if kind == "minutes"
                else "legacy_record"
                if value.get("version") == 2
                else "legacy_summary"
            )
            candidates.append(ArtifactRef(recording.job_id, path, actual_kind))
        if len(candidates) <= 1:
            return candidates[0] if candidates else None
        path = manifest_path(self.settings, recording.job_id)
        if path.is_symlink() or not path.is_file():
            raise Uncertain("notion_artifact_ambiguous", 300)
        manifest = read_json(path)
        recorded_at = recording.recorded_at_text or recording.recorded_at.isoformat()
        matching = [
            artifact
            for artifact in candidates
            if _fingerprint(
                {
                    "record": read_json(artifact.path),
                    "recorded_at": recorded_at,
                    "data_source_id": self.settings.data_source_id,
                }
            )
            == manifest.get("fingerprint")
        ]
        if len(matching) != 1:
            raise Uncertain("notion_artifact_ambiguous", 300)
        return matching[0]

    def _failure(
        self,
        job_id: str,
        status: Literal["waiting", "reconcile", "blocked"],
        code: str,
        delay: float = 0,
    ) -> PublishResult:
        """本文を含めず、既知のpage参照と理由コードだけを返す。"""
        page_id = page_url = None
        try:
            manifest = read_json(manifest_path(self.settings, job_id))
            page_id = manifest.get("page_id")
            page_url = manifest.get("page_url")
        except Retryable:
            pass
        return PublishResult(
            status,
            page_id if isinstance(page_id, str) else None,
            page_url if isinstance(page_url, str) else None,
            code,
            delay,
        )

    def _publish(
        self, recording: Recording, artifact: ArtifactRef, *, resume: bool
    ) -> dict[str, Any]:
        """保存済み入力と公開方式を検証し、固定計画だけを送る。"""
        if recording.job_id != artifact.job_id:
            raise Permanent("notion_artifact_job_mismatch")
        if artifact.path.is_symlink() or not artifact.path.is_file():
            raise Permanent("notion_artifact_missing")
        value = cast(dict[str, Any], read_json(artifact.path))
        recorded_at = (
            recording.recorded_at_text
            if recording.recorded_at_text is not None
            else recording.recorded_at.isoformat()
        )
        fingerprint = _fingerprint(
            {
                "record": value,
                "recorded_at": recorded_at,
                "data_source_id": self.settings.data_source_id,
            }
        )
        if artifact.kind == "minutes":
            path = manifest_path(self.settings, recording.job_id)
            if path.is_symlink():
                raise Permanent("notion_manifest_invalid")
            if path.exists():
                manifest = cast(dict[str, Any], read_json(path))
                if manifest.get("fingerprint") != fingerprint:
                    raise Permanent("notion_manifest_changed")
                payload = manifest["payload"]
                planned = manifest["operations"]
                identity = {
                    "payload": payload,
                    "operations": [
                        {k: op[k] for k in ("parent", "offset", "paths", "blocks")}
                        for op in planned
                    ],
                }
                if manifest.get("plan_hash") != _fingerprint(identity):
                    raise Permanent("notion_manifest_invalid")
            else:
                if resume:
                    raise Uncertain("notion_manifest_missing", delay=300)
                payload, blocks = render_minutes(
                    value, recording, self.settings.data_source_id
                )
                planned = _operations(blocks)
            return publish_plan(
                self.client,
                recording.job_id,
                fingerprint,
                payload,
                planned,
                resume=resume,
                native=True,
            )
        validate_summary(value)
        if artifact.kind == "legacy_record":
            if value.get("version") != 2:
                raise Permanent("notion_artifact_kind_mismatch")
            transcript = read_json(
                self.settings.data / "transcripts" / f"{recording.job_id}.json"
            )
            original = transcript.get("text")
            if (
                not isinstance(original, str)
                or value["provenance"]["source_hash"]
                != hashlib.sha256(original.encode()).hexdigest()
            ):
                raise Permanent("record_source_mismatch")
            return publish_record(
                self.client, recording.job_id, recorded_at, value, resume=resume
            )
        if artifact.kind != "legacy_summary" or value.get("version") == 2:
            raise Permanent("notion_artifact_kind_mismatch")
        payload = page_payload(
            self.settings.data_source_id, recording.job_id, recorded_at, value
        )
        page = find_page(self.client, recording.job_id)
        if page is None:
            if resume:
                raise Uncertain("notion_write_unconfirmed", delay=300)
            page = self.client.request("POST", "pages", payload, write=True)
        verify_properties(self.client, page["id"], payload["properties"])
        actual = _children(self.client, page["id"])
        _compare(actual, payload["children"])
        if any(node.get("has_children") for node in actual):
            raise Permanent("notion_content_mismatch")
        return page
