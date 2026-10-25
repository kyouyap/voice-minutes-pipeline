"""Human-readable Notion blocks; provenance stays in the local record."""

from .records import validate_record


def rich(text):
    return [
        {"type": "text", "text": {"content": text[i : i + 1900]}}
        for i in range(0, len(text), 1900)
    ]


def block(kind, text, **extra):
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


def record_blocks(record):
    validate_record(record)
    summary = record["summary"]
    category = summary["category"]
    speaker_labels = {
        s["source_id"]: s["display_name"]
        for s in record.get("annotations", {}).get("speakers", [])
    }
    result = [
        block("heading_2", "まとめ"),
        block("heading_3", "概要"),
        block("paragraph", summary["overview"]),
    ]
    groups = {}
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
        nodes, active_branch = {}, []
        for entry in section["entries"]:
            candidates = {speaker_labels.get(s) for s in entry["source_ids"]}
            fallback = (
                next(iter(candidates))
                if len(candidates) == 1 and None not in candidates
                else None
            )
            label = (
                entry["speaker"]
                or fallback
                or ("この発言の話し手" if record["version"] == 3 else "話者不明")
            ) + ": "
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
