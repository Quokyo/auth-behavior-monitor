"""Tie an experiment to the engine build, not to an arbitrary directory on PATH."""

import os
import re
import subprocess
import sys
from pathlib import Path


def archive_revision() -> str:
    """Return git archive's source label. It cannot certify the extracted files."""
    root = Path(__file__).resolve().parents[1]
    stamp = root / "ARCHIVE_REVISION"
    try:
        if (root / ".git").exists() or not stamp.is_file(follow_symlinks=False):
            return "unknown"
        with stamp.open("rb") as stream:
            # Forty hex digits and an optional line ending. Reject even one extra byte.
            value = stream.read(43)
    except OSError:
        return "unknown"
    if re.fullmatch(rb"[a-f0-9]{40}(?:\r?\n)?", value):
        return value[:40].decode("ascii")
    return "unknown"


def revision():
    root = Path(__file__).resolve().parents[1]
    try:
        if getattr(sys, "frozen", False):
            value = (root / "sentinel" / "commit.txt").read_text("ascii").strip()
        elif os.environ.get("ABM_REVISION"):
            value = os.environ["ABM_REVISION"]
        elif (root / ".git").exists():
            # An incomplete .git directory must not cause discovery of a parent repository.
            args = ["git", "-C", str(root), "--git-dir=.git", "--work-tree=."]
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
            return archive_revision()
    except OSError, UnicodeError, subprocess.SubprocessError:
        return "unknown"
    return value if re.fullmatch(r"[a-f0-9]{40}(?:\+local)?", value) else "unknown"
