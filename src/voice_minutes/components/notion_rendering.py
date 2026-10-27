"""nativeの本文を推定・再要約せずNotion表示へ対応付ける。"""

from __future__ import annotations

import re
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token

from ..models.job import GenerationPending
from ..models.recording import Recording
from .legacy_records import block, rich
from ..models.minutes_validation import (
    is_coverage_footer,
    minutes_sections,
    named_item,
    validate_minutes,
)

HEADINGS = {
    "Summary": "概要",
    "Key Points": "要点",
    "Decisions": "決定事項",
    "Action Items": "ToDo",
    "Open Questions": "未決事項",
    "Commitments": "実施表明",
    "Edited Transcript": "詳細記録",
    "Uncertainties": "不確実な情報",
}


class SpeakerDisplay:
    """同録音の話者位置だけへ対応表を適用する。"""

    def __init__(self, frontmatter: dict[str, Any], body: str):
        """匿名ラベルと警告を、元データを変更せず取得する。"""
        self.collapsed = any(
            warning.get("step") == "attribution"
            and warning.get("reason") == "diarization_collapsed"
            for warning in frontmatter.get("processing_warnings", [])
        )
        self.names: dict[str, str] = {
            item["speaker_label"]: item["name"]
            for item in frontmatter.get("speaker_map", [])
            if isinstance(item.get("name"), str) and item["name"].strip()
        }
        labels = list(
            dict.fromkeys(re.findall(r"(?m)^\s*(?:- |\[)(SPEAKER_[A-Za-z0-9_]+)", body))
        )
        anonymous = [label for label in labels if label not in self.names]
        self.anonymous = {
            label: f"話者{index}" for index, label in enumerate(anonymous, 1)
        }

    def identity(self, label: str) -> str:
        """名前、同録音の匿名ラベル、不明の順で表示値を返す。"""
        if self.collapsed:
            return "話者不明"
        return self.names.get(label, self.anonymous.get(label, label))

    def assignee(self, text: str) -> str:
        """担当者と明示された欄だけを変換し、作業本文中の言及を保持する。"""
        return re.sub(
            r"([（(]担当[:：]\s*)([^ /）)]+)",
            lambda match: match[1] + self.identity(match[2]),
            text,
        )

    def text(self, text: str, *, identity_position: bool) -> str:
        """発言または担当者の先頭だけを変え、発言内の人名を置換しない。"""
        if not identity_position:
            return text
        match = re.match(r"^([^:\n：]+)([:：])", text)
        if match:
            label = match[1]
            if (
                label in self.names
                or label in self.anonymous
                or label == "話者不明"
                or (self.collapsed and label in self.names.values())
            ):
                return self.identity(label) + text[len(label) :]
        return text


def inline_text(token: Token) -> str:
    """対応できるinlineだけを内容保持して文字列へ変換する。"""
    result = ""
    for child in token.children or []:
        if child.type in {"text", "code_inline"}:
            result += child.content
        elif child.type in {"softbreak", "hardbreak"}:
            result += "\n"
        elif child.type not in {"strong_open", "strong_close", "em_open", "em_close"}:
            raise GenerationPending("minutes_unsupported_markdown", delay=300)
    return result


def render_minutes(
    value: dict[str, Any], recording: Recording, data_source_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """見出し・段落・最大3段の一覧を原順で表示し、生のTranscriptは除外する。

    Args:
        value: 変更しないnative JSON snapshot。
        recording: 録音日時と処理ID。
        data_source_id: 保存先のNotion data source。

    Returns:
        ページ作成payloadと、分割送信用の本文block一覧。

    Raises:
        GenerationPending: 内容を保つ表示変換ができない場合。
    """
    validate_minutes(value)
    frontmatter = value["frontmatter"]
    body = value["body"]
    named = "meeting_record" in frontmatter
    if named:
        sections = minutes_sections(body)
        body = "\n\n".join(
            f"## {name}\n\n{sections.get(name) or '文字起こし上、明示された事項なし'}"
            for name in ("Decisions", "Action Items", "Edited Transcript")
        )
    speakers = SpeakerDisplay({} if named else frontmatter, "" if named else body)
    tokens = MarkdownIt("commonmark").parse(body)
    roots: list[dict[str, Any]] = []
    lists: list[str] = []
    items: list[dict[str, Any] | None] = []
    section = ""
    has_todos = False
    index = 0

    def append(node: dict[str, Any]) -> None:
        """現在の一覧親へ、原順を変えずblockを追加する。"""
        if len(items) > 1:
            parent = items[-2]
            if parent is None:
                raise GenerationPending("minutes_unsupported_markdown", delay=300)
            parent[parent["type"]].setdefault("children", []).append(node)
        else:
            roots.append(node)

    while index < len(tokens):
        token = tokens[index]
        kind = token.type
        if kind == "blockquote_open" and is_coverage_footer(tokens, index):
            index += 5
            continue
        if kind == "heading_open":
            if lists:
                raise GenerationPending("minutes_unsupported_markdown", delay=300)
            heading = inline_text(tokens[index + 1])
            if token.tag == "h2" and heading == "Transcript":
                # nativeでは最後の正式節。raw本文内の見出しで公開を再開しない。
                break
            if token.tag == "h2":
                section = heading
            if section != "Transcript":
                level = int(token.tag[1:])
                if level > 3:
                    raise GenerationPending("minutes_unsupported_markdown", delay=300)
                label = (
                    {"Action Items": "TODO", "Edited Transcript": "議事メモ"}.get(
                        heading
                    )
                    if named
                    else None
                )
                append(
                    block(f"heading_{level}", label or HEADINGS.get(heading, heading))
                )
            index += 3
            continue
        if section == "Transcript":
            index += 1
            continue
        if kind in {"bullet_list_open", "ordered_list_open"}:
            lists.append(
                "numbered_list_item"
                if kind == "ordered_list_open"
                else "bulleted_list_item"
            )
            if len(lists) > 3:
                raise GenerationPending("minutes_markdown_too_deep", delay=300)
        elif kind in {"bullet_list_close", "ordered_list_close"}:
            lists.pop()
        elif kind == "list_item_open":
            items.append(None)
        elif kind == "list_item_close":
            items.pop()
        elif kind == "paragraph_open":
            text = inline_text(tokens[index + 1])
            identity_position = section in {
                "Edited Transcript",
                "Action Items",
                "Commitments",
            }
            checked = re.match(r"^\[([ xX])\] ", text)
            if checked:
                text = text[4:]
            if not named:
                text = speakers.text(text, identity_position=identity_position)
            if section == "Action Items" and not named:
                text = speakers.assignee(text)
            if (
                named
                and section == "Action Items"
                and lists
                and not re.search(r"期限\s*[:：]\s*[^\s）)]", text)
            ):
                text += "（期限: 未定）"
            node_kind = lists[-1] if lists else "paragraph"
            if (checked and not named) or (section == "Action Items" and lists):
                node_kind = "to_do"
            node = block(
                node_kind,
                text,
                **(
                    {"checked": checked[1].lower() == "x" if checked else False}
                    if node_kind == "to_do"
                    else {}
                ),
            )
            if named and section == "Edited Transcript":
                name, content = named_item(tokens[index + 1])
                name_rich = rich(name)
                for span in name_rich:
                    span["annotations"] = {"bold": True}
                node[node_kind]["rich_text"] = name_rich + rich(content)
            if items and items[-1] is not None:
                # A second paragraph belongs to the current list item, not its parent.
                current = items[-1]
                assert current is not None
                current[current["type"]].setdefault("children", []).append(
                    block("paragraph", text)
                )
            else:
                append(node)
                if items:
                    items[-1] = node
            has_todos = has_todos or (
                section == "Action Items" and (bool(lists) or not named)
            )
            index += 3
            continue
        else:
            raise GenerationPending("minutes_unsupported_markdown", delay=300)
        index += 1
    attendees = (
        frontmatter["meeting_record"]["speakers"]
        if named
        else frontmatter.get("attendees", [])
    )
    if not isinstance(attendees, list) or any(
        not isinstance(name, str) for name in attendees
    ):
        raise GenerationPending("minutes_invalid_attendees", delay=300)
    names = (
        list(attendees)
        if named
        else list(dict.fromkeys(speakers.identity(name) for name in attendees))
    )
    if not names:
        names = list(
            dict.fromkeys(
                speakers.identity(label)
                for label in [*speakers.names, *speakers.anonymous]
            )
        )
    category = frontmatter.get("category")
    if category not in {"打ち合わせ", "家族", "アイデア", "雑談"}:
        raise GenerationPending("minutes_invalid_category", delay=300)
    properties = {
        "タイトル": {"title": rich(frontmatter["title"])},
        "録音日時": {"date": {"start": recording.recorded_at.date().isoformat()}},
        "カテゴリ": {"multi_select": [{"name": category}]},
        "参加者": {"multi_select": [{"name": name} for name in names]},
        "ToDo有無": {"checkbox": has_todos},
        "処理ID": {"rich_text": rich(recording.job_id)},
    }
    payload = {
        "parent": {"type": "data_source_id", "data_source_id": data_source_id},
        "properties": properties,
        "children": [block("paragraph", "記録を整理中")],
    }
    return payload, roots
