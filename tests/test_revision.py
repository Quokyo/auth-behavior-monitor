import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from sentinel import revision

SOURCE = Path(__file__).resolve().parents[1]
LABEL = "0123456789abcdef" * 2 + "12345678"


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "Проект с пробелами"
    (root / "sentinel").mkdir(parents=True)
    monkeypatch.setattr(revision, "__file__", str(root / "sentinel/revision.py"))
    monkeypatch.delenv("ABM_REVISION", raising=False)
    monkeypatch.chdir(tmp_path)
    return root


@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_archive_uses_module_location_outside_project(project, ending):
    Path("ARCHIVE_REVISION").write_text("a" * 40, "ascii")
    (project / "ARCHIVE_REVISION").write_bytes(LABEL.encode() + ending)
    assert revision.archive_revision() == revision.revision() == LABEL


@pytest.mark.parametrize(
    "value",
    [
        b"",
        b"$Format:%H$\n",
        b"a" * 39,
        b"a" * 41,
        b"A" * 40,
        b"z" * 40,
        b"\xff" * 40,
        b" " + b"a" * 40,
        b"a" * 40 + b"+local",
        b"a" * 40 + b"\n\n",
        b"a" * 40 + b"\r\nextra",
    ],
)
def test_invalid_archive_labels(project, value):
    (project / "ARCHIVE_REVISION").write_bytes(value)
    assert revision.archive_revision() == revision.revision() == "unknown"


def test_missing_or_non_file_label(project):
    assert revision.revision() == "unknown"
    (project / "ARCHIVE_REVISION").mkdir()
    assert revision.revision() == "unknown"


def test_archive_marker_must_not_follow_links(project):
    target = project / "other"
    target.write_text(LABEL, "ascii")
    try:
        (project / "ARCHIVE_REVISION").symlink_to(target)
    except OSError:
        if os.name == "nt":
            pytest.skip("This Windows account cannot create symlinks")
        raise
    assert revision.revision() == "unknown"


def test_frozen_engine_and_explicit_revision_keep_precedence(project, monkeypatch):
    (project / "ARCHIVE_REVISION").write_text(LABEL, "ascii")
    monkeypatch.setenv("ABM_REVISION", "a" * 40 + "+local")
    assert revision.revision() == "a" * 40 + "+local"
    monkeypatch.setenv("ABM_REVISION", "invalid")
    assert revision.revision() == "unknown"
    monkeypatch.setenv("ABM_REVISION", "a" * 40)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert revision.revision() == "unknown"
    (project / "sentinel/commit.txt").write_text("b" * 40, "ascii")
    assert revision.revision() == "b" * 40


@pytest.mark.skipif(not shutil.which("git"), reason="git archive requires Git")
def test_real_archive_substitution_and_parent_repository_isolation(project, monkeypatch):
    # Keep user configuration, hooks, and any inherited index out of the test.
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=project, timeout=15)

    git("init", "--quiet", "--template=")
    shutil.copyfile(SOURCE / ".gitattributes", project / ".gitattributes")
    stamp = project / "ARCHIVE_REVISION"
    template = (SOURCE / "ARCHIVE_REVISION").read_bytes()
    if (SOURCE / ".git").exists():
        assert template.rstrip(b"\r\n") == b"$Format:%H$"
    else:
        # A ZIP may already carry the expanded label when its tests are run.
        template = b"$Format:%H$\n"
    stamp.write_bytes(template)
    shutil.copyfile(SOURCE / "sentinel/revision.py", project / "sentinel/revision.py")
    git("add", ".gitattributes", "ARCHIVE_REVISION", "sentinel/revision.py")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "test")
    head = git("rev-parse", "HEAD").decode("ascii").strip()
    git("archive", "--format=zip", "-o", "snapshot.zip", "HEAD")
    stamp.write_text(LABEL, "ascii")
    assert revision.archive_revision() == "unknown"
    assert revision.revision() == head
    monkeypatch.setenv("ABM_REVISION", LABEL)
    assert revision.revision() == LABEL
    monkeypatch.delenv("ABM_REVISION")
    (project / "sentinel/lab").mkdir()
    (project / "sentinel/lab/model.py").touch()
    assert revision.revision() == head + "+local"
    nested = project / "Распакованный проект"
    with zipfile.ZipFile(project / "snapshot.zip") as archive:
        archive.extractall(nested)
    monkeypatch.setattr(revision, "__file__", str(nested / "sentinel/revision.py"))
    assert revision.archive_revision() == revision.revision() == head
    (nested / "ARCHIVE_REVISION").unlink()
    assert revision.revision() == "unknown"
    (nested / ".git").mkdir()
    assert revision.revision() == "unknown"
