"""Small conservative pre-publication check for project-controlled material."""

import re
import subprocess
import sys
from pathlib import PurePosixPath

DENY = re.compile(
    r"(?:^|/)(?:\.env[^/]*|state|\.local|\.venv|node_modules|credentials|target|binaries)(?:/|$)"
    r"|\.(?:pem|pfx|crt|key|secret|p12|log|sqlite\d*|db|jsonl|csv|docx|pdf|joblib|pkl|parquet|zip|dmg|exe)($|-)",
    re.I,
)
PRIVATE = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{32,}"
    rb"|github_pat_[A-Za-z0-9_]{35,}|(?:AKIA|ASIA)[A-Z0-9]{16}"
    rb"|(?:/Users/"
    rb"|/home/|[A-Za-z]:\\Users\\)[a-z0-9._-]+[/\\]"
    rb"|[\w.+-]+@(?:gmail|mail|yandex|outlook)\.[a-z]{2,}",
    re.I,
)


def invalid(path, data):
    if DENY.search(path) or len(data) > 2_000_000:
        return True
    if b"\0" in data:
        return PurePosixPath(path).suffix not in {".ico", ".icns", ".png"}
    return bool(PRIVATE.search(data))


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    if "--self-test" in sys.argv:
        assert invalid("state/db", b"")
        assert invalid("a/.env.local", b"")
        assert invalid("archive/shop_key.secret", b"demo")
        assert invalid("office_secret.SECRET", b"demo")
        assert invalid("source.py", b"gh" + b"p_" + b"A" * 36)
        assert not invalid("src/demo.py", b"demo")
        print("Publication controls OK")
        return
    paths = git("ls-files", "-z").decode().split("\0")
    bad = [p for p in paths if p and invalid(p, git("show", ":" + p))]
    if bad:
        raise SystemExit("Review these files before publishing: " + ", ".join(bad))
    print("Index checked:", len(paths) - 1)


if __name__ == "__main__":
    main()
