"""Stage and verify a new record, then archive only previously owned blocks."""

import dataclasses
import json
import re
import sqlite3
from contextlib import closing

from .pipeline import Permanent, Retryable, Uncertain, atomic_json
from .publishing import (
    _canonical,
    _children,
    _compare,
    _fingerprint,
    _operations,
    manifest_path,
)
from .rendering import block, record_blocks


def revision_path(cfg, request):
    if not all(
        re.fullmatch("[A-Za-z0-9_-]{1,128}", s)
        for s in (request.recording_id, request.revision_id)
    ):
        raise Permanent("invalid_revision_id")
    return (
        cfg.data
        / "summaries/revisions"
        / request.recording_id
        / (request.revision_id + ".publish.json")
    )


def _job(client, request, *, manifest=None):
    with closing(sqlite3.connect(client.cfg.data / "state.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT * FROM jobs WHERE id=?", (request.recording_id,)
        ).fetchone()
        private = db.execute(
            "SELECT 1 FROM private_intents WHERE id=?", (request.recording_id,)
        ).fetchone()
        if not row or row["stage"] != "done":
            raise Permanent("revision_original_not_complete")
        if row["visibility"] != "normal" or private:
            raise Permanent("revision_local_only")
        work = db.execute(
            "SELECT rowid,* FROM memory_revisions WHERE scope='normal' AND id=?",
            (request.revision_id,),
        ).fetchone()
        if work and not (manifest and manifest["phase"] in ("archiving", "complete")):
            newer = db.execute(
                "SELECT 1 FROM memory_revisions WHERE scope='normal' AND recording_id=? AND rowid>? "
                "AND state NOT IN ('superseded','failed')",
                (request.recording_id, work["rowid"]),
            ).fetchone()
            if work["state"] == "superseded" or newer:
                raise Permanent("revision_superseded")
        return dict(row)


def _property_value(prop):
    if "title" in prop or "rich_text" in prop:
        spans = prop.get("title", prop.get("rich_text"))
        return _canonical({"type": "paragraph", "paragraph": {"rich_text": spans}})
    if "multi_select" in prop:
        return sorted(p["name"] for p in prop["multi_select"])
    if "checkbox" in prop:
        return prop["checkbox"]
    if "date" in prop:
        return (
            {k: v for k, v in prop["date"].items() if v is not None}
            if prop["date"]
            else None
        )
    raise Permanent("revision_property_type")


def _properties(actual, expected):
    try:
        return _fingerprint(
            {k: _property_value(actual[k]) for k in expected}
        ) == _fingerprint({k: _property_value(v) for k, v in expected.items()})
    except KeyError:
        return False


def _tree(client, node):
    try:
        canonical = _canonical(node)
    except (KeyError, TypeError):
        raise Permanent("notion_content_mismatch") from None
    return {
        "id": node["id"],
        "canonical": canonical,
        "children": [_tree(client, n) for n in _children(client, node["id"])]
        if node.get("has_children")
        else [],
    }


def _forest(operations, *, skip_status=False):
    children = {}
    ids = {}
    for op in operations:
        if op["state"] != "confirmed":
            raise Permanent("revision_incomplete_operations")
        if len(op["paths"]) != len(op["ids"]):
            raise Permanent("revision_invalid_operation_ids")
        for path, node, node_id in zip(op["paths"], op["blocks"], op["ids"]):
            ids[path] = (node_id, node)
            children.setdefault(op["parent"], []).append(path)

    def visit(path):
        node_id, node = ids[path]
        return {
            "id": node_id,
            "canonical": _canonical(node),
            "children": [visit(p) for p in children.get(path, [])],
        }

    return [
        visit(p) for p in children.get(None, []) if not (skip_status and p == "000000")
    ]


def _verify_forest(client, page_id, expected):
    roots = _children(client, page_id)
    owned = {n["id"] for n in expected}
    actual = [n for n in roots if n["id"] in owned]
    if [n["id"] for n in actual] != [n["id"] for n in expected]:
        raise Permanent("revision_owned_root_changed")
    trees = [_tree(client, n) for n in actual]
    if _fingerprint(trees) != _fingerprint(expected):
        raise Permanent("revision_generated_content_changed")


def _shape(tree):
    return _fingerprint(
        {
            "canonical": tree["canonical"],
            "children": [_shape(c) for c in tree["children"]],
        }
    )


def _adopt(client, page_id, record):
    """Historical completed pages predate manifests. Claim only a unique full tree match."""
    planned = _operations(record_blocks(record))
    for op in planned:
        op.update(state="confirmed", ids=op["paths"])
    expected = _forest(planned)
    actual = []
    for root in _children(client, page_id):
        try:
            actual.append(_tree(client, root))
        except Permanent:
            actual.append({"id": root["id"], "canonical": None, "children": []})
    a = [_shape(t) for t in actual]
    e = [_shape(t) for t in expected]
    # Count ordered matches, capped at two. Duplicate text cannot confer ownership.
    counts = [bytearray(len(a) + 1) for _ in range(len(e) + 1)]
    counts[-1][:] = bytes([1]) * (len(a) + 1)
    for i in range(len(e) - 1, -1, -1):
        for j in range(len(a) - 1, -1, -1):
            counts[i][j] = min(
                2, counts[i][j + 1] + (counts[i + 1][j + 1] if e[i] == a[j] else 0)
            )
    if counts[0][0] != 1:
        raise Permanent("revision_historical_ownership_ambiguous")
    selected = []
    i = j = 0
    while i < len(e):
        if e[i] == a[j] and counts[i + 1][j + 1]:
            selected.append(actual[j])
            i += 1
        j += 1
    return selected


def _old_forest(client, request, row, pointer):
    if pointer.is_file():
        previous = json.loads(pointer.read_text())
        prior = revision_path(
            client.cfg,
            dataclasses.replace(request, revision_id=previous["revision_id"]),
        )
        saved = json.loads(prior.read_text())
        if not saved.get("complete"):
            raise Permanent("revision_previous_incomplete")
        return _forest(saved["operations"], skip_status=True), saved["properties"]
    original = manifest_path(client.cfg, request.recording_id)
    record = json.loads(
        (client.cfg.data / "summaries" / (request.recording_id + ".json")).read_text()
    )
    from .integrations import page_payload

    properties = page_payload(
        client.cfg.data_source_id, request.recording_id, row["recorded_at"], record
    )["properties"]
    if original.is_file():
        saved = json.loads(original.read_text())
        if not saved.get("complete") or saved.get("page_id") != row["notion_id"]:
            raise Permanent("revision_original_not_complete")
        return _forest(saved["operations"]), properties
    return _adopt(client, row["notion_id"], record), properties


def _sent_result(client, manifest, op):
    parent = (
        manifest["block_ids"][op["parent"]]
        if op["parent"] is not None
        else manifest["page_id"]
    )
    remote = _children(client, parent)
    new = [n for n in remote if n["id"] not in op["baseline_ids"]]
    count = len(op["blocks"])
    candidates = []
    for offset in range(len(new) - count + 1):
        try:
            _compare(new[offset : offset + count], op["blocks"])
        except Permanent:
            continue
        candidates.append(new[offset : offset + count])
    if not candidates:
        raise Uncertain("revision_append_unconfirmed", delay=300)
    if len(candidates) != 1:
        raise Permanent("revision_append_ambiguous")
    return candidates[0]


def _archive(client, node_id):
    node = client.request("GET", "blocks/" + node_id)
    if not node.get("in_trash"):
        client.request("PATCH", "blocks/" + node_id, {"in_trash": True}, write=True)
    if not client.request("GET", "blocks/" + node_id).get("in_trash"):
        raise Uncertain("revision_archive_unconfirmed")


def publish_revision(client, request, record, *, resume=False):
    from .integrations import page_payload

    path = revision_path(client.cfg, request)
    manifest = json.loads(path.read_text()) if path.is_file() else None
    row = _job(client, request, manifest=manifest)
    pointer = path.parent / "current.json"
    fingerprint = _fingerprint(
        {"request": dataclasses.asdict(request), "record": record}
    )
    planned = _operations([block("paragraph", "記録を更新中"), *record_blocks(record)])
    if manifest is not None:
        if manifest["fingerprint"] != fingerprint:
            raise Permanent("revision_manifest_changed")

        def frozen(op):
            return {k: op[k] for k in ("parent", "offset", "paths", "blocks")}

        if [frozen(op) for op in manifest["operations"]] != [
            frozen(op) for op in planned
        ]:
            raise Permanent("revision_manifest_changed")
    else:
        if resume:
            raise Uncertain("revision_manifest_missing")
        old, old_properties = _old_forest(client, request, row, pointer)
        _verify_forest(client, row["notion_id"], old)
        page = client.request("GET", "pages/" + row["notion_id"])
        if not _properties(page["properties"], old_properties):
            raise Permanent("revision_old_properties_changed")
        manifest = {
            "version": 1,
            "fingerprint": fingerprint,
            "request": dataclasses.asdict(request),
            "page_id": row["notion_id"],
            "page_url": row["notion_url"],
            "old_snapshot": old,
            "old_properties": old_properties,
            "operations": planned,
            "block_ids": {},
            "phase": "staging",
            "properties": page_payload(
                client.cfg.data_source_id,
                request.recording_id,
                row["recorded_at"],
                record,
            )["properties"],
            "property_state": "new",
            "archive_states": {n["id"]: "new" for n in old},
            "complete": False,
        }
        atomic_json(path, manifest)

    def save():
        atomic_json(path, manifest)

    if manifest.get("abandoned"):
        raise Permanent("revision_abandoned")
    page_id = manifest["page_id"]
    if manifest["phase"] == "staging":
        _verify_forest(client, page_id, manifest["old_snapshot"])
        for op in manifest["operations"]:
            _job(client, request, manifest=manifest)
            if op["state"] == "confirmed":
                continue
            parent = (
                manifest["block_ids"][op["parent"]]
                if op["parent"] is not None
                else page_id
            )
            if op["state"] == "sent":
                created = _sent_result(client, manifest, op)
            else:
                op["baseline_ids"] = [n["id"] for n in _children(client, parent)]
                op["state"] = "sent"
                save()
                try:
                    created = client.request(
                        "PATCH",
                        f"blocks/{parent}/children",
                        {"children": op["blocks"]},
                        write=True,
                    )["results"]
                except Uncertain:
                    raise
                except Retryable:
                    op["state"] = "new"
                    save()
                    raise
            _compare(created, op["blocks"])
            if any(not n.get("id") for n in created):
                raise Uncertain("revision_append_unconfirmed")
            op["ids"] = [n["id"] for n in created]
            manifest["block_ids"].update(zip(op["paths"], op["ids"]))
            op["state"] = "confirmed"
            save()
        _verify_forest(client, page_id, _forest(manifest["operations"]))
        _job(client, request, manifest=manifest)
        current = client.request("GET", "pages/" + page_id)["properties"]
        if manifest["property_state"] == "new" and not _properties(
            current, manifest["old_properties"]
        ):
            raise Permanent("revision_old_properties_changed")
        if not _properties(current, manifest["properties"]):
            if not _properties(current, manifest["old_properties"]):
                raise Permanent("revision_properties_changed")
            manifest["property_state"] = "sent"
            save()
            client.request(
                "PATCH",
                "pages/" + page_id,
                {"properties": manifest["properties"]},
                write=True,
            )
        if not _properties(
            client.request("GET", "pages/" + page_id)["properties"],
            manifest["properties"],
        ):
            raise Uncertain("revision_properties_unverified")
        manifest["property_state"] = "confirmed"
        # Last full read of both versions before removing any old generated root.
        _verify_forest(client, page_id, manifest["old_snapshot"])
        _verify_forest(client, page_id, _forest(manifest["operations"]))
        _job(client, request, manifest=manifest)
        manifest["phase"] = "archiving"
        save()
    if manifest["phase"] == "archiving":
        for old in manifest["old_snapshot"]:
            node_id = old["id"]
            if manifest["archive_states"][node_id] == "confirmed":
                continue
            _job(client, request, manifest=manifest)
            current = client.request("GET", "blocks/" + node_id)
            if not current.get("in_trash"):
                # Includes nested human edits, checked immediately before this root is archived.
                _verify_forest(client, page_id, [old])
                if not _properties(
                    client.request("GET", "pages/" + page_id)["properties"],
                    manifest["properties"],
                ):
                    raise Uncertain("revision_properties_unverified")
                manifest["archive_states"][node_id] = "sent"
                save()
                _archive(client, node_id)
            elif manifest["archive_states"][node_id] == "new":
                raise Permanent("revision_old_root_removed")
            manifest["archive_states"][node_id] = "confirmed"
            save()
        _verify_forest(
            client, page_id, _forest(manifest["operations"], skip_status=True)
        )
        _archive(client, manifest["block_ids"]["000000"])
    _verify_forest(client, page_id, _forest(manifest["operations"], skip_status=True))
    roots = _children(client, page_id)
    present = {n["id"] for n in roots}
    if (
        present.intersection(manifest["archive_states"])
        or manifest["block_ids"]["000000"] in present
    ):
        raise Uncertain("revision_old_content_still_present")
    if not _properties(
        client.request("GET", "pages/" + page_id)["properties"], manifest["properties"]
    ):
        raise Uncertain("revision_properties_unverified")
    manifest.update(phase="complete", complete=True)
    save()
    atomic_json(
        pointer, {"revision_id": request.revision_id, "fingerprint": fingerprint}
    )
    return {
        "id": page_id,
        "url": manifest["page_url"],
        "revision_id": request.revision_id,
        "complete": True,
    }


def discard_staged_revision(client, request):
    """Supersession may discard our staged blocks only while all old roots survive."""
    path = revision_path(client.cfg, request)
    if not path.is_file():
        return {"abandoned": True}
    manifest = json.loads(path.read_text())
    if manifest.get("abandoned"):
        return {"abandoned": True}
    if manifest["phase"] != "staging":
        raise Permanent("revision_cannot_discard_after_archive")
    page_id = manifest["page_id"]
    _verify_forest(client, page_id, manifest["old_snapshot"])
    for op in manifest["operations"]:
        if op["state"] == "sent":
            created = _sent_result(client, manifest, op)
            op["ids"] = [n["id"] for n in created]
            manifest["block_ids"].update(zip(op["paths"], op["ids"]))
            op["state"] = "confirmed"
            atomic_json(path, manifest)
    completed = [op for op in manifest["operations"] if op["state"] == "confirmed"]
    forest = _forest(completed)
    states = manifest.setdefault(
        "discard_states", {node["id"]: "new" for node in forest}
    )
    remaining = []
    for node in forest:
        state = states[node["id"]]
        if state == "confirmed":
            continue
        if state == "sent" and client.request("GET", "blocks/" + node["id"]).get(
            "in_trash"
        ):
            states[node["id"]] = "confirmed"
            atomic_json(path, manifest)
        else:
            remaining.append(node)
    _verify_forest(client, page_id, remaining)
    current = client.request("GET", "pages/" + page_id)["properties"]
    if not _properties(current, manifest["old_properties"]):
        if not _properties(current, manifest["properties"]):
            raise Permanent("revision_properties_changed")
        client.request(
            "PATCH",
            "pages/" + page_id,
            {"properties": manifest["old_properties"]},
            write=True,
        )
        if not _properties(
            client.request("GET", "pages/" + page_id)["properties"],
            manifest["old_properties"],
        ):
            raise Uncertain("revision_properties_unverified")
    for node in forest:
        if states[node["id"]] == "confirmed":
            continue
        current = client.request("GET", "blocks/" + node["id"])
        if not current.get("in_trash"):
            _verify_forest(client, page_id, [node])
            states[node["id"]] = "sent"
            atomic_json(path, manifest)
            _archive(client, node["id"])
        states[node["id"]] = "confirmed"
        atomic_json(path, manifest)
    _verify_forest(client, page_id, manifest["old_snapshot"])
    manifest["abandoned"] = True
    atomic_json(path, manifest)
    return {"abandoned": True}
