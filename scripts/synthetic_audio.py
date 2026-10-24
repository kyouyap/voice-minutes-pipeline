#!/usr/bin/env python3
"""Generate known, non-personal Japanese test audio using macOS local TTS."""

import argparse
from pathlib import Path
import subprocess
import tempfile
import json

parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
args = parser.parse_args()
args.output.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as temp:
    aiff = Path(temp) / "sample.aiff"
    subprocess.run(
        [
            "/usr/bin/say",
            "-v",
            "Kyoko",
            "-o",
            str(aiff),
            "これは自動議事録の動作テストです。来週の家族旅行について相談しました。行き先は京都に決めました。ホテルはまだ決まっていません。太郎が金曜日までに候補を三つ調べます。費用の上限は次の相談で決めます。",
        ],
        check=True,
    )
    wav = Path(temp) / "sample.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(aiff),
            "-ar",
            "16000",
            "-ac",
            "1",
            str(wav),
        ],
        check=True,
    )
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(wav),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    duration = float(json.loads(result.stdout).get("format", {}).get("duration", 0))
    if duration < 1:
        raise SystemExit(
            "macOS TTS produced empty audio; check voice installation/permissions. No speech test fixture generated."
        )
    import shutil

    if args.output.exists():
        raise SystemExit("Output already exists; choose a new filename.")
    shutil.copyfile(wav, args.output)
print(args.output)
