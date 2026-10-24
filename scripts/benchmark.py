#!/usr/bin/env python3
"""Local speed/CER comparison; writes no transcript or audio into the repo."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from voice_minutes.cli import DEFAULT_CONFIG
from voice_minutes.integrations import minutes_env, run_private
from voice_minutes.pipeline import Config


def cer(reference, hypothesis):
    ref = re.sub(r"[\s、。！？,.!?]", "", reference)
    hyp = re.sub(r"[\s、。！？,.!?]", "", hypothesis)
    if not ref:
        return None
    row = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        new = [i]
        for j, b in enumerate(hyp, 1):
            new.append(min(new[-1] + 1, row[j] + 1, row[j - 1] + (a != b)))
        row = new
    return row[-1] / len(ref)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("audio", type=Path)
    p.add_argument("--reference", type=Path)
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--download-models", action="store_true")
    args = p.parse_args()
    cfg = Config.load(args.config)
    source = args.audio.resolve(strict=True)
    reference = args.reference.read_text() if args.reference else None
    if reference and len(reference) > 20000:
        raise SystemExit("Use a short evaluation clip/reference (<20k characters).")
    results = []
    for model in ["small", "medium", "large-v3"]:
        with tempfile.TemporaryDirectory(dir=cfg.data, prefix=".benchmark-") as temp:
            config = Path(temp) / "config.toml"
            original = (cfg.data / "minutes-config.toml").read_text()
            text = re.sub(r"(?m)^model\s*=.*$", f'model = "{model}"', original, count=1)
            config.write_text(text)
            env = minutes_env(cfg)
            env["MINUTES_CONFIG_PATH"] = str(config)
            if args.download_models:
                subprocess.run(
                    [cfg.minutes_bin, "setup", "--model", model, "--download-only"],
                    env=env,
                    check=True,
                )
            if not (cfg.data / "minutes/models" / f"ggml-{model}.bin").is_file():
                results.append({"model": model, "status": "model_missing"})
                continue
            start = time.monotonic()
            data = json.loads(
                run_private(
                    [
                        cfg.minutes_bin,
                        "transcribe",
                        str(source),
                        "--language",
                        "ja",
                        "--json",
                    ],
                    timeout=7200,
                    env=env,
                )
            )["data"]
            seconds = time.monotonic() - start
            results.append(
                {
                    "model": model,
                    "wall_seconds": round(seconds, 2),
                    "CER": cer(reference, data["text"]) if reference else None,
                }
            )
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
