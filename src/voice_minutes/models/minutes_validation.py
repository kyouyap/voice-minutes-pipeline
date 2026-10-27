"""保存済みMinutes値の純粋な完成条件。"""

import re
import unicodedata

from markdown_it import MarkdownIt
from markdown_it.token import Token

from .job import GenerationPending, Permanent

MEETING_LIMIT_REASONS = {
    "meeting_input_limit_exceeded",
    "meeting_notes_limit_exceeded",
    "meeting_response_limit_exceeded",
}

SPEAKER_WARNINGS = {
    ("diarize", "engine_unresolved"),
    ("diarize", "engine_failed"),
    ("diarize", "system_stem_only_failed"),
    ("diarize", "worker_busy"),
    ("diarize", "worker_timed_out"),
    ("diarize", "worker_panicked"),
    ("diarize", "capability_rejected"),
    ("attribution", "diarization_collapsed"),
}


def validate_minutes(value: dict[str, object]) -> None:
    """native状態・必要節・元ラベルの整合を確認し、未完成なら保留する。"""
    frontmatter = value.get("frontmatter")
    body = value.get("body")
    if not isinstance(frontmatter, dict) or not isinstance(body, str):
        raise GenerationPending("minutes_invalid_artifact", delay=300)
    if (
        any(
            not isinstance(frontmatter.get(key), str) or not frontmatter[key].strip()
            for key in ("title", "type", "date", "duration")
        )
        or frontmatter["type"] != "meeting"
    ):
        raise GenerationPending("minutes_incomplete_metadata", delay=300)
    status = frontmatter.get("status")
    warnings = frontmatter.get("processing_warnings", [])
    source = frontmatter.get("source")
    if isinstance(warnings, list):
        for warning in warnings:
            if (
                isinstance(warning, dict)
                and warning.get("step") == "summarize"
                and isinstance(warning.get("reason"), str)
                and warning["reason"] in MEETING_LIMIT_REASONS
            ):
                raise Permanent(warning["reason"])
    if (
        not isinstance(status, str)
        or status not in {"complete", "degraded"}
        or (source is not None and not isinstance(source, str))
        or not isinstance(warnings, list)
    ):
        raise GenerationPending("minutes_incomplete", delay=300)
    if status == "degraded" and not warnings:
        raise GenerationPending("minutes_incomplete", delay=300)
    for warning in warnings:
        if (
            not isinstance(warning, dict)
            or not isinstance(warning.get("step"), str)
            or not isinstance(warning.get("reason"), str)
            or (warning["step"], warning["reason"]) not in SPEAKER_WARNINGS
        ):
            raise GenerationPending("minutes_processing_warning", delay=300)
    sections = minutes_sections(body)
    if any(
        not sections.get(name)
        for name in ("Summary", "Edited Transcript", "Transcript")
    ):
        raise GenerationPending("minutes_missing_section", delay=300)
    if "meeting_record" in frontmatter:
        metadata = frontmatter["meeting_record"]
        if not isinstance(metadata, dict) or set(metadata) != {"format", "speakers"}:
            raise GenerationPending("minutes_invalid_meeting_record", delay=300)
        names = metadata.get("speakers")
        if (
            metadata.get("format") != "whole-named-v1"
            or not isinstance(names, list)
            or not names
            or any(
                not isinstance(name, str)
                or not name
                or name != name.strip()
                or any(
                    unicodedata.category(char) == "Cc" or char in "*`[]<>:#"
                    for char in name
                )
                for name in names
            )
            or len(set(names)) != len(names)
        ):
            raise GenerationPending("minutes_invalid_meeting_record", delay=300)
        _validate_named_items(sections["Edited Transcript"], names, edited=True)
        if sections.get("Action Items"):
            _validate_named_items(sections["Action Items"], names, edited=False)
        return
    original_labels = set(
        re.findall(r"(?m)^\[([^\s\]]+)\s+[^\]]+\]", sections["Transcript"])
    )
    speaker_map = frontmatter.get("speaker_map", [])
    if not isinstance(speaker_map, list):
        raise GenerationPending("minutes_invalid_speaker_map", delay=300)
    mapped_labels: set[str] = set()
    for attribution in speaker_map:
        if not isinstance(attribution, dict) or not isinstance(
            attribution.get("speaker_label"), str
        ):
            raise GenerationPending("minutes_invalid_speaker_map", delay=300)
        label = attribution["speaker_label"]
        if not label or label in mapped_labels:
            raise GenerationPending("minutes_invalid_speaker_map", delay=300)
        mapped_labels.add(label)
        original_labels.add(label)
    edited_labels = re.findall(r"(?m)^\s*- ([^:\n]+):", sections["Edited Transcript"])
    if not edited_labels or any(
        label not in original_labels and label != "話者不明" for label in edited_labels
    ):
        raise GenerationPending("minutes_speaker_label_mismatch", delay=300)


def minutes_sections(body: str) -> dict[str, str]:
    """Markdownの正式なH2節を、元本文と順序を変えずに抽出する。"""
    sections: dict[str, str] = {}
    tokens = MarkdownIt().parse(body)
    headings = [
        (token, tokens[index + 1])
        for index, token in enumerate(tokens[:-1])
        if token.type == "heading_open" and token.tag == "h2"
    ]
    lines = body.splitlines(keepends=True)
    for index, (heading, inline) in enumerate(headings):
        name = inline.content
        if name in sections:
            raise GenerationPending("minutes_duplicate_section", delay=300)
        start = heading.map[1] if heading.map else 0
        next_heading = headings[index + 1][0] if index + 1 < len(headings) else None
        end = (
            next_heading.map[0]
            if next_heading is not None and next_heading.map
            else len(lines)
        )
        if next_heading is not None:
            footer_index = tokens.index(next_heading) - 5
            if footer_index >= 0 and is_coverage_footer(tokens, footer_index):
                footer_map = tokens[footer_index].map
                if footer_map:
                    end = footer_map[0]
        sections[name] = "".join(lines[start:end]).strip()
    return sections


def named_item(token: Token) -> tuple[str, str]:
    """太字の同値表記をMarkdownとして読み、呼び名と残りの本文を返す。"""
    if any(
        child.type
        not in {
            "text",
            "strong_open",
            "strong_close",
            "em_open",
            "em_close",
            "code_inline",
        }
        for child in token.children or []
    ):
        raise GenerationPending("minutes_invalid_named_item", delay=300)
    text = "".join(
        child.content
        for child in token.children or []
        if child.type in {"text", "code_inline"}
    )
    text = re.sub(r"^\[[ xX]\] ", "", text)
    name, separator, content = text.partition(":")
    if not separator or not content.strip():
        raise GenerationPending("minutes_invalid_named_item", delay=300)
    return name.rstrip(), ":" + content


def _validate_named_items(body: str, names: list[str], *, edited: bool) -> None:
    """各発言・担当項目が宣言名と最大3段の一覧構造を満たすか検査する。"""
    tokens = MarkdownIt().parse(body)
    depth = 0
    paragraphs: list[int] = []
    count = 0
    index = 0
    while index < len(tokens):
        token = tokens[index]
        kind = token.type
        if kind == "heading_open" and edited and token.tag == "h3" and depth == 0:
            index += 3
            continue
        if kind == "bullet_list_open":
            depth += 1
            if depth > (3 if edited else 1):
                raise GenerationPending("minutes_markdown_too_deep", delay=300)
        elif kind == "bullet_list_close":
            depth -= 1
        elif kind == "list_item_open":
            paragraphs.append(0)
        elif kind == "list_item_close":
            if paragraphs.pop() != 1:
                raise GenerationPending("minutes_invalid_named_item", delay=300)
        elif kind == "paragraph_open" and paragraphs:
            paragraphs[-1] += 1
            name, _ = named_item(tokens[index + 1])
            if name not in names and (edited or name != "未定"):
                raise GenerationPending("minutes_speaker_label_mismatch", delay=300)
            count += 1
            index += 3
            continue
        else:
            raise GenerationPending("minutes_invalid_named_item", delay=300)
        index += 1
    if not count:
        raise GenerationPending("minutes_invalid_named_item", delay=300)


def is_coverage_footer(tokens: list[Token], index: int) -> bool:
    """raw Transcript直前の標準coverage注記だけを表示対象から識別する。"""
    candidate = tokens[index : index + 8]
    if len(candidate) != 8 or [token.type for token in candidate] != [
        "blockquote_open",
        "paragraph_open",
        "inline",
        "paragraph_close",
        "blockquote_close",
        "heading_open",
        "inline",
        "heading_close",
    ]:
        return False
    if (
        candidate[0].level != 0
        or candidate[5].level != 0
        or candidate[5].tag != "h2"
        or candidate[6].content != "Transcript"
    ):
        return False
    message = " ".join(candidate[2].content.split())
    match = re.fullmatch(
        r"Agent input coverage: complete\. ([0-9]+)/([0-9]+) source chunks; "
        r"[0-9]+ transcript bytes and [0-9]+ user-note bytes\. "
        r"All source chunks were processed in [0-9]+ model calls\. "
        r"Delivery coverage does not guarantee factual completeness; "
        r"verify important claims against the transcript\.",
        message,
    )
    return (match is not None and match[1] == match[2]) or re.fullmatch(
        r"Agent input coverage: complete\. 1/1 source chunks; "
        r"[0-9]+ transcript bytes and [0-9]+ user-note bytes\. "
        r"Whole input delivered in one model call; factual completeness is not guaranteed\.",
        message,
    ) is not None
