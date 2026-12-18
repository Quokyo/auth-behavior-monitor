"""Launch the separate desktop-check binary against a temporary local database."""

import os
import subprocess
import tempfile
from pathlib import Path

from desktop_engine import BUILD, ROOT

if __name__ == "__main__":
    subprocess.run(
        [
            "cargo",
            "build",
            "--release",
            "--locked",
            "--features",
            "custom-protocol,desktop-check",
            "--manifest-path",
            ROOT / "src-tauri/Cargo.toml",
        ],
        cwd=ROOT,
        check=True,
    )
    exe = ROOT / "src-tauri/target/release/auth-behavior-monitor"
    if os.name == "nt":
        exe = exe.with_suffix(".exe")
    BUILD.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        # Seed conflicting server variables. The local supervisor must not inherit these.
        env = dict(os.environ, ABM_QA_HOME=folder, ABM_PUBLIC="1", ABM_PORT="9999")
        run = subprocess.run([exe], cwd=folder, env=env, timeout=215, check=False)
        report = Path(folder) / "report.txt"
        if not report.exists():
            raise SystemExit("Native test produced no report. Build with feature desktop-check.")
        message = report.read_text("utf-8")
        if run.returncode or message != "PASS":
            raise SystemExit(f"Desktop test failed ({run.returncode}): {message}")
        print(
            "PASS: native picker, HTTPS, IPC, cookies, site links, export, port collision and shutdown"
        )
