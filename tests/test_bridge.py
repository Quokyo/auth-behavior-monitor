import time
from uuid import uuid4

import pytest
from django.test import RequestFactory

from sentinel import bridge, rules
from sentinel.models import Delivery, Setting, Trail

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def setup(settings):
    settings.ROLE = "shop"


def sample(op="login"):
    return bridge.decide(
        bridge.fingerprint(RequestFactory().get("/"), "home"), uuid4(), uuid4(), op
    )


def config(kind, data):
    return {"version": 2, "rules": rules.defaults("shop"), "stop": []}


def test_offline_expired_invalid_and_logout(monkeypatch):
    assert sample()["actual"] == "deny" and sample("logout")["actual"] == "allow"
    monkeypatch.setattr(bridge, "call", config)
    bridge.refresh()
    monkeypatch.setattr(bridge, "call", lambda *_: {"action": "allow"})
    assert sample("password")["actual"] == "challenge"
    assert sample()["actual"] == "allow" and sample()["fallback"]
    with pytest.raises(bridge.Unavailable):
        bridge.refresh()
    assert bridge.cached()["version"] == 2
    later = time.time() + bridge.CACHE_SECONDS + 3
    with monkeypatch.context() as m:
        m.setattr(time, "time", lambda: later)
        assert not bridge.cached() and sample("read")["actual"] == "deny"
    Setting.objects.filter(name="policy").update(data={"signed": "damaged"})
    assert not bridge.cached()


def test_version_and_invalid_score(monkeypatch):
    monkeypatch.setattr(bridge, "call", config)
    bridge.refresh()
    monkeypatch.setattr(bridge, "call", lambda *_: {**config(1, 2), "version": 1})
    with pytest.raises(bridge.Unavailable):
        bridge.refresh()
    monkeypatch.setattr(
        bridge,
        "call",
        lambda k, d: {"action": "allow", "version": 2, "eid": d["event"]["eid"], "score": None},
    )
    assert sample("address")["actual"] == "challenge"


def test_replay_is_telemetry_only(monkeypatch):
    monkeypatch.setattr(bridge, "call", config)
    bridge.refresh()

    def offline(*_):
        raise bridge.Unavailable

    monkeypatch.setattr(bridge, "call", offline)
    ticket = sample("order")
    bridge.finish(ticket, "waiting")
    bridge.drain()
    assert Delivery.objects.get().attempts == 1
    assert Trail.objects.count() == 1
    bridge.finish(ticket, "verified")
    kinds = []

    def receive(kind, data):
        kinds.append(kind)
        return {"received": True}

    monkeypatch.setattr(bridge, "call", receive)
    Delivery.objects.update(retry=bridge.timezone.now())
    bridge.drain()
    assert kinds == ["report", "report"] and not Delivery.objects.exists()
    assert Trail.objects.count() == 2


def test_minimization(settings):
    r = RequestFactory().get(
        "/", HTTP_USER_AGENT="Mozilla/5.0 (Windows) Firefox/90.0", REMOTE_ADDR="192.0.2.8"
    )
    a = bridge.fingerprint(r)
    assert a["region"] is None and a["os"] == "Windows"
    assert "192.0.2.8" not in str(a) and "Mozilla" not in str(a)
    assert bridge.fingerprint(r, "roaming")["simulated"]
    settings.PUBLIC = True
    assert bridge.fingerprint(r, "roaming") == a
    settings.SECRET_KEY = "a-different-site"
    assert bridge.fingerprint(r)["ip"] != a["ip"]


def test_overflow_is_visible_and_withdrawal_is_priority(monkeypatch):
    monkeypatch.setattr(bridge, "MAX_QUEUE", 1)
    t = sample()
    bridge.finish(t, "denied")
    bridge.finish(sample(), "denied")
    assert Delivery.objects.count() == 1 and bridge.read("lost", 0) == 1
    s = t["event"]["subject"]
    bridge.enqueue("forget", {"subject": s}, s)
    assert Delivery.objects.get().data["kind"] == "forget"


@pytest.mark.parametrize(("public", "assess"), [(True, 1.5), (False, 3.0)])
def test_budget_for_local_evaluation_only(settings, public, assess):
    settings.PUBLIC = public
    assert bridge.deadline("assess") == assess
    for kind in ("report", "forget", "label", "sync"):
        assert bridge.deadline(kind) == 1.5
