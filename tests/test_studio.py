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
    assert profiles[4]["args"] == ["--pilot-demo"]
    assert profiles[4]["env"]["ABM_HOME"].endswith("/.local/rehearsal")
    assert "9840" in profiles[4]["serverReadyAction"]["pattern"]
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


def test_only_the_disposable_workspace_is_cleaned(monkeypatch, tmp_path):
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    root = tmp_path / ".local/rehearsal"
    root.mkdir(parents=True)
    persistent = tmp_path / ".local/studio/data"
    persistent.mkdir(parents=True)
    saved = persistent / "console.sqlite3"
    saved.write_bytes(b"keep")
    cases = []
    for i in range(4):
        trial = root / f"trial-{i:032x}"
        trial.mkdir()
        (trial / ".trial").write_text(trial.name, encoding="ascii")
        (trial / "shop.sqlite3").write_bytes(b"test")
        (trial / "shop_key.secret").touch()
        cases.append(trial)
    (cases[1] / "notes.txt").touch()
    (cases[2] / ".trial").unlink()
    (cases[3] / ".trial").write_text("wrong", encoding="ascii")
    studio.discard_trials(root)
    assert not cases[0].exists()
    assert all((d / "shop.sqlite3").is_file() for d in cases[1:])
    with pytest.raises(SystemExit):
        studio.discard_trials(persistent)
    assert saved.read_bytes() == b"keep"


def test_rehearsal_does_not_follow_links(monkeypatch, tmp_path):
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    root = tmp_path / ".local/rehearsal"
    root.mkdir(parents=True)
    source = tmp_path / "source"
    source.mkdir()
    link = root / ("trial-" + "0" * 32)
    try:
        link.symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("This OS user cannot create symbolic links")
    marker = source / ".trial"
    marker.write_text(link.name, encoding="ascii")
    studio.discard_trials(root)
    assert marker.exists() and link.is_symlink()


def test_breakdown_is_the_same_as_the_score(capsys):
    from sentinel import rules

    assert set(rules.TITLES) == set(rules.WEIGHTS)
    samples = list(lesson.walkthrough())
    for (_, _, risk, _, _), raw in zip(samples, [8, 5, 116], strict=True):
        points = rules.contributions(risk["features"])
        assert [rules.TITLES[k] for k in points] == risk["reasons"]
        assert sum(points.values()) == raw
        assert min(100, raw) == risk["score"]
    assert rules.contributions({key: 0 for key in rules.TITLES}) == {}
    lesson.main()
    printed = capsys.readouterr().out
    assert "18 + 15 + 10 + 18 + 5 + 50 = 116" in printed
    assert "Изменился IP (+5)" in printed
