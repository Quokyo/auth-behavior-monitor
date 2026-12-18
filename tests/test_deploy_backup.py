import hashlib
import io
import json
import sys
from types import SimpleNamespace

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


@pytest.fixture
def prepared(snapshot, monkeypatch):
    node, archive, _ = snapshot
    identity = node / "test.identity"
    deploy.write(identity, "synthetic-identity", 0o600)
    # The deployment CLI is POSIX-only. Exercise the same mocked command sequence
    # on Windows without weakening the production check on identity permissions.
    if sys.platform == "win32":
        monkeypatch.setattr(backup, "stat", SimpleNamespace(S_IMODE=lambda mode: 0o600))
    monkeypatch.setattr(backup.secrets, "token_hex", lambda n: "a" * (2 * n))

    def restore():
        return backup.restore(node, "shop", "local/abm:testing", archive, identity)

    return restore


@pytest.mark.parametrize(
    "failure", ["", "pipe", "marker", "cleanup", "response", "interrupt", "publish"]
)
def test_only_verified_quarantine_becomes_a_restore_candidate(prepared, monkeypatch, failure):
    from scripts import deploy_restore

    pending = "abm_pending_" + "a" * 16
    ready = "abm_restore_" + "a" * 16
    stages = []

    def pipe(source, target, *, stdin):
        assert source[:3] == ["age", "-d", "-i"]
        assert "--single-transaction" in target and "--exit-on-error" in target
        assert target[target.index("-d") + 1] == pending
        assert stdin.read() == b"encrypted-dump"
        stages.append("pipe")
        if failure == "pipe":
            raise ValueError("aborted")

    def run(command):
        assert "synthetic-identity" not in repr(command)
        if "createdb" in command:
            assert command[-1] == pending
            stages.append("create")
            return b""
        assert "psql" in command
        name = command[command.index("-d") + 1]
        statement = command[-1]
        assert name in ("postgres", pending)
        if statement.startswith("SELECT role"):
            assert name == pending
            stages.append("marker")
            return b"console" if failure == "marker" else b"shop"
        assert "--single-transaction" in command and "--set=ON_ERROR_STOP=on" in command
        if name == pending:
            assert statement == deploy_restore.cleanup(pending, "shop")
            stages.append("cleanup")
            if failure == "cleanup":
                raise ValueError("cleanup failed")
            if failure == "interrupt":
                raise KeyboardInterrupt
            return b"unknown" if failure == "response" else deploy_restore.CLEAN + b"\n"
        if statement == deploy_restore.prepare(pending):
            stages.append("prepare")
        elif statement == deploy_restore.quarantine(pending):
            stages.append("quarantine")
        else:
            assert statement == deploy_restore.publish(pending)[1]
            stages.append("publish")
            if failure == "publish":
                raise ValueError("rename failed")
        return b""

    monkeypatch.setattr(backup, "pipe", pipe)
    monkeypatch.setattr(backup, "run", run)
    if not failure:
        assert prepared() == ready
        assert stages == ["create", "prepare", "pipe", "marker", "cleanup", "publish"]
    else:
        with pytest.raises(ValueError, match="запрещены"):
            prepared()
        assert stages[-1] == "quarantine"
        assert ("publish" in stages) == (failure == "publish")


def test_failed_quarantine_does_not_claim_isolation(prepared, monkeypatch):
    def interrupted(*args, **kwargs):
        raise OSError("network unavailable")

    monkeypatch.setattr(backup, "run", lambda command: b"")
    monkeypatch.setattr(backup, "sql", interrupted)
    with pytest.raises(ValueError, match="Не удалось подтвердить изоляцию"):
        prepared()


@pytest.mark.parametrize(
    "unsafe",
    [
        "abm",
        "postgres",
        "abm_restore_" + "0" * 16,
        "abm_pending_0",
        "abm_pending_" + "a" * 16 + ";",
        None,
    ],
)
def test_restore_commands_refuse_live_or_malformed_names(unsafe):
    from scripts import deploy_restore

    for command in (deploy_restore.prepare, deploy_restore.quarantine, deploy_restore.publish):
        with pytest.raises(ValueError):
            command(unsafe)
    with pytest.raises(ValueError):
        deploy_restore.cleanup(unsafe, "shop")
    with pytest.raises(ValueError):
        deploy_restore.cleanup("abm_pending_" + "a" * 16, "unknown")


def test_restore_schema_review_and_host_python_compatibility():
    import ast

    from django.apps import apps

    from scripts import deploy_check, deploy_restore

    current = {model._meta.db_table for model in apps.get_app_config("sentinel").get_models()}
    assert current == {"sentinel_" + name for name in deploy_restore.BASE + deploy_restore.PILOT}
    for snippet in (
        deploy_check.SEED_RESTORE,
        deploy_check.CHECK_RESTORE,
        deploy_check.CHECK_ORDINARY,
    ):
        ast.parse(snippet)
    migrations = deploy.REPO / "sentinel" / "migrations"
    assert tuple(sorted(p.stem for p in migrations.glob("[0-9]*.py"))) == deploy_restore.MIGRATIONS
    for module in (deploy, backup, deploy_restore):
        ast.parse(
            (deploy.REPO / "scripts" / (module.__name__.split(".")[-1] + ".py")).read_bytes(),
            feature_version=(3, 11),
        )
