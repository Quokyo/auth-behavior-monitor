import json
from pathlib import Path

import pytest

from scripts import lesson, studio
from sentinel.rules import defaults, respond


def test_example_runs_actual_policy():
    cases = list(lesson.walkthrough())
    assert [r["score"] for _, _, r, _, _ in cases] == [8, 5, 100]
    assert [r["baseline"] for _, _, r, _, _ in cases] == [True, True, False]
    assert [r["features"]["handoff"] for _, _, r, _, _ in cases] == [0, 0, 1]
    assert [row[-2:] for row in cases] == [
        ("allow", "allow"),
        ("allow", "allow"),
        ("notice", "deny"),
    ]
    assert respond(defaults("shop"), "login", None) == "allow"
    assert respond(defaults("office"), "login", None) == "challenge"


def test_vscode_profiles():
    root = Path(__file__).resolve().parents[1]
    tasks = json.loads((root / ".vscode/tasks.json").read_text("utf8"))
    labels = {task["label"] for task in tasks["tasks"]}
    profiles = json.loads((root / ".vscode/launch.json").read_text("utf8"))["configurations"]
    assert profiles[0]["module"] == "scripts.studio"
    assert profiles[1]["module"] == "scripts.lesson"
    for profile in profiles:
        assert profile["preLaunchTask"] in labels
        assert profile["env"]["ABM_PUBLIC"] == "0"
        assert profile["python"].endswith("/.venv/bin/python")
        assert profile["windows"]["python"].endswith(r"\.venv\Scripts\python.exe")
        assert (root / profile["module"].replace(".", "/")).with_suffix(".py").is_file()


def test_studio_requires_its_own_listener(monkeypatch, tmp_path):
    import socket

    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/index.html").touch()
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        monkeypatch.setattr(studio, "BASE", occupied.getsockname()[1])
        with pytest.raises(SystemExit, match="Порт"):
            studio.prepare()
