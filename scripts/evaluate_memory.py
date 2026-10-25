#!/usr/bin/env python3
"""Equivalent to python -m voice_minutes memory evaluate PRIVATE_LABELS.json."""

from voice_minutes.cli import main
import sys

if __name__ == "__main__":
    raise SystemExit(main(["memory", "evaluate", *sys.argv[1:]]))
