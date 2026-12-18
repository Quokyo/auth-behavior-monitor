"""No network or model training. The independent manual run uses scripts/capacity.py."""

import io
import json
import sqlite3
import urllib.error
from collections import Counter
from types import SimpleNamespace

import pytest

from scripts import capacity


def test_local_environment_and_no_target_options(monkeypatch, capsys):
    for name in ("ABM_HOME", "ABM_BIND", "ABM_SHOP_URL", "ABM_CONSOLE_URL", "PGHOST", "HTTP_PROXY"):
        monkeypatch.setenv(name, "ignore-this")
    monkeypatch.setenv("ABM_PUBLIC", "1")
    env = capacity.environment()
    assert env["OMP_NUM_THREADS"] == env["OPENBLAS_NUM_THREADS"] == "1"
    assert env["ABM_PUBLIC"] == "0"
    assert "ignore-this" not in env.values()
    assert env["ABM_INSTANCE"] != capacity.environment()["ABM_INSTANCE"]
    client = capacity.local_client(30011)
    assert client.url == "http://127.0.0.1:30011"
    assert not any(hasattr(handler, "proxies") for handler in client.http.handlers)
    with pytest.raises(urllib.error.URLError):
        capacity.NoRedirect().redirect_request()
    monkeypatch.setattr(capacity, "exercise", lambda: pytest.fail("Unexpected run"))
    for flag in ("--target", "--url", "--port", "--engine", "--threads", "--home"):
        with pytest.raises(SystemExit) as exc:
            capacity.main([flag, "ignored"])
        assert exc.value.code == 2
        capsys.readouterr()


def test_stale_health_marker_prevents_registration_and_removes_temporary_state(monkeypatch):
    spawned = []

    class Process:
        def __init__(self, args, **opts):
            self.stdin = io.BytesIO()
            self.pid = 77
            self.home = capacity.Path(args[args.index("--home") + 1])
            self.waited = False
            spawned.append(self)

        def wait(self, timeout):
            self.waited = True
            return 0

        def poll(self):
            return None

    monkeypatch.setattr(capacity, "ports", lambda: 31000)
    monkeypatch.setattr(capacity.subprocess, "Popen", Process)

    def wrong(_):
        return SimpleNamespace(
            request=lambda path: {"ok": True, "service": "console", "run": "stale"}
        )

    monkeypatch.setattr(capacity, "local_client", wrong)
    with pytest.raises(RuntimeError, match="чужая"):
        with capacity.sandbox():
            pytest.fail("A foreign process must never receive test credentials")
    assert len(spawned) == 1
    assert spawned[0].stdin.closed and spawned[0].waited and not spawned[0].home.exists()


def test_every_wave_is_bounded_and_every_account_has_the_same_exposure():
    used = {n: Counter() for n in (1, 2, 4, 8)}
    for width, users in capacity.batches():
        assert len(users) == len(set(users)) == width <= 8
        used[width].update(users)
        if width > 1:
            assert sum(i % 2 == 0 for i in users) == width // 2
    assert all(value == {user: 3 for user in range(8)} for value in used.values())


def test_each_user_only_logs_in_once_with_the_credentials_just_created(monkeypatch):
    names = set()

    class Guest:
        def __init__(self, port):
            self.port = port
            self.registered = None
            self.scenario = None

        def post(self, name, body=None, **options):
            if name == "register":
                assert body["username"] not in names
                names.add(body["username"])
                self.registered = body.copy()
            elif name == "scenario":
                self.scenario = body["name"]
            else:
                assert name == "login" and body == self.registered and self.scenario == "home"
                self.registered = None
                return dict(decision="allow", fallback=False, csrf="test")

    monkeypatch.setattr(capacity, "local_client", Guest)
    for offset in (0, 8, 16):
        users = capacity.accounts(30000, offset)
        assert [user[1].port for user in users] == [30001, 30002] * 4
        assert all(client.registered is None for _, client, _ in users)
    assert len(names) == 24


def test_aggregate_counts_and_nearest_rank_p95():
    states = ["reserve_denied", "reserve", "error"] + 21 * ["online"]
    rows = [capacity.Read("shop", 1, i + 1, state, i) for i, state in enumerate(states)]
    assert capacity.describe(rows) == {
        "requests": 24,
        "decisions": 21,
        "reserve": 2,
        "reserve_denied": 1,
        "errors": 1,
        "median_ms": 12.5,
        "p95_ms": 23,
    }
    assert capacity.describe([])["p95_ms"] is None
    assert (
        capacity.classify("shop", 200, {"fallback": False, "decision": "allow", "orders": []})
        == "online"
    )
    assert (
        capacity.classify("office", 200, {"fallback": True, "decision": "notice", "document": {}})
        == "reserve"
    )
    assert capacity.classify("office", 403, {"fallback": True}) == "reserve_denied"
    for status, body in (
        (500, {}),
        (200, None),
        (200, {"decision": "allow", "fallback": 0, "orders": []}),
        (200, {"decision": "allow", "fallback": False, "document": {}}),
    ):
        assert capacity.classify("shop", status, body) == "error"


def test_independent_ledger_checks_markers_and_never_returns_identifiers(tmp_path):
    db = sqlite3.connect(tmp_path / "console.sqlite3")
    try:
        db.execute("""CREATE TABLE sentinel_event(
               subject TEXT, op TEXT, outcome TEXT, fallback INTEGER, observation TEXT, evaluation TEXT
           )""")
        db.executemany(
            "INSERT INTO sentinel_event VALUES (?,?,?,?,?,?)",
            [
                (
                    "secret-A",
                    "read",
                    "ok",
                    0,
                    '{"simulated":true}',
                    '{"comparison":{"status":"ok"}}',
                ),
                ("secret-A", "read", "denied", 1, '{"simulated":true}', "{}"),
                ("secret-B", "read", "verified", 0, '{"simulated":false}', "{}"),
                ("secret-B", "login", "ok", 0, '{"simulated":true}', "{}"),
            ],
        )
        db.commit()
    finally:
        db.close()
    ledger = capacity.ledger(tmp_path)
    assert ledger == {
        "reads": 3,
        "success": 2,
        "reserve": 1,
        "compared": 1,
        "synthetic": 2,
        "accounts": 2,
    }
    assert "secret" not in json.dumps(ledger)
    with pytest.raises(sqlite3.OperationalError):
        capacity.query(tmp_path, "DELETE FROM sentinel_event")


def test_report_succeeds_only_when_all_requests_and_model_can_be_reconciled():
    phases = {key: {"total": {"decisions": 96}} for key in capacity.PHASES}
    data = {
        "phases": phases,
        "protocol_2": {"all_during_lease": True},
        "ledger": {
            "reads": 288,
            "success": 288,
            "reserve": 0,
            "compared": 96,
            "synthetic": 288,
            "accounts": 24,
        },
    }
    assert capacity.verified(data)
    for count in data["ledger"]:
        broken = json.loads(json.dumps(data))
        broken["ledger"][count] += 1
        assert not capacity.verified(broken)
    data["protocol_2"]["all_during_lease"] = False
    assert not capacity.verified(data)


def test_native_memory_sample_sums_sites_at_the_same_instant(monkeypatch):
    values = {"console": 300, "shop": 200, "office": 110}
    monkeypatch.setattr(capacity, "resident", lambda _: values.copy())
    assert capacity.sample({}) == {**values, "sites": 310}


def test_failure_never_echoes_request_details(monkeypatch):
    def fail():
        raise ValueError("confidential")

    monkeypatch.setattr(capacity, "exercise", fail)
    with pytest.raises(SystemExit) as exc:
        capacity.main(["--json"])
    assert "confidential" not in str(exc.value)
