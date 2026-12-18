import gzip
import json
import secrets
import time
from datetime import timedelta
from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import Client
from django.utils import timezone

from sentinel import collector, research, rules, wire
from sentinel.lab.v2.reference import frozen
from sentinel.models import Access, Event, Research, Setting, Trail

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def isolated(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    research.frozen.cache_clear()
    yield
    research.frozen.cache_clear()


def browser():
    return Client(
        HTTP_HOST=settings.ORIGINS[settings.ROLE].split("//")[1], enforce_csrf_checks=True
    )


def post(c, body, status=200, action="research"):
    token = c.get("/api/state").json()["csrf"]
    response = c.post(
        "/api/" + action, body, content_type="application/json", HTTP_X_CSRFTOKEN=token
    )
    assert response.status_code == status, response.content[:200]
    return response.json()


@pytest.fixture
def admin():
    client = browser()
    post(client, {"username": "researcher", "password": secrets.token_hex(18)}, action="register")
    return client


def online(**fields):
    return {"kind": "run", "protocol": 1, "seed": 224, **fields}


def calculation(seed, revision):
    artifact = frozen()
    summary = {
        "protocol": 1,
        "seed": seed,
        "revision": revision,
        "recounted": True,
        "model_sha256": research.checksum(wire.encode(artifact)),
    }
    return summary, artifact, [{"synthetic": True}]


@pytest.fixture
def run(admin, monkeypatch):
    monkeypatch.setattr(research.lab, "run", calculation)
    return post(admin, online())["run"]


def test_access(admin, run):
    unregistered = browser()
    paths = ("/api/lab", f"/api/export?format=log&run={run}")
    for path in paths:
        assert unregistered.get(path).status_code == 401
    assert admin.post("/api/research", online(), content_type="application/json").status_code == 403
    User.objects.update(is_superuser=False)
    for path in paths:
        assert admin.get(path).status_code == 403
    post(admin, {"kind": "observe", "run": run}, 403)
    post(admin, online(), 403)
    assert not Research.objects.get().active


@pytest.mark.parametrize(
    "data",
    [
        online(seed=False),
        online(seed=-1),
        online(seed=2**31),
        online(protocol=True),
        online(protocol=3),
        {"kind": "observe", "run": 0},
        {"kind": "unblock", "run": 1},
    ],
)
def test_bad_arguments_no_calculation(admin, data):
    post(admin, data, 400)
    assert not Setting.objects.filter(pk="lab:lease").exists()


def test_single_run_and_failure_cleanup(admin, monkeypatch):
    lease = Setting.objects.create(
        name="lab:lease", data={"until": time.time() + 30, "token": "other"}
    )
    post(admin, online(), 409)
    assert admin.get("/api/lab").json()["running"]
    Setting.objects.filter(pk=lease.pk).update(data={"until": 0})

    def wrong(seed, revision):
        result, model, records = calculation(seed, revision)
        model["seed"] += 1
        return result, model, records

    monkeypatch.setattr(research.lab, "run", wrong)
    post(admin, online(), 422)
    lease.refresh_from_db()
    assert lease.data == {} and not Research.objects.exists()


@pytest.mark.parametrize("case", ["revoked", "lost", "expired", "degraded"])
def test_finish_requires_session_and_lease(admin, monkeypatch, case):
    def delayed(seed, revision):
        if case == "revoked":
            Access.objects.update(revoked=timezone.now())
        if case == "degraded":
            User.objects.update(is_superuser=False)
        if case == "lost":
            Setting.objects.filter(pk="lab:lease").update(
                data={"token": "next", "until": time.time() + 60}
            )
        if case == "expired":
            lease = Setting.objects.get(pk="lab:lease")
            lease.data["until"] = 0
            lease.save()
        return calculation(seed, revision)

    monkeypatch.setattr(research.lab, "run", delayed)
    post(admin, online(), {"revoked": 401, "degraded": 403}.get(case, 409))
    assert not Research.objects.exists()
    lease = Setting.objects.get(pk="lab:lease")
    assert lease.data.get("token") == ("next" if case == "lost" else None)


def test_archive_and_audit(admin, run):
    entry = admin.get("/api/lab").json()["runs"][0]
    assert not entry["permission"] and not entry["active"] and "artifact" not in entry
    assert Trail.objects.filter(verb="experiment", ref=str(run)).exists()
    for kind in ("log", "summary", "model"):
        response = admin.get(f"/api/export?run={run}&format={kind}")
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        assert research.checksum(response.content) == response.headers["X-Content-SHA256"]
        if kind == "log":
            data = json.loads(response.content)
            assert data["result"] == entry["result"] and data["rows"] == [{"synthetic": True}]
    for query in (
        "run=0&format=log",
        "run=1&format=zip",
        "run=+1&format=model",
        "run=９&format=log",
        "run=9223372036854775808&format=log",
    ):
        assert admin.get("/api/export?" + query).status_code == 400
    assert admin.get("/api/export?run=888&format=log").status_code == 404
    for damaged in (b"bad", gzip.compress(b"other"), gzip.compress(b"{}")[:-3]):
        Research.objects.update(journal=damaged)
        assert admin.get(f"/api/export?run={run}&format=log").status_code == 409
    Research.objects.update(artifact={})
    assert admin.get(f"/api/export?run={run}&format=model").status_code == 409
    post(admin, {"kind": "observe", "run": run}, 409)


def test_only_one_observer_and_idempotent_status(admin, run):
    other = post(admin, online())["run"]
    post(admin, {"kind": "observe", "run": run})
    with pytest.raises(IntegrityError), transaction.atomic():
        Research.objects.filter(pk=other).update(active=True)
    post(admin, {"kind": "observe", "run": other})
    assert Research.objects.get(active=True).pk == other
    post(admin, {"kind": "disable", "run": run}, 409)
    post(admin, {"kind": "disable", "run": other})
    assert not Research.objects.filter(active=True).exists()
    assert Trail.objects.filter(verb="observe_model").count() == 2
    assert Trail.objects.filter(verb="disable_model").count() == 1


def sample(**changes):
    return {
        "eid": str(uuid4()),
        "sid": str(uuid4()),
        "subject": str(uuid4()),
        "op": "login",
        "at": timezone.now().isoformat(),
        "device": "desktop",
        "os": "Windows",
        "browser": "Edge",
        "network": "1" * 32,
        "ip": "2" * 32,
        "region": None,
        "version": 1,
        "group": "",
        "valid": True,
        "simulated": False,
        "failures": 0,
        **changes,
    }


def test_comparison_can_never_override_access(admin, run):
    site = "office"
    policy = collector.current(site).rules
    start = sample()
    at = wire.parse_event(start)
    before = collector.classify(site, start, at)
    post(admin, {"kind": "observe", "run": run})
    after = collector.classify(site, start, at)
    assert after.pop("comparison")["status"] == "ok"
    assert after == before and collector.recommend(start, after, policy) == "allow"
    for extra in ({"valid": False}, {"op": "logout"}, {"op": "password"}):
        assert "comparison" not in collector.classify(site, {**start, **extra}, at)
    research.frozen.cache_clear()
    Research.objects.update(artifact={})
    after = collector.classify(site, start, at)
    assert after.pop("comparison") == {"run": run, "status": "unavailable"}
    assert before == after
    assert collector.recommend(start, after, policy) == "allow"
    assert collector.recommend(start, {**after, "score": 100}, rules.defaults("office")) == "deny"


def test_current_session_does_not_displace_finished_history(admin, run, monkeypatch):
    post(admin, {"kind": "observe", "run": run})
    data = sample(op="read")
    now = wire.parse_event(data)
    other = str(uuid4())
    rows = []

    def add(source, offset, site="shop"):
        at = now - offset
        event = {**source, "eid": str(uuid4()), "at": at.isoformat()}
        rows.append(
            Event(
                site=site,
                at=at,
                eid=event["eid"],
                subject=event["subject"],
                sid=event["sid"],
                op=event["op"],
                observation=event,
                evaluation={},
                decision="allow",
                trusted=True,
                rule=1,
            )
        )

    add({**data, "sid": other, "op": "login"}, timedelta(days=2))
    add({**data, "sid": str(uuid4())}, timedelta(days=31))
    add({**data, "sid": str(uuid4())}, timedelta(seconds=-5))
    add({**data, "sid": other}, timedelta(minutes=3), "office")
    add({**data, "op": "login"}, timedelta(minutes=2))
    for sec in range(1, 63):
        add(data, timedelta(seconds=sec))
    Event.objects.bulk_create(rows)

    def evaluate(model, event, history, previous):
        assert len(history) == 1 and history[0]["sid"] == other
        assert previous["sid"] == data["sid"] and previous["entry"]["op"] == "login"
        return {"alert": True, "score": 100}

    monkeypatch.setattr(research.lab, "predict", evaluate)
    scored = collector.classify("shop", data, now)
    assert scored["score"] == 0 and scored["comparison"]["alert"]


def test_independent_gate_is_strict():
    result = {
        "protocol": 2,
        "recounted": True,
        "selected": {"eligible": True},
        "admission": {"passed": True},
    }
    assert research.independent_pass(result)
    for extra in (
        {"protocol": 1},
        {"recounted": False},
        {"selected": {}},
        {"admission": {"passed": 1}},
    ):
        assert not research.independent_pass({**result, **extra})
