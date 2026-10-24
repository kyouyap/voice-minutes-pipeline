"""Resumable Notion publication with readback and no visible machine markers."""

import copy
import hashlib
import json
from urllib.parse import urlencode

from .pipeline import Permanent, Retryable, Uncertain, atomic_json
from .rendering import block, record_blocks


def _fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def _canonical(node):
    kind = node["type"]
    body = node[kind]
    spans = []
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


def _operations(blocks):
    operations = []

    def visit(nodes, parent):
        batch, paths, size, offset = [], [], 0, 0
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


def _children(client, parent_id):
    values, cursor, seen = [], None, set()
    while True:
        query = {"page_size": 100}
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


def _compare(actual, expected, ids=None):
    if len(actual) != len(expected) or any(
        _canonical(a) != _canonical(e) for a, e in zip(actual, expected)
    ):
        raise Permanent("notion_content_mismatch")
    if ids is not None and [n["id"] for n in actual] != ids:
        raise Permanent("notion_content_mismatch")


def manifest_path(cfg, job_id):
    return cfg.data / "summaries" / (job_id + ".publish.json")


def reset_missing_root(client, job_id):
    """Only for the CLI's explicit confirmed-missing recovery, never automatic."""
    if client.find(job_id):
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


def publish_record(client, job_id, recorded_at, record, *, resume=False):
    from .integrations import page_payload

    path = manifest_path(client.cfg, job_id)
    fingerprint = _fingerprint(
        {
            "record": record,
            "recorded_at": recorded_at,
            "data_source_id": client.cfg.data_source_id,
        }
    )
    planned = _operations(record_blocks(record))
    if path.is_file():
        try:
            manifest = json.loads(path.read_text())
        except (OSError, ValueError):
            raise Permanent("notion_manifest_invalid") from None
        if manifest.get("fingerprint") != fingerprint:
            raise Permanent("notion_manifest_changed")
        try:

            def frozen(op):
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
        if client.find(job_id):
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
        atomic_json(path, manifest)

    def save():
        atomic_json(path, manifest)

    if not manifest["page_id"]:
        if manifest["create_state"] == "sent":
            page = client.find(job_id)
            if not page:
                raise Uncertain("notion_write_unconfirmed", delay=300)
        else:
            if client.find(job_id):
                raise Permanent("notion_manifest_missing")
            manifest["create_state"] = "sent"
            save()
            try:
                page = client.request(
                    "POST",
                    "pages",
                    page_payload(
                        client.cfg.data_source_id, job_id, recorded_at, record
                    ),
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
    status = block("paragraph", "記録を整理中")
    if not manifest["status_id"]:
        roots = _children(client, page_id)
        _compare(roots, [status])
        manifest["status_id"] = roots[0]["id"]
        save()

    def parent_id(parent):
        return manifest["block_ids"][parent] if parent is not None else page_id

    def preceding(parent, offset):
        expected, ids = [], []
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

    def verify(finishing):
        parents = {None} | {op["parent"] for op in manifest["operations"]}
        nodes = {}
        for parent in parents:
            expected, ids = [], []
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
            "PATCH", f"blocks/{manifest['status_id']}", {"archived": True}, write=True
        )
    verify(True)
    manifest["complete"] = True
    save()
    return {"id": page_id, "url": manifest["page_url"]}
