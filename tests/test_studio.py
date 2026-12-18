import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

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


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "workspace"
    (root / "dist").mkdir(parents=True)
    (root / "dist/index.html").touch()
    monkeypatch.setattr(studio, "ROOT", root)
    monkeypatch.setattr(studio, "socket", MagicMock())
    monkeypatch.setenv("ABM_HOME", str(tmp_path / "outside"))
    return root


def symlink(path, target, *, directory=False):
    try:
        path.symlink_to(target, target_is_directory=directory)
    except OSError:
        pytest.skip("Symbolic links are unavailable for this OS account")


@pytest.mark.parametrize("external", [False, True])
@pytest.mark.parametrize(
    "part,demo",
    [
        (".local", False),
        (".local/studio", False),
        (".local/studio/data", False),
        (".local", True),
        (".local/rehearsal", True),
    ],
)
def test_storage_refuses_redirect_before_making_children(workspace, part, demo, external):
    link = workspace / part
    link.parent.mkdir(parents=True, exist_ok=True)
    target = (workspace.parent if external else workspace) / "other"
    target.mkdir()
    note = target / "untouched"
    note.write_bytes(b"keep")
    symlink(link, target, directory=True)
    with pytest.raises(SystemExit, match="local"):
        studio.prepare(demo=demo)
    if demo:
        with pytest.raises(SystemExit):
            studio.discard_trials(workspace / ".local/rehearsal")
    studio.socket.socket.assert_not_called()
    assert link.is_symlink() and list(target.iterdir()) == [note] and note.read_bytes() == b"keep"


@pytest.mark.parametrize("demo", [False, True])
def test_storage_rejects_junction_or_nondirectory(workspace, monkeypatch, demo):
    parent = workspace / ".local"
    parent.write_bytes(b"keep")
    with pytest.raises(SystemExit):
        studio.prepare(demo=demo)
    assert parent.read_bytes() == b"keep"
    parent.unlink()
    parent.mkdir()
    # Exercise the junction branch even on hosts without Windows reparse points.
    monkeypatch.setattr(type(parent), "is_junction", lambda path: path == parent)
    with pytest.raises(SystemExit):
        studio.prepare(demo=demo)
    assert not list(parent.iterdir())


@pytest.mark.parametrize("kind", ["directory", "hardlink", "symlink", "dangling"])
@pytest.mark.parametrize(
    "name",
    [
        "console.sqlite3",
        "shop.sqlite3-wal",
        "office.sqlite3-shm",
        "console.sqlite3-journal",
        "shop_key.secret",
        "office_secret.secret",
    ],
)
def test_substituted_data_neither_opened_nor_cleaned(workspace, name, kind):
    data = workspace / ".local/studio/data"
    trials = workspace / ".local/rehearsal"
    trial = trials / ("trial-" + "a" * 32)
    target = workspace.parent / "other"
    if kind != "dangling":
        target.write_bytes(b"keep")
    for folder in (data, trial):
        folder.mkdir(parents=True)
        path = folder / name
        if kind == "directory":
            path.mkdir()
        elif kind == "hardlink":
            path.hardlink_to(target)
        else:
            symlink(path, target)
    marker = trial / ".trial"
    marker.write_text(trial.name, "ascii")
    sibling = trial / "office.sqlite3"
    sibling.write_bytes(b"unchanged")
    with pytest.raises(SystemExit, match="файлы"):
        studio.prepare()
    studio.socket.socket.assert_not_called()
    studio.discard_trials(trials)
    assert marker.exists() and sibling.read_bytes() == b"unchanged"
    assert (trial / name).exists() or (trial / name).is_symlink()
    if kind == "dangling":
        assert not target.exists()
    else:
        assert target.read_bytes() == b"keep"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX special file")
def test_nonregular_data_is_refused_without_opening_it(workspace):
    data = workspace / ".local/studio/data"
    data.mkdir(parents=True)
    os.mkfifo(data / "console_secret.secret")
    with pytest.raises(SystemExit, match="файлы"):
        studio.prepare()
    studio.socket.socket.assert_not_called()


def test_existing_data_and_unrelated_files_survive_demo(workspace, monkeypatch):
    data = studio.prepare()
    assert data == workspace / ".local/studio/data"
    for name in (*studio.DATA_FILES, "notes.txt"):
        (data / name).write_bytes(b"keep")
    assert studio.prepare() == data
    trials = workspace / ".local/rehearsal"

    def launch(folder, demo):
        assert demo and folder.parent == trials and folder.is_dir()
        assert (folder / ".trial").read_text("ascii") == folder.name
        for name in studio.DATA_FILES:
            (folder / name).write_bytes(b"temporary")

    monkeypatch.setattr(studio, "launch", launch)
    monkeypatch.setattr(sys, "argv", ["studio", "--pilot-demo"])
    studio.main()
    assert not list(trials.iterdir())
    assert all((data / name).read_bytes() == b"keep" for name in (*studio.DATA_FILES, "notes.txt"))
    assert not (workspace.parent / "outside").exists()


@pytest.mark.skipif(os.name != "nt", reason="Native NTFS directory junction")
def test_windows_junction_is_neither_used_nor_cleaned(workspace):
    target = workspace / "other"
    trial = target / ("trial-" + "7" * 32)
    trial.mkdir(parents=True)
    tag = trial / ".trial"
    tag.write_text(trial.name, "ascii")
    (workspace / ".local").mkdir()
    # Use fixed relative arguments in this disposable workspace only.
    subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", r".local\rehearsal", "other"],
        cwd=workspace,
        check=True,
        capture_output=True,
        timeout=15,
    )
    parent = workspace / ".local/rehearsal"
    assert parent.is_junction()
    with pytest.raises(SystemExit):
        studio.prepare(demo=True)
    with pytest.raises(SystemExit):
        studio.discard_trials(parent)
    assert tag.read_text("ascii") == trial.name


def test_rehearsal_preserves_shared_marker_and_refuses_name_collision(workspace, monkeypatch):
    parent = studio.prepare(demo=True)
    token = "1" * 32
    trial = parent / ("trial-" + token)
    trial.mkdir()
    original = workspace / "shared"
    original.write_text(trial.name, "ascii")
    (trial / ".trial").hardlink_to(original)
    data = trial / "shop.sqlite3"
    data.write_bytes(b"keep")
    studio.discard_trials(parent)
    assert data.read_bytes() == b"keep"
    monkeypatch.setattr(studio.secrets, "token_hex", lambda size: token)
    monkeypatch.setattr(studio, "launch", lambda *_: pytest.fail("Unexpected service launch"))
    monkeypatch.setattr(sys, "argv", ["studio", "--pilot-demo"])
    with pytest.raises(SystemExit, match="каталог репетиции"):
        studio.main()
    assert original.read_text("ascii") == trial.name and data.read_bytes() == b"keep"
