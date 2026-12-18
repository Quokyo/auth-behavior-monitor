import io
import json
import sys
import time

import pytest

from scripts import deploy
from scripts import deploy_check as check
from scripts import deploy_pilot as probe


@pytest.fixture
def lab(tmp_path):
    return deploy.generate(tmp_path / "nodes", check.DOMAINS, check.IMAGE, isolated=True)


def profiles(root, node):
    manifest = json.loads((root / node / "compose.yaml").read_text("utf8"))
    return {role: manifest["services"][role]["environment"] for role in deploy.NODES[node]}


class Live:
    def __init__(self, role, env):
        self.role = role
        self.env = env

    def get(self):
        site = self.env[self.role]
        owner = self.env["console"]
        # The signed poll contributes the console status and expiry. Contact
        # and the expiry displayed to a user still come from the local process.
        opened = (
            owner["ABM_PILOT_OPEN"] == site["ABM_PILOT_OPEN"] == "1"
            and owner["ABM_PILOT_END"] == site["ABM_PILOT_END"]
        )
        return {
            "remote": True,
            "service": self.role,
            "user": None,
            "pilot": {
                "open": opened,
                "end": int(site["ABM_PILOT_END"]),
                "contact": site["ABM_CONTACT"],
                "otp": True,
            },
        }


def test_live_rollout_checks_old_and_new_services_and_closes_before_restore(lab, monkeypatch):
    creds = check.credentials()
    live = {k: v for node in deploy.NODES for k, v in profiles(lab, node).items()}
    clients = {role: Live(role, live) for role in deploy.ROLES}
    before = {node: profiles(lab, node) for node in deploy.NODES}
    changes, phases, removed, closed = [], [], [], []

    def compose(root, node, *args):
        roles = deploy.NODES[node]
        assert args[0] == "up" and "--wait" in args
        assert "--no-deps" in args and "--force-recreate" in args
        assert args[-len(roles) :] == roles
        changes.append(node)
        live.update(profiles(root, node))

    def observe(root, script, job):
        assert script == "scripts/deploy_pilot.py"
        phase, end = job["phase"], job["end"]
        assert probe.synced(clients, phase, end)
        if phase == "trial":
            assert job == {"phase": phase, "end": end, **creds}
            assert time.time() < end <= time.time() + 900
        else:
            assert set(job) == {"phase", "end"}
        phases.append(phase)

    def verify(root, code, role):
        if code == check.CHECK_REMOVAL:
            assert live[role]["ABM_PILOT_OPEN"] == "1"
            removed.append(role)
        else:
            assert code == check.CONFIRM_CLOSE
            assert live["console"]["ABM_PILOT_OPEN"] == "0"
            assert live[role]["ABM_PILOT_OPEN"] == "1"
            closed.append(role)

    monkeypatch.setattr(check, "compose", compose)
    monkeypatch.setattr(check, "https_probe", observe)
    monkeypatch.setattr(check, "shell", verify)
    monkeypatch.setattr(check, "heartbeat", lambda root: None)
    check.pilot_round(lab, creds, fresh_after=0)
    assert changes == ["analysis", "sites", "analysis", "sites"]
    assert phases == ["closed", "opening", "trial", "closing", "closed"]
    assert set(removed) == set(deploy.ROLES)
    assert set(closed) == set(deploy.NODES["sites"])
    assert before == {node: profiles(lab, node) for node in deploy.NODES}


@pytest.mark.parametrize("change", ["ports", "host", "database", "service", "pilot", "db_network"])
def test_opening_rejects_restored_or_out_of_scope_bundles_before_any_requests(
    lab, monkeypatch, change
):
    path = lab / "sites" / "compose.yaml"
    manifest = json.loads(path.read_text("utf8"))
    services = manifest["services"]
    env = services["office"]["environment"]
    if change == "ports":
        services["edge"]["ports"] = ["443:443"]
    elif change == "host":
        env["PGHOST"] = "unused.invalid"
    elif change == "database":
        env["PGDATABASE"] = "abm_restore_0123456789abcdef"
    elif change == "service":
        env["ABM_CONSOLE_URL"] = "https://unused.invalid"
    elif change == "pilot":
        env["ABM_PILOT_OPEN"] = "1"
    else:
        services["db-office"]["network_mode"] = "bridge"
    deploy.write(path, manifest, 0o600)
    monkeypatch.setattr(check, "https_probe", lambda *args: pytest.fail("No HTTPS allowed"))
    monkeypatch.setattr(check, "compose", lambda *args: pytest.fail("No restart allowed"))
    monkeypatch.setattr(deploy, "pilot", lambda *args: pytest.fail("No edits allowed"))
    with pytest.raises(ValueError):
        check.pilot_round(lab, check.credentials(), fresh_after=0)


def test_failed_trial_leaves_closed_configuration_for_teardown(lab, monkeypatch):
    def interrupted(root, script, job):
        if job["phase"] == "trial":
            raise RuntimeError("interrupted")

    monkeypatch.setattr(check, "https_probe", interrupted)
    monkeypatch.setattr(check, "apply_pilot", lambda *args: None)
    monkeypatch.setattr(check, "heartbeat", lambda root: None)
    with pytest.raises(RuntimeError, match="interrupted"):
        check.pilot_round(lab, check.credentials(), fresh_after=0)
    check.check_pilot_config(lab)


def test_probe_has_fixed_private_destinations_and_ephemeral_stdin(lab, monkeypatch, capsys):
    creds = check.credentials()
    invocations = []
    end = int(time.time()) + 600

    def run(*args, stdin):
        assert args[args.index("--network") + 1] == deploy.EDGE
        assert "--read-only" in args and "--rm" in args
        assert all(value not in repr(args) for value in creds.values())
        invocations.append(json.loads(stdin))

    monkeypatch.setattr(check, "run", run)
    check.pilot_probe(lab, "trial", end, creds)
    check.pilot_probe(lab, "closing", end)
    assert invocations == [
        {"phase": "trial", "end": end, **creds},
        {"phase": "closing", "end": end},
    ]
    streams = capsys.readouterr()
    assert all(value not in streams.out + streams.err for value in creds.values())
    assert probe.DOMAINS == {role: role + ".ci.test" for role in deploy.ROLES}
    assert probe.NoRedirect().redirect_request() is None
    monkeypatch.setattr(probe, "Client", lambda *args: pytest.fail("Target rejected too late"))
    with pytest.raises(AssertionError):
        probe.exercise({**invocations[0], "urls": {}}, None)


def test_client_error_does_not_disclose_a_secret(monkeypatch, capsys):
    sample = check.credentials()["otp"]

    def reject(*args, **kwargs):
        raise ValueError(sample)

    monkeypatch.setenv("ABM_CI_ISOLATED", "1")
    monkeypatch.setattr(probe.ssl, "create_default_context", reject)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    with pytest.raises(SystemExit) as exc:
        probe.main()
    streams = capsys.readouterr()
    assert sample not in str(exc.value) + streams.out + streams.err
    assert exc.value.__suppress_context__


def test_restored_operator_probe_does_not_trigger_another_study(lab, monkeypatch):
    sequence = []
    for name in ("compose", "shell", "rotation", "outage", "probe"):
        monkeypatch.setattr(check, name, lambda *args, **kwargs: None)

    def once(root, auth, fresh_after):
        assert fresh_after >= time.monotonic() + 30
        sequence.append("pilot")

    monkeypatch.setattr(check, "pilot_round", once)
    monkeypatch.setattr(check, "round_trip", lambda *args: sequence.append("restore"))
    check.exercise(lab)
    assert sequence == ["pilot", "restore"]
