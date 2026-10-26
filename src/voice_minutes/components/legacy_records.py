"""旧v1/v2の読取検証と表示。生成処理は含まない。"""

import hashlib
import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from jsonschema import Draft202012Validator, ValidationError
from ..models.job import Permanent, Retryable

PART_SCHEMA = Path(__file__).resolve().parents[1] / "record-part.schema.json"
SUMMARY_SCHEMA = Path(__file__).resolve().parents[1] / "record-summary.schema.json"
SCHEMA = Path(__file__).resolve().parents[1] / "summary.schema.json"


@lru_cache
def schema_validator(path: Path) -> Draft202012Validator:
    """旧schemaを読み取る。"""
    return Draft202012Validator(json.loads(Path(path).read_text()))


def explicit_speakers(units: list[dict[str, Any]]) -> set[str]:
    """元本文から明示ラベルを取得する。"""
    text = "".join(u["text"] for u in units)
    return set(
        re.findall(
            r"(?m)^\s*([A-Za-zぁ-んァ-ヶ一-龥々ー][A-Za-zぁ-んァ-ヶ一-龥々ー \t]{0,39})[：:]",
            text,
        )
    )


def _skippable(text: str, reason: str) -> bool:
    """旧除外条件を保持する。"""
    text = re.sub(r"^[^：:\n]{1,40}[：:]", "", text.strip())
    plain = re.sub(r"[\s。、，,.！？!?ー〜~…]+", "", text)
    if reason == "filler":
        return plain in {
            "",
            "え",
            "あ",
            "えっと",
            "ええ",
            "あの",
            "その",
            "はい",
            "うん",
            "そうですね",
        }
    if reason == "greeting":
        return plain in {
            "こんにちは",
            "こんばんは",
            "おはよう",
            "おはようございます",
            "お疲れ様です",
            "お疲れさまです",
            "ありがとうございました",
            "失礼します",
        }
    return bool(
        re.fullmatch(r"[［\[(（](?:無音|拍手|音楽|通知音|笑い|ノイズ)[］\])）]", text)
    )


def validate_part(part: dict[str, Any], units: list[dict[str, Any]]) -> None:
    """旧部分成果物の参照と順序を検証する。"""
    try:
        schema_validator(PART_SCHEMA).validate(part)
        by_id = {u["id"]: u for u in units}
        positions = {u["id"]: i for i, u in enumerate(units)}
        speakers = explicit_speakers(units)
        used: list[str] = []
        ordered: list[int] = []
        for section in part["sections"]:
            ancestors: dict[str, int] = {}
            for entry in section["entries"]:
                ids = entry["source_ids"]
                if not ids or any(i not in by_id for i in ids):
                    raise ValueError("source reference")
                if entry["speaker"] is not None and entry["speaker"] not in speakers:
                    raise ValueError("speaker")
                parent = entry["reply_to"]
                if parent is not None and parent not in ancestors:
                    raise ValueError("reply reference")
                depth = ancestors[parent] + 1 if parent else 0
                if depth > 2:
                    raise ValueError("reply depth")
                for source_id in ids:
                    ancestors[source_id] = depth
                ordered.extend(positions[i] for i in ids)
                used.extend(ids)
        if ordered != sorted(ordered):
            raise ValueError("order")
        for excluded in part["excluded"]:
            if not excluded["source_ids"]:
                raise ValueError("empty exclusion")
            for source_id in excluded["source_ids"]:
                if source_id not in by_id or not _skippable(
                    by_id[source_id]["text"], excluded["reason"]
                ):
                    raise ValueError("substantive exclusion")
                used.append(source_id)
        if len(used) != len(set(used)) or set(used) != set(by_id):
            raise ValueError("coverage")
    except Exception as error:
        if isinstance(error, Retryable):
            raise
        raise Retryable("record_invalid_part") from None


def validate_record(record: dict[str, Any]) -> None:
    """旧v2の全体契約を検証する。"""
    try:
        if (
            set(record)
            != {"version", "sources", "sections", "excluded", "summary", "provenance"}
            or record["version"] != 2
        ):
            raise ValueError("version")
        units = record["sources"]
        text = "".join(u["text"] for u in units)
        cursor = 0
        for i, unit in enumerate(units, 1):
            if (
                unit["id"] != f"S{i:06}"
                or unit["start"] != cursor
                or unit["end"] != cursor + len(unit["text"])
            ):
                raise ValueError("source positions")
            cursor = unit["end"]
        if (
            record["provenance"]["source_hash"]
            != hashlib.sha256(text.encode()).hexdigest()
        ):
            raise ValueError("source hash")
        entries = [e for s in record["sections"] for e in s["entries"]]
        ids = [e["id"] for e in entries]
        if ids != [f"E{i:06}" for i in range(1, len(entries) + 1)]:
            raise ValueError("entry ids")
        by_id = {e["id"]: e for e in entries}
        part_sections = []
        for section in record["sections"]:
            clean = []
            for entry in section["entries"]:
                parent = entry["reply_to"]
                clean.append(
                    {k: v for k, v in entry.items() if k != "id"}
                    | {"reply_to": by_id[parent]["source_ids"][0] if parent else None}
                )
            part_sections.append(section | {"entries": clean})
        validate_part(
            {"sections": part_sections, "excluded": record["excluded"]}, units
        )
        _validate_summary(record["summary"], by_id, explicit_speakers(units))
    except Exception as error:
        if isinstance(error, Retryable):
            raise
        raise Retryable("record_invalid_contract") from None


def _validate_summary(
    summary: dict[str, Any], by_id: dict[str, Any], speakers: set[str]
) -> None:
    """旧まとめの参照を検証する。"""
    schema_validator(SUMMARY_SCHEMA).validate(summary)
    references = [summary["overview_refs"]]
    for key in ("highlights", "decisions", "todos", "open_questions", "uncertainties"):
        references.extend(item["entry_ids"] for item in summary[key])
    for refs in references:
        if (by_id and not refs) or any(ref not in by_id for ref in refs):
            raise ValueError("summary reference")
    if any(name not in speakers for name in summary["participants"]):
        raise ValueError("participants")
    for todo in summary["todos"]:
        _validate_attribution(todo, by_id)


def _validate_attribution(todo: dict[str, Any], by_id: dict[str, Any]) -> None:
    """旧担当者と期限の根拠を検証する。"""
    evidence = " ".join(
        by_id[i]["text"] + " " + (by_id[i]["speaker"] or "") for i in todo["entry_ids"]
    )
    if any(
        todo[key] is not None and todo[key] not in evidence
        for key in ("assignee", "due")
    ):
        raise ValueError("task attribution")


def rich(text: str) -> list[dict[str, Any]]:
    """Notionの文字数上限で分ける。"""
    return [
        {"type": "text", "text": {"content": text[i : i + 1900]}}
        for i in range(0, len(text), 1900)
    ]


def block(kind: str, text: str, **extra: Any) -> dict[str, Any]:
    """文字列をNotion blockへ変換する。"""
    return {"object": "block", "type": kind, kind: {"rich_text": rich(text), **extra}}


LABELS = {
    "打ち合わせ": [
        ("topics", "議題"),
        ("context", "背景"),
        ("wishes", "意向"),
        ("ideas", "候補の案"),
        ("concerns", "懸念"),
        ("insights", "気づき"),
    ],
    "家族": [
        ("topics", "話題"),
        ("context", "相談と事情・希望"),
        ("wishes", "相談と事情・希望"),
        ("ideas", "出た案"),
        ("concerns", "気になる点"),
        ("insights", "気づき"),
    ],
    "アイデア": [
        ("context", "きっかけ"),
        ("ideas", "候補の案"),
        ("topics", "論点"),
        ("wishes", "実現したいこと"),
        ("concerns", "懸念・未解決の問い"),
        ("insights", "気づき"),
    ],
    "雑談": [
        ("topics", "話題・経験談"),
        ("context", "話題・経験談"),
        ("wishes", "発言された希望"),
        ("ideas", "出た案"),
        ("concerns", "気になる点"),
        ("insights", "考え・気づき"),
    ],
}
DECISION_LABELS = {
    "打ち合わせ": "決定事項",
    "家族": "合意したこと・約束",
    "アイデア": "採用・決定したこと",
    "雑談": "決定・約束",
}
EMPTY = "文字起こし上、明示された事項なし。"


def record_blocks(record: dict[str, Any]) -> list[dict[str, Any]]:
    """旧v2の表示順・階層を維持する。"""
    validate_record(record)
    summary = record["summary"]
    category = summary["category"]
    result = [
        block("heading_2", "まとめ"),
        block("heading_3", "概要"),
        block("paragraph", summary["overview"]),
    ]
    groups: dict[str, list[str]] = {}
    for kind, label in LABELS[category]:
        values = [
            item["text"] for item in summary["highlights"] if item["kind"] == kind
        ]
        if values:
            groups.setdefault(label, []).extend(values)
    if category == "アイデア" and summary["open_questions"]:
        groups.setdefault("懸念・未解決の問い", []).extend(
            item["text"] for item in summary["open_questions"]
        )
    for label, values in groups.items():
        result.append(block("heading_3", label))
        result.extend(block("bulleted_list_item", text) for text in values)
    result.append(block("heading_3", DECISION_LABELS[category]))
    if summary["decisions"]:
        result.extend(
            block("bulleted_list_item", item["text"]) for item in summary["decisions"]
        )
    else:
        result.append(block("paragraph", EMPTY))
    result.append(block("heading_3", "次の行動" if category == "アイデア" else "ToDo"))
    for todo in summary["todos"]:
        details = " / ".join(
            value for value in [todo["assignee"], todo["due"]] if value
        )
        result.append(
            block(
                "to_do",
                todo["task"] + (f"（{details}）" if details else ""),
                checked=False,
            )
        )
    if not summary["todos"]:
        result.append(block("paragraph", EMPTY))
    if category != "アイデア" and summary["open_questions"]:
        result.append(block("heading_3", "未決事項"))
        result.extend(
            block("bulleted_list_item", item["text"])
            for item in summary["open_questions"]
        )
    result.append(block("heading_2", "詳細記録"))
    for number, section in enumerate(record["sections"], 1):
        result.append(
            block("heading_3", f"{number}. {section['topic']}（{section['category']}）")
        )
        nodes: dict[str, Any] = {}
        active_branch: list[str] = []
        for entry in section["entries"]:
            label = (entry["speaker"] or "話者不明") + ": "
            node = block("bulleted_list_item", entry["text"])
            node["bulleted_list_item"]["rich_text"].insert(
                0,
                {
                    "type": "text",
                    "text": {"content": label},
                    "annotations": {"bold": True},
                },
            )
            nodes[entry["id"]] = node
            parent_id = entry["reply_to"]
            if parent_id in active_branch:
                active_branch = active_branch[: active_branch.index(parent_id) + 1]
                parent = nodes[parent_id]["bulleted_list_item"]
                parent.setdefault("children", []).append(node)
            else:
                result.append(node)
                active_branch = []
            active_branch.append(entry["id"])
    result.append(block("heading_2", "不確実な情報"))
    if summary["uncertainties"]:
        result.extend(
            block("bulleted_list_item", item["text"])
            for item in summary["uncertainties"]
        )
    else:
        result.append(block("paragraph", "特になし。"))
    return result


def page_payload(
    data_source_id: str, job_id: str, recorded_at: str, s: dict[str, Any]
) -> dict[str, Any]:
    """旧形式の属性と初回本文をそのまま構築する。"""
    validate_summary(s)
    detailed = s.get("version") == 2
    if detailed:
        s = s["summary"]
        recorded_at = (
            datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
            .date()
            .isoformat()
        )

    def block(kind: str, text: str, **more: Any) -> dict[str, Any]:
        """旧page本文のblockを構築する。"""
        return {
            "object": "block",
            "type": kind,
            kind: {"rich_text": rich(text), **more},
        }

    payload = {
        "parent": {"type": "data_source_id", "data_source_id": data_source_id},
        "properties": {
            "タイトル": {"title": rich(s["title"])},
            "録音日時": {"date": {"start": recorded_at}},
            "カテゴリ": {"multi_select": [{"name": s["category"]}]},
            "参加者": {
                "multi_select": [{"name": v} for v in dict.fromkeys(s["participants"])]
            },
            "ToDo有無": {"checkbox": bool(s["todos"])},
            "処理ID": {"rich_text": rich(job_id)},
        },
    }
    if detailed:
        return payload | {"children": [block("paragraph", "記録を整理中")]}
    children = [block("heading_2", "概要"), block("paragraph", s["overview"])]
    sections = [
        ("重要な論点", "topics"),
        ("決定事項", "decisions"),
        ("未決事項", "open_questions"),
        ("アイデア・気づき", "ideas"),
        ("不確実な情報", "uncertainties"),
    ]
    for title, key in sections:
        if s[key]:
            children.append(block("heading_2", title))
            children.extend(block("bulleted_list_item", v) for v in s[key])
    if s["todos"]:
        children.append(block("heading_2", "ToDo"))
        for t in s["todos"]:
            details = " / ".join(v for v in [t["assignee"], t["due"]] if v)
            children.append(
                block(
                    "to_do",
                    t["task"] + ("（" + details + "）" if details else ""),
                    checked=False,
                )
            )
    children.append(
        block(
            "paragraph",
            "AIによる整理です。聞き取りと要約の誤りは原音で確認してください。",
        )
    )
    return payload | {"children": children}


def validate_summary(value: dict[str, Any]) -> None:
    """保存済み旧v1/v2を生成せず検証する。"""
    if value.get("version") == 2:
        validate_record(value)
    else:
        try:
            schema_validator(SCHEMA).validate(value)
        except ValidationError:
            raise Permanent("legacy_invalid_summary") from None
