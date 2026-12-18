"""Profile 03 is a debugger test, not a generic terminal client."""

import os
from pathlib import Path

import pytest


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import debug_check

    python = tmp_path / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.touch()
    launcher = tmp_path / "debugpy/launcher"
    launcher.mkdir(parents=True)
    (launcher / "__main__.py").touch()
    request = {
        "kind": "integrated",
        "cwd": str(tmp_path),
        "env": {},
        "args": [str(python), str(launcher), "52341", "--", "-m", "scripts.studio"],
    }
    sockets = [{"host": "127.0.0.1", "port": 52341, "internal": True}]
    return debug_check, request, tmp_path, launcher, sockets


def test_only_canonical_launcher_is_executed(terminal):
    debug, request, root, launcher, sockets = terminal
    command = request["args"].copy()
    request["args"][1] = str(launcher.parent / "adapter/../../debugpy/launcher")
    assert debug.terminal_command(request, root, launcher, sockets) == command


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("kind", "external"),
        ("cwd", "outside"),
        ("env", {"PYTHONPATH": "outside"}),
        ("argsCanBeInterpretedByShell", True),
        (0, "other-python"),
        (1, "other-launcher"),
        (2, "52342"),
        (4, "-c"),
        (5, "another.module"),
    ],
)
def test_refuse_unexpected_terminal_parameters(terminal, key, value):
    debug, request, root, launcher, sockets = terminal
    target = request["args"] if isinstance(key, int) else request
    target[key] = value
    with pytest.raises(debug.CheckError):
        debug.terminal_command(request, root, launcher, sockets)


@pytest.mark.parametrize(("host", "internal"), [("127.0.0.1", False), ("example.invalid", True)])
def test_only_internal_adapter_socket(terminal, host, internal):
    debug, request, root, launcher, sockets = terminal
    sockets[0].update(host=host, internal=internal)
    with pytest.raises(debug.CheckError):
        debug.terminal_command(request, root, launcher, sockets)
