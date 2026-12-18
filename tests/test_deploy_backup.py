import hashlib
import io
import json
import sys

import pytest

from scripts import deploy
from scripts import deploy_backup as backup


@pytest.fixture
def snapshot(tmp_path):
    root = deploy.generate(
        tmp_path / "nodes", {s: s + ".ci.test" for s in deploy.ROLES}, "local/abm:testing"
    )
    node = root / "sites"
    archive = tmp_path / "archive"
    archive.mkdir(mode=0o700)
    content = b"encrypted-dump"
    meta = {
        "format": 1,
        "role": "shop",
        "image": "local/abm:testing",
        "sha256": hashlib.sha256(content).hexdigest(),
    }
    deploy.write(archive / "metadata.json", {**meta, "hmac": backup.auth(node, meta)}, 0o600)
    (archive / "data.age").write_bytes(content)
    return node, archive, content


def test_binding_to_origin_and_content(snapshot):
    node, archive, content = snapshot
    source = io.BytesIO(content)
    assert backup.verify(node, "shop", archive, source)["role"] == "shop"
    assert source.read() == content
    with pytest.raises(ValueError):
        backup.verify(node, "office", archive, io.BytesIO(content))
    with pytest.raises(ValueError):
        backup.verify(node.parent / "analysis", "shop", archive, io.BytesIO(content))
    with pytest.raises(ValueError):
        backup.verify(node, "shop", archive, io.BytesIO(content[:-1]))
    path = archive / "metadata.json"
    changed = json.loads(path.read_text())
    changed["image"] = "local/abm:other"
    deploy.write(path, changed, 0o600)
    with pytest.raises(ValueError):
        backup.verify(node, "shop", archive, io.BytesIO(content))


def test_restore_refuses_wrong_revision_before_touching_database(snapshot, monkeypatch):
    node, archive, _ = snapshot
    identity = node / "test.identity"
    deploy.write(identity, "test-fixture", 0o600)
    monkeypatch.setattr(backup, "run", lambda *args: pytest.fail("No PostgreSQL calls allowed"))
    with pytest.raises(ValueError):
        backup.restore(node, "shop", "local/abm:other", archive, identity)


def test_failed_backup_is_never_published(tmp_path, snapshot, monkeypatch):
    node, archive, _ = snapshot
    directory = tmp_path / "copies"
    directory.mkdir(mode=0o700)
    monkeypatch.setattr(backup, "check_db", lambda *args: None)

    def interrupted(*args, stdout):
        stdout.write(b"partial")
        raise ValueError("aborted")

    monkeypatch.setattr(backup, "pipe", interrupted)
    with pytest.raises(ValueError, match="aborted"):
        backup.save(node, "shop", "local/abm:testing", directory, "age1" + "k" * 58)
    assert not list(directory.iterdir())


@pytest.mark.parametrize("a,b", [(0, 1), (2, 0), (3, 4)])
def test_stream_fails_if_either_process_fails(a, b):
    with pytest.raises(ValueError):
        backup.pipe(
            [sys.executable, "-c", f"raise SystemExit({a})"],
            [sys.executable, "-c", f"raise SystemExit({b})"],
        )
