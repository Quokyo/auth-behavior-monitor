"""Build a test installer. No GitHub releases, signing credentials or publishing."""

import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from contextlib import contextmanager
from pathlib import Path

from desktop_engine import BUILD, ROOT, audit, binary, revision, target

TAURI = ROOT / "src-tauri"
RELEASE = TAURI / "target/release"
BUNDLE = RELEASE / "bundle"
CONFIG = json.loads((TAURI / "tauri.conf.json").read_text("utf-8"))
PRODUCT = CONFIG["productName"]
VERSION = CONFIG["version"]


def run(*args, **kwargs):
    subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def verify_version():
    manifest = tomllib.loads((TAURI / "Cargo.toml").read_text("utf-8"))
    web = json.loads((ROOT / "package.json").read_text("utf-8"))
    if VERSION != manifest["package"]["version"] or web["version"] != VERSION:
        raise SystemExit("Align versions in package.json, Cargo.toml and tauri.conf.json")


@contextmanager
def stage(name, *, diagnostics=False):
    """Only fixed stage names and numeric results belong in Actions annotations."""
    if os.getenv("GITHUB_ACTIONS") != "true":
        yield {}
        return
    print(f"::group::{name}", flush=True)
    try:
        if diagnostics:
            with installed_output() as output:
                yield output
        else:
            yield {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    except (Exception, SystemExit) as exc:
        # str(exc) and the default traceback may include the command line and local paths.
        if isinstance(exc, subprocess.TimeoutExpired):
            detail = f"timeout after {exc.timeout:g} s"
        elif isinstance(exc, subprocess.CalledProcessError):
            detail = f"exit code {exc.returncode}"
        else:
            detail = "exit code 1"
        print(f"::error title={name}::{name} — {detail}", flush=True)
        raise SystemExit(1) from None
    else:
        print(f"{name} passed", flush=True)
    finally:
        print("::endgroup::", flush=True)


WARNING = "::warning title=Experiment in progress::"
RECEIPT_WORDS = frozenset(
    """acknowledged connected console actual decision engine fallback outcome score support version
    expected http local lost paused post_ms published queued receipt receipt_ms response challenge
    has_orders rules_match roaming sync_ms target stage elapsed_ms failure
    allow notice deny ok denied expired offline rules waiting rejected verified closed forbidden
    synchronization request site verdict AssertionError KeyError ValueError StopIteration OSError
    TimeoutError URLError true false null""".split()
)


def diagnostic(line):
    if len(line) > 2048 or not line.isprintable() or "%" in line:
        return False
    if line.startswith(WARNING):
        # The watchdog in run.py sends basenames, line numbers and function names only.
        return all(
            re.fullmatch(r"(?:<[\w. ]+>|[\w.-]+):\d+/[\w.<>]+", frame)
            for frame in line.removeprefix(WARNING).split(" <- ")
        )
    # Only the selected receipt fields in resilience.py may pass, never a response body.
    receipt = re.fullmatch(
        r'(?:PASS |AssertionError: )shop\.read (\{[\w":, {}]+\})', line, re.ASCII
    )
    if not receipt:
        return False
    return RECEIPT_WORDS.issuperset(re.findall(r"[a-zA-Z_]+", receipt[1]))


def relay(fd):
    with os.fdopen(fd, "rb") as stream:
        for raw in stream:
            line = raw.removesuffix(b"\n").removesuffix(b"\r").decode("utf-8", "replace")
            if diagnostic(line):
                print(line, flush=True)


@contextmanager
def installed_output():
    # Keep watchdog warnings live, even if a native import hangs until the timeout.
    read, write = os.pipe()
    reader = threading.Thread(target=relay, args=(read,), daemon=True)
    reader.start()
    try:
        yield {"stdout": write, "stderr": subprocess.STDOUT}
    finally:
        os.close(write)
        reader.join(timeout=2)


def check_engine(engine, commit):
    with stage("Engine archive"):
        audit(engine, commit)
    clean = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("ABM_", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"))
    }
    for name, script, args, timeout in (
        ("Engine smoke", "smoke.py", (), 360),
        ("Policy and outage", "resilience.py", (), 360),
        ("Research protocol 2", "research_check.py", ("--protocol", "2"), 420),
    ):
        env = clean
        if script == "research_check.py":
            env = {**clean, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
        with stage(name, diagnostics=True) as output:
            run(
                sys.executable,
                ROOT / "scripts" / script,
                *args,
                "--engine",
                engine,
                env=env,
                timeout=timeout,
                **output,
            )


def check_shell(executable):
    if b"ABM_QA_HOME" in executable.read_bytes():
        raise SystemExit("The test-only build must not be distributed")


def macos(folder, commit):
    app = BUNDLE / "macos" / f"{PRODUCT}.app"
    with (app / "Contents/Info.plist").open("rb") as f:
        info = plistlib.load(f)
    if info["CFBundleShortVersionString"] != VERSION:
        raise SystemExit("Stale macOS app version")
    main = app / "Contents/MacOS" / info["CFBundleExecutable"]
    check_shell(main)
    run("lipo", main, "-verify_arch", "arm64")
    run("lipo", main.with_name("abm-engine"), "-verify_arch", "arm64")
    # The linker signs a standalone Mach-O. Seal the .app resources as well, leaving
    # PyInstaller's own signature and extracted Python libraries intact.
    signature = subprocess.check_output(
        ["codesign", "-dv", main], stderr=subprocess.STDOUT, text=True
    )
    if "Signature=adhoc" in signature:
        run("codesign", "--force", "--sign", "-", "--timestamp=none", "--options", "runtime", app)
    run("codesign", "--verify", "--strict", "--deep", app)
    staging, mount = folder / "stage", folder / "volume"
    staging.mkdir()
    mount.mkdir()
    run("ditto", app, staging / app.name)
    (staging / "Applications").symlink_to("/Applications", target_is_directory=True)
    image = folder / f"abm-{VERSION}-macos-arm64.dmg"
    # Newer macOS provides diskutil image. The macOS 15 CI runner also supports hdiutil.
    modern = subprocess.run(["diskutil", "image", "create", "from", "--help"], capture_output=True)
    if b"--volumeName" in modern.stdout + modern.stderr:
        run(
            "diskutil",
            "image",
            "create",
            "from",
            "--format",
            "UDZO",
            "--volumeName",
            PRODUCT,
            staging,
            image,
        )
        attach = ["diskutil", "image", "attach", "--readOnly", "--nobrowse", "--mountPoint"]
    else:
        run(
            "hdiutil",
            "create",
            "-volname",
            PRODUCT,
            "-srcfolder",
            staging,
            "-format",
            "UDZO",
            image,
        )
        attach = ["hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint"]
    with stage("DMG verification") as output:
        run("hdiutil", "verify", "-quiet", image, **output)
    with stage("DMG mount") as output:
        run(*attach, mount, image, **output)
    try:
        # Exercise the actual read-only image, including a space and Cyrillic in the path.
        installed = mount / app.name
        with stage("Installed macOS signature") as output:
            run("codesign", "--verify", "--strict", "--deep", installed, **output)
        check_engine(installed / "Contents/MacOS/abm-engine", commit)
    finally:
        with stage("DMG eject") as output:
            run("diskutil", "eject", mount, **output)
    return image


def windows(folder, commit, test_install):
    (installer,) = (BUNDLE / "nsis").glob(f"*_{VERSION}_x64-setup.exe")
    if CONFIG["bundle"]["windows"]["webviewInstallMode"]["type"] != "offlineInstaller":
        raise SystemExit("Use the offline WebView2 installer")
    if installer.stat().st_size < binary().stat().st_size + 50_000_000:
        raise SystemExit("Installer unexpectedly small. Check bundled WebView2.")
    result = folder / f"abm-{VERSION}-windows-x64.exe"
    shutil.copyfile(installer, result)
    if not test_install:
        check_shell(RELEASE / "auth-behavior-monitor.exe")
        check_engine(RELEASE / "abm-engine.exe", commit)
        print("NSIS installation was not tested on this computer.")
        return result

    # This path is only for a fresh, disposable Windows runner. The uninstaller modifies
    # per-user registration, so never run it on a developer's personal workstation.
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Use --test-install only in the GitHub-hosted desktop job")
    install = folder / "Контур входа"
    # NSIS requires /D to be the last argument and its path to be unquoted.
    with stage("NSIS install") as output:
        subprocess.run(
            f'"{result}" /S /D={install}', executable=result, check=True, timeout=300, **output
        )
    try:
        with stage("Installed Windows shell"):
            check_shell(install / "auth-behavior-monitor.exe")
        check_engine(install / "abm-engine.exe", commit)
    finally:
        with stage("NSIS uninstall") as output:
            uninstaller = install / "uninstall.exe"
            if uninstaller.is_file():
                run(uninstaller, "/S", timeout=90, **output)
                for _ in range(60):
                    if not (install / "abm-engine.exe").exists():
                        break
                    time.sleep(0.25)
            if (install / "abm-engine.exe").exists():
                raise SystemExit("Windows uninstaller left the engine in place")
    return result


def package(test_install=False):
    verify_version()
    commit = revision()
    engine = binary()
    audit(engine, commit)
    mac = target() == "aarch64-apple-darwin"
    kind = "app" if mac else "nsis"
    run(
        "node",
        ROOT / "node_modules/@tauri-apps/cli/tauri.js",
        "build",
        "--ci",
        "--bundles",
        kind,
        "--",
        "--locked",
    )
    with tempfile.TemporaryDirectory(dir=BUILD) as scratch:
        temp = Path(scratch)
        artifact = macos(temp, commit) if mac else windows(temp, commit, test_install)
        dest = BUILD / "packages" / artifact.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with artifact.open("rb") as f:
            checksum = hashlib.file_digest(f, "sha256").hexdigest()
        artifact.replace(dest)
        dest.with_suffix(dest.suffix + ".sha256").write_text(
            f"{checksum}  {dest.name}\n", encoding="ascii", newline="\n"
        )
        print(f"Test installer: {dest.name} ({dest.stat().st_size:,} bytes)")
        print(f"Commit {commit}, SHA256 {checksum}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--test-install", action="store_true", help="Exercise NSIS on the hosted Windows runner"
    )
    package(cli.parse_args().test_install)
