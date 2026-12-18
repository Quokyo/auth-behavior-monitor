"""Freeze the three-service local engine for the current host's Tauri bundle."""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src-tauri" / "binaries"
BUILD = ROOT / "build" / "desktop"
ALLOWED = {"aarch64-apple-darwin", "x86_64-pc-windows-msvc"}
REFERENCE = "sentinel/lab/v2/reference.json"
ASSETS = {".html", ".css", ".js", ".ico", ".png", ".woff", ".woff2", ".svg"}


def target():
    report = subprocess.check_output(["rustc", "-vV"], text=True)
    name = next(line.split(": ", 1)[1] for line in report.splitlines() if line.startswith("host: "))
    if name not in ALLOWED:
        raise SystemExit(f"Unsupported desktop target: {name}")
    return name


def binary():
    return OUT / ("abm-engine-" + target() + (".exe" if os.name == "nt" else ""))


def dist_files():
    directory = ROOT / "dist"
    if not (directory / "index.html").is_file() or directory.is_symlink():
        raise SystemExit("Build the UI with npm run build first")
    files = sorted(directory.iterdir())
    for item in files:
        if item.is_symlink() or not item.is_file() or item.suffix not in ASSETS:
            raise SystemExit(f"Unexpected web build output: {item.name}")
    return files


def revision():
    value = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "--verify", "HEAD"], text=True
    ).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", value):
        raise SystemExit("Expected a complete Git commit ID")
    return value


def audit(engine, commit=None):
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(engine))
    names = {name.replace("\\", "/"): name for name in archive.toc}
    items = set(names)
    stamp = names.get("sentinel/commit.txt")
    if not stamp or archive.extract(stamp).decode("ascii").strip() != (commit or revision()):
        raise SystemExit("Missing or stale Git commit ID in package")
    if (
        REFERENCE not in names
        or archive.extract(names[REFERENCE]) != (ROOT / REFERENCE).read_bytes()
    ):
        raise SystemExit("Missing or stale synthetic reference model")
    forbidden = re.compile(
        r"(^|/)(\.env([^/]+)?|[^/]*\.(db|sqlite3?|secret|log|key|pem|dump|joblib|pkl))$", re.I
    )
    for path in items:
        if forbidden.search(path) or ".." in PurePosixPath(path).parts:
            raise SystemExit(f"Private or unexpected file in bundle: {path}")
    expected = {"dist/" + item.name for item in dist_files()}
    if expected != {x for x in items if x.startswith("dist/")}:
        raise SystemExit("The embedded web bundle does not match dist")
    for path in expected:
        if (ROOT / path).read_bytes() != archive.extract(names[path]):
            raise SystemExit(f"Outdated web asset: {path}")
    pyz = archive.open_embedded_archive("PYZ.pyz")
    required = {
        "sentinel.settings",
        "sentinel.urls",
        "sentinel.models",
        "sentinel.migrations.0001_initial",
        "sklearn.ensemble",
        "sklearn.model_selection",
        "sklearn.cluster",
        "waitress.server",
        "pyotp",
    }
    required.update(
        ".".join(path.relative_to(ROOT).with_suffix("").parts)
        for path in (ROOT / "sentinel").rglob("*.py")
        if path.name != "__init__.py"
    )
    if required.difference(pyz.toc):
        raise SystemExit(f"Missing modules: {required.difference(pyz.toc)}")
    print(f"Engine audit passed: {len(items)} entries and {len(pyz.toc)} Python modules")


def build():
    engine = binary()
    OUT.mkdir(exist_ok=True, parents=True)
    BUILD.mkdir(exist_ok=True, parents=True)
    name = engine.stem if os.name == "nt" else engine.name
    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--console",
        "--noupx",
        "--noconfirm",
        "--name",
        name,
        "--workpath",
        str(BUILD / "objects"),
        "--specpath",
        str(BUILD),
        "--distpath",
        str(OUT),
        "--additional-hooks-dir",
        str(ROOT / "desktop/hooks"),
        "--paths",
        str(ROOT),
        "--collect-submodules",
        "sentinel",
        "--hidden-import",
        "sklearn.cluster",
        "--hidden-import",
        "sklearn.ensemble",
        "--hidden-import",
        "sklearn.model_selection",
        "--hidden-import",
        "qrcode.image.svg",
        "--hidden-import",
        "django.core.wsgi",
        "--hidden-import",
        "django.contrib.auth.hashers",
        "--hidden-import",
        "django.contrib.auth.password_validation",
    ]
    for package in (
        "django",
        "numpy",
        "scipy",
        "scikit-learn",
        "joblib",
        "threadpoolctl",
        "pyotp",
        "cryptography",
        "waitress",
    ):
        args.extend(["--copy-metadata", package])
    for name in (
        "psycopg",
        "psycopg2",
        "playwright",
        "_pytest",
        "pytest",
        "setuptools._vendor.test",
        "tkinter",
        "django.contrib.gis",
        "django.contrib.postgres",
    ):
        args.extend(["--exclude-module", name])
    args.extend(["--add-data", str(ROOT / REFERENCE) + ":sentinel/lab/v2"])
    for item in dist_files():
        args.extend(["--add-data", str(item) + ":dist"])
    if os.name == "nt":
        args.extend(["--icon", str(ROOT / "src-tauri/icons/icon.ico")])
    with tempfile.TemporaryDirectory(dir=BUILD) as scratch:
        commit = revision()
        stamp = Path(scratch) / "commit.txt"
        stamp.write_text(commit + "\n", encoding="ascii")
        args.extend(["--add-data", str(stamp) + ":sentinel", str(ROOT / "run.py")])
        env = {k: v for k, v in os.environ.items() if not k.startswith("ABM_")}
        env.update(
            ABM_HOME=scratch,
            ABM_PUBLIC="0",
            ABM_ROLE="console",
            DJANGO_SETTINGS_MODULE="sentinel.settings",
            PYINSTALLER_CONFIG_DIR=str(BUILD / "cache"),
            PYTHONNOUSERSITE="1",
        )
        subprocess.run(args, cwd=ROOT, env=env, check=True)
    audit(engine, commit)
    return engine


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--path", action="store_true", help="Print expected engine path")
    cli.add_argument("--audit", action="store_true", help="Check the packaged engine against dist")
    options = cli.parse_args()
    if options.path:
        print(binary())
    elif options.audit:
        audit(binary())
    else:
        print(build())
