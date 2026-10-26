#!/usr/bin/env python3
"""Evaluate real Codex output with synthetic conversations; never publish it."""

import argparse
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voice_minutes.cli import DEFAULT_CONFIG
from voice_minutes.integrations import CodexSummarizer
from voice_minutes.pipeline import Config
from voice_minutes.records import RecordBuilder
from voice_minutes.rendering import record_blocks


CASES = {
    "meeting": {
        "text": "佐藤: 公開日は10日でどうでしょう。\n田中: 負荷試験が間に合いません。17日を提案します。\n佐藤: では17日に決定します。\n田中: 私が12日までに負荷試験を完了します。\n佐藤: キャッシュを使う案もあります。\n田中: 古い結果が残る懸念があります。\n佐藤: その案はまだ採用せず、次回相談しましょう。",
        "category": "打ち合わせ",
        "terms": [["10日"], ["17日"], ["12日"], ["キャッシュ"], ["古い結果"]],
        "todo": True,
        "decision": True,
    },
    "family": {
        "text": "週末は家族でどこかに出かけたい。最近ずっと家にいたから。\n今週は疲れているので遠出は避けたい。遠出すると翌日もしんどい。近所くらいがいい。\nそれなら近所の公園はどうかな。雨なら家で過ごす形で。\nそれでいい。土曜の午前に行こう。\nお昼はまだ決めずにおこう。\n店に寄るのもいいけど、今ここでは決めないでおこう。",
        "category": "家族",
        "terms": [
            ["家族"],
            ["遠出", "遠く"],
            ["翌日"],
            ["公園"],
            ["雨"],
            ["土曜"],
            ["お昼", "昼食"],
        ],
        "todo": False,
        "decision": True,
    },
    "ideas": {
        "text": "月末にレシートをまとめて整理するのが毎回面倒なんだよね。\n撮っておいたら自動で分類してくれるアプリがあるとよさそう。\nただ、分類を間違えたらその修正が大変そう。\nまず一覧にするだけにして、分類は後にする案もありそう。\n一覧だけでも同じレシートを何度も撮ったら重複しそうだけど、その扱いはどうするんだろう。\nその点はまだ分からない。今回は案を出すところまでにして、作るかどうかもまだ決めない。",
        "category": "アイデア",
        "terms": [["月末"], ["分類"], ["修正"], ["一覧"], ["重複"]],
        "todo": False,
        "decision": False,
    },
    "chat": {
        "text": "先週読んだ『［聞き取り不明］』という山歩きの本が面白かった。\n山歩きの話って景色の話が中心なのかな。\n景色もあるけど判断が難しいという話が印象に残った。\n道そのものより天気の判断が難しいらしい。事前に天気を見ても現地で引き返す判断が必要なことがあるって。\n普段の散歩も出る前に天気を確認した方がいいことはあるね。\n私は天気とは関係なく歩いていると時間を忘れることがある。前に少しだけのつもりで出て1時間歩いていた。",
        "category": "雑談",
        "terms": [["聞き取り不明"], ["景色"], ["引き返す"], ["1時間", "一時間"]],
        "todo": False,
        "decision": False,
    },
    "mixed": {
        "text": "週末は近所の公園へ行きたい。遠出は疲れるので避けたい。\nそういえばレシートの整理が毎月面倒なんだよね。写真で一覧にするだけのアプリもありそう。\n同じ写真を何度も撮ると重複するから、その点はまだ考えがまとまっていない。\n週末の話に戻るけど、公園へ行くかどうかはまだ決めずにおこう。雨の予報も確認できていないから。",
        "category": None,
        "terms": [["公園"], ["遠出"], ["レシート"], ["重複"], ["雨"]],
        "todo": False,
        "decision": False,
    },
}


def markdown(blocks, depth=0):
    lines = []
    for node in blocks:
        kind = node["type"]
        body = node[kind]
        text = "".join(
            (
                "**"
                + t["text"]["content"].rstrip()
                + "**"
                + t["text"]["content"][len(t["text"]["content"].rstrip()) :]
            )
            if t.get("annotations", {}).get("bold")
            else t["text"]["content"]
            for t in body["rich_text"]
        )
        if kind.startswith("heading_"):
            if lines and lines[-1] != "":
                lines.append("")
            lines.extend(["#" * int(kind[-1]) + " " + text, ""])
        elif kind in {"bulleted_list_item", "to_do"}:
            lines.append("  " * depth + ("- [ ] " if kind == "to_do" else "- ") + text)
        else:
            lines.extend([text, ""])
        if body.get("children"):
            lines.extend(markdown(body["children"], depth + 1))
    return lines


def evaluate_state_changes(builder, output):
    """Exercise reconciliation with stale extracted items and real Codex."""
    cases = [
        ("cancelled", "旅行は中止です。先ほどのホテルの予約は不要です。", None),
        ("completed", "先ほど引き受けたホテルの予約は完了しました。", None),
        ("deadline", "ホテル予約の期限は十四日に変更します。", "十四日"),
    ]
    report = []
    for name, ending, expected_due in cases:
        print(json.dumps({"case": "state_" + name, "status": "generating"}), flush=True)
        entries = [
            {
                "id": "E000001",
                "text": "ホテルの予約は十二日までに引き受けます。",
                "speaker": None,
            },
            {"id": "E000002", "text": "移動手段は未決です。", "speaker": None},
            {"id": "E000003", "text": ending, "speaker": None},
        ]
        summary = {
            "decisions": [],
            "todos": [
                {
                    "task": "ホテルを予約する",
                    "assignee": None,
                    "due": "十二日",
                    "entry_ids": ["E000001"],
                }
            ],
            "open_questions": [{"text": "移動手段は未決", "entry_ids": ["E000002"]}],
        }
        try:
            builder._reconcile(
                output / "cache" / builder.version / ("state_" + name), summary, entries
            )
            todos = summary["todos"]
            correct = (
                (len(todos) == 1 and todos[0]["due"] == expected_due)
                if expected_due
                else not todos
            )
            correct = correct and len(summary["open_questions"]) == 1
            result = {
                "case": "state_" + name,
                "status": "passed" if correct else "failed",
            }
            (output / ("state_" + name + ".json")).write_text(
                json.dumps(
                    {"entries": entries, "result": summary},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        except Exception as error:
            result = {
                "case": "state_" + name,
                "status": "failed",
                "error": getattr(error, "code", type(error).__name__),
            }
        report.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".runtime/evaluations") / datetime.now().strftime("%Y%m%d-%H%M%S"),
    )
    parser.add_argument(
        "--case", choices=["all", "state_changes", *CASES], default="all"
    )
    args = parser.parse_args()
    auth_cfg = Config.load(args.config)
    args.output.mkdir(parents=True, exist_ok=True)
    cfg = replace(auth_cfg, data=args.output / "cache")
    builder = RecordBuilder(cfg, CodexSummarizer(auth_cfg).generate)
    report = []
    for name, case in CASES.items():
        if args.case not in {"all", name}:
            continue
        print(json.dumps({"case": name, "status": "generating"}), flush=True)
        try:
            record = builder({"text": case["text"], "segments": []})
            rendered = "\n".join(markdown(record_blocks(record)))
            detail = "\n".join(
                e["text"] for s in record["sections"] for e in s["entries"]
            )
            summary = record["summary"]
            errors = []
            if case["category"] and summary["category"] != case["category"]:
                errors.append("category")
            for choices in case["terms"]:
                if not any(term in detail for term in choices):
                    errors.append("missing:" + "/".join(choices))
            if bool(summary["todos"]) != case["todo"]:
                errors.append("task attribution")
            if bool(summary["decisions"]) != case["decision"]:
                errors.append("decision attribution")
            if name != "meeting" and any(
                e["speaker"] is not None
                for s in record["sections"]
                for e in s["entries"]
            ):
                errors.append("invented speaker")
            if any(
                marker in rendered for marker in ("S0000", "E0000", "原文ID", "根拠:")
            ):
                errors.append("machine metadata in reading copy")
            (args.output / f"{name}.record.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2)
            )
            (args.output / f"{name}.md").write_text(
                "# " + summary["title"] + "\n\n" + rendered + "\n"
            )
            result = {
                "case": name,
                "status": "passed" if not errors else "failed",
                "errors": errors,
                "entries": sum(len(s["entries"]) for s in record["sections"]),
            }
        except Exception as error:
            result = {
                "case": name,
                "status": "failed",
                "error": getattr(error, "code", type(error).__name__),
            }
        report.append(result)
        (args.output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2)
        )
        print(json.dumps(result, ensure_ascii=False), flush=True)
    if args.case in {"all", "state_changes"}:
        report.extend(evaluate_state_changes(builder, args.output))
        (args.output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2)
        )
    return 0 if report and all(r["status"] == "passed" for r in report) else 1


if __name__ == "__main__":
    raise SystemExit(main())
