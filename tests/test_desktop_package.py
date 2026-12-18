"""Small tests for the CI reporter. No installer or native UI is started."""

import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def package(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    import desktop_package

    return desktop_package


def test_installed_failure_redacts_arguments_and_streams_diagnostics(package, capsys):
    warning = (
        "::warning title=Experiment in progress::"
        "<frozen importlib._bootstrap>:496/_call_with_frames_removed <- multiarray.py:11/<module>"
    )
    receipt = 'AssertionError: shop.read {"target": 3, "response": {"fallback": true}}'
    lines = [
        warning,
        receipt,
        "::error::private",
        warning + "%0Aprivate",
        warning + " <- /private/file.py:1/start",
        'PASS shop.read {"csrf":"private"}',
        "private",
    ]
    script = f"import sys; print({chr(10).join(lines)!r}, file=sys.stderr); sys.exit(23)"
    with (
        pytest.raises(SystemExit) as failure,
        package.stage("Engine smoke", diagnostics=True) as output,
    ):
        package.run(sys.executable, "-c", script, "--private", **output)
    assert failure.value.code != 0
    log = capsys.readouterr().out
    assert "private" not in log
    assert warning in log and receipt in log
    assert "::error title=Engine smoke::" in log and "exit code 23" in log
    assert log.count("::group::") == log.count("::endgroup::") == 1


def test_protocol_timeout_identifies_the_exact_stage(package, capsys, monkeypatch):
    calls = []

    def run(_, script, *args, timeout, env, **output):
        calls.append((script.name, timeout))
        assert not any(key.upper().startswith("ABM_") for key in env)
        if script.name == "research_check.py":
            assert args[:2] == ("--protocol", "2")
            raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setenv("ABM_HOME", "private")
    monkeypatch.setattr(package, "run", run)
    monkeypatch.setattr(package, "audit", lambda *_: None)
    with pytest.raises(SystemExit):
        package.check_engine(Path("private"), "revision")
    assert calls == [("smoke.py", 360), ("resilience.py", 360), ("research_check.py", 420)]
    log = capsys.readouterr().out
    assert "::error title=Research protocol 2::" in log and "timeout after 420 s" in log
    assert "private" not in log and "--protocol" not in log
    assert log.count("::group::") == log.count("::endgroup::") == 4


def test_local_checks_keep_native_diagnostics(package, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS")
    with pytest.raises(subprocess.TimeoutExpired), package.stage("NSIS install") as output:
        assert output == {}
        raise subprocess.TimeoutExpired("installer", 300)
    assert not capsys.readouterr().out


@pytest.mark.parametrize("modern", [True, False])
def test_macos_checks_mounted_copy_and_ejects(package, tmp_path, monkeypatch, capsys, modern):
    monkeypatch.setattr(package, "BUNDLE", tmp_path)
    app = tmp_path / "macos" / f"{package.PRODUCT}.app"
    main = app / "Contents/MacOS/application"
    main.parent.mkdir(parents=True)
    main.touch()
    (app / "Contents/Info.plist").write_bytes(
        package.plistlib.dumps(
            {"CFBundleExecutable": "application", "CFBundleShortVersionString": package.VERSION}
        )
    )
    # Do not require symlink privileges on Windows or invoke system signing utilities.
    monkeypatch.setattr(Path, "symlink_to", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(subprocess, "check_output", lambda *_args, **_kwargs: "Signature=adhoc")
    help_text = b"--volumeName" if modern else b""
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, help_text, b"")
    )
    commands = []
    monkeypatch.setattr(package, "run", lambda *args, **kwargs: commands.append(args))
    inspected = []
    monkeypatch.setattr(package, "check_engine", lambda *args: inspected.append(args))
    image = package.macos(tmp_path, "revision")
    mount = tmp_path / "volume"
    assert inspected == [(mount / app.name / "Contents/MacOS/abm-engine", "revision")]
    assert ("hdiutil", "verify", "-quiet", image) in commands
    assert commands[-1] == ("diskutil", "eject", mount)
    assert commands[-3][0] == ("diskutil" if modern else "hdiutil")
    assert "::group::DMG verification" in capsys.readouterr().out


def test_windows_checks_installed_copy_and_uninstalls(package, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setattr(package, "BUNDLE", tmp_path)
    nsis = tmp_path / "nsis"
    nsis.mkdir()
    with (nsis / f"demo_{package.VERSION}_x64-setup.exe").open("wb") as file:
        file.truncate(50_000_001)
    binary = tmp_path / "engine"
    binary.touch()
    monkeypatch.setattr(package, "binary", lambda: binary)
    monkeypatch.setattr(package.shutil, "copyfile", lambda src, dst: dst.touch())
    install = tmp_path / "Контур входа"
    calls = []

    def fake_run(args, **kwargs):
        calls.append(kwargs["timeout"])
        if isinstance(args, str):
            install.mkdir()
            for name in ("auth-behavior-monitor.exe", "abm-engine.exe", "uninstall.exe"):
                (install / name).touch()
        else:
            assert args == (install / "uninstall.exe", "/S")
            (install / "abm-engine.exe").unlink()

    monkeypatch.setattr(subprocess, "run", fake_run)
    inspected = []
    monkeypatch.setattr(package, "check_engine", lambda *args: inspected.append(args))
    package.windows(tmp_path, "revision", test_install=True)
    assert inspected == [(install / "abm-engine.exe", "revision")]
    assert calls == [300, 90]
    log = capsys.readouterr().out
    assert "::group::NSIS install" in log and "::group::NSIS uninstall" in log
