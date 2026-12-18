"""Tie an experiment to the engine build, not to an arbitrary directory on PATH."""

import os
import re
import subprocess
import sys
from pathlib import Path


def revision():
    root = Path(__file__).resolve().parents[1]
    try:
        if getattr(sys, "frozen", False):
            value = (root / "sentinel" / "commit.txt").read_text("ascii").strip()
        elif os.environ.get("ABM_REVISION"):
            value = os.environ["ABM_REVISION"]
        elif (root / ".git").exists():
            args = ["git", "-C", str(root)]
            value = subprocess.check_output(
                [*args, "rev-parse", "HEAD"],
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            ).strip()
            diff = subprocess.check_output(
                [*args, "status", "--porcelain", "--", "sentinel/lab"],
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
            if diff:
                value += "+local"
        else:
            return "unknown"
    except OSError, UnicodeError, subprocess.SubprocessError:
        return "unknown"
    return value if re.fullmatch(r"[a-f0-9]{40}(?:\+local)?", value) else "unknown"
