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
