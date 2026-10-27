#!/usr/bin/env python3
"""Generate editable legacy workflow templates; signing/import require macOS/iPhone validation."""

import argparse
from pathlib import Path
import plistlib
import subprocess
import uuid


def output_ref(uid, name):
    return {
        "Value": {"OutputUUID": uid, "Type": "ActionOutput", "OutputName": name},
        "WFSerializationType": "WFTextTokenAttachment",
    }


def token_text(*parts):
    text = ""
    attachments = {}
    for part in parts:
        if isinstance(part, tuple):
            offset = len(text.encode("utf-16-le")) // 2
            attachments[f"{{{offset}, 1}}"] = {
                "OutputUUID": part[0],
                "Type": "ActionOutput",
                "OutputName": part[1],
            }
            text += "\ufffc"
        else:
            text += part
    return {
        "Value": {"string": text, "attachmentsByRange": attachments},
        "WFSerializationType": "WFTextTokenString",
    }


def build(private=False):
    actions = []

    def add(name, **params):
        uid = str(uuid.uuid4()).upper()
        actions.append(
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions." + name,
                "WFWorkflowActionParameters": {**params, "UUID": uid},
            }
        )
        return uid

    add(
        "comment",
        WFCommentActionText="初回設定：2つの『ファイルを保存』の保存先を同じiCloud Drive/minutes-inboxに変更。local-only版は同フォルダ内local-only。実機の長時間・ロック録音は検証が必要。",
    )
    date = add("date", WFDateActionMode="Current Date")
    iso = add(
        "format.date",
        WFInput=output_ref(date, "Date"),
        WFDateFormatStyle="ISO 8601",
        WFISO8601IncludeTime=True,
    )
    filename = add(
        "format.date",
        WFInput=output_ref(date, "Date"),
        WFDateFormatStyle="Custom",
        WFDateFormat="yyyyMMdd-HHmmss-SSS",
    )
    audio = add(
        "recordaudio",
        WFRecordingCompression="Normal",
        WFRecordingStart="Immediately",
        WFRecordingEnd="On Tap",
    )
    named = add(
        "setitemname",
        WFInput=output_ref(audio, "Recorded Audio"),
        WFName=token_text("VMP-", (filename, "Formatted Date"), ".m4a"),
    )
    # No machine-specific folder bookmarks are fabricated. The initial iCloud
    # picker must be bound by the user. Without it, the template may use Shortcuts/.
    save_index = len(actions)
    saved = add(
        "documentpicker.save",
        WFInput=output_ref(named, "Renamed Item"),
        WFAskWhereToSave=False,
        WFSaveFileOverwrite=False,
    )
    hashed = add("hash", WFInput=output_ref(saved, "Saved File"), WFHashType="SHA256")
    manifest = add(
        "gettext",
        WFTextActionText=token_text(
            '{"sha256":"',
            (hashed, "Hash"),
            '","recorded_at":"',
            (iso, "Formatted Date"),
            '"}',
        ),
    )
    ready = add(
        "setitemname",
        WFInput=output_ref(manifest, "Text"),
        WFName=token_text("VMP-", (filename, "Formatted Date"), ".m4a.ready.json"),
    )
    ready_index = len(actions)
    add(
        "documentpicker.save",
        WFInput=output_ref(ready, "Renamed Item"),
        WFAskWhereToSave=False,
        WFSaveFileOverwrite=False,
    )
    folder = "iCloud Drive/minutes-inbox" + ("/local-only" if private else "")
    return {
        "WFWorkflowClientVersion": "4040.0",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {
            "WFWorkflowIconStartColor": 4282601983,
            "WFWorkflowIconGlyphNumber": 61440,
        },
        "WFWorkflowTypes": ["NCWidget"],
        "WFWorkflowInputContentItemClasses": [],
        "WFWorkflowActions": actions,
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowHasOutputFallback": False,
        "WFQuickActionSurfaces": [],
        "WFWorkflowHasShortcutInputVariables": False,
        "WFWorkflowImportQuestions": [
            {
                "Category": "Parameter",
                "ParameterKey": "WFFolder",
                "ActionIndex": i,
                "Text": f"保存先として{folder}を選んでください。2箇所を同じフォルダにします。",
            }
            for i in [save_index, ready_index]
        ],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, default=Path("shortcuts"))
    p.add_argument("--sign", action="store_true")
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for name, private in [("Record-to-Notion", False), ("Record-local-only", True)]:
        source = args.output / (name + ".wflow")
        source.write_bytes(plistlib.dumps(build(private), fmt=plistlib.FMT_BINARY))
        print("Editable template:", source)
        if args.sign:
            target = args.output / (name + ".shortcut")
            r = subprocess.run(
                [
                    "/usr/bin/shortcuts",
                    "sign",
                    "--mode",
                    "anyone",
                    "--input",
                    str(source),
                    "--output",
                    str(target),
                ],
                capture_output=True,
                text=True,
            )
            if r.returncode:
                print(
                    "署名できませんでした。旧方式の設定記録は docs/work/archives/2026-10-24-iphone-shortcuts.md を確認してください。"
                )
            else:
                print("Signed, but device execution remains unverified:", target)


if __name__ == "__main__":
    main()
