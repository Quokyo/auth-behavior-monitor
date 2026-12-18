import time
from datetime import timedelta
from uuid import uuid4

import pytest
from django.conf import settings
from django.test import Client
from django.utils import timezone

from sentinel import wire
from sentinel.models import Event, Termination

pytestmark = pytest.mark.django_db


def sample(**changes):
    return {
        "eid": str(uuid4()),
        "subject": str(uuid4()),
        "sid": str(uuid4()),
        "at": timezone.now().isoformat(),
        "device": "desktop",
        "os": "Windows",
        "browser": "Edge",
        "ip": "2" * 32,
        "network": "3" * 32,
        "region": None,
        "op": "login",
        "simulated": False,
        "failures": 0,
        "valid": True,
        "version": 1,
        "group": "",
        **changes,
    }


def submit(kind, data, site="shop", expect=200, **changes):
    key = settings.SITE_KEYS[site]
    payload = wire.encode(data)
    headers = wire.headers(key, site, kind, payload)
    headers.update(changes)
    client = Client(enforce_csrf_checks=True, HTTP_HOST=settings.ORIGINS["console"].split("//")[1])
    response = client.post(
        "/v1/" + kind, data=payload, content_type=headers.pop("Content-Type"), headers=headers
    )
    assert response.status_code == expect, response.content[:200]
    if expect == 200:
        assert response["X-ABM-Signature"] == wire.sign(
            key, site, kind, headers["X-ABM-Time"], response.content, headers["X-ABM-Signature"]
        )
    return response.json()


def sync(site="shop", **changes):
    return submit("sync", {"version": 0, "closed": [], "queue": 0, "lost": 0, **changes}, site)


def test_signatures_conflicts_and_scope():
    e = sample()
    submit("assess", {"event": e}, expect=400)
    assert sync()["version"] == 1
    submit("assess", {"event": e}, expect=403, **{"X-ABM-Site": "office"})
    submit("assess", {"event": e}, expect=403, **{"X-ABM-Time": str(int(time.time()) - 120)})
    submit("assess", {"event": e}, expect=403, **{"X-ABM-Signature": "0" * 64})
    for change in (
        {"password": "x"},
        {"ip": "192.0.2.1"},
        {"os": "Windows 10 home"},
        {"failures": True},
        {"region": "home"},
    ):
        submit("assess", {"event": dict(e, **change)}, expect=400)
    assert not Event.objects.exists()
    reply = submit("assess", {"event": e})
    assert reply == submit("assess", {"event": e})
    assert reply["action"] == "allow"
    submit("assess", {"event": dict(e, op="password")}, expect=400)
    assert Event.objects.count() == 1
    assert Event.objects.get().evaluation["region_missing"]
    receipt = {"event": e, "actual": "allow", "outcome": "ok", "fallback": False}
    submit("report", receipt)
    submit("report", receipt)
    submit("report", {**receipt, "outcome": "denied"}, expect=400)
    assert Event.objects.filter(trusted=True).count() == 1
    sync("office")
    submit("assess", {"event": e}, "office")
    assert Event.objects.get(site="office").evaluation["support"] == 0


def test_receipts_and_recovery():
    sync()
    e = sample()
    submit("assess", {"event": e})
    submit("report", {"event": e, "actual": "allow", "outcome": "ok", "fallback": False})
    second = sample(
        subject=e["subject"], sid=e["sid"], os="iOS", device="phone", network="c" * 32, op="read"
    )
    assert submit("assess", {"event": second})["action"] == "notice"
    obj = Event.objects.get(eid=second["eid"])
    assert obj.evaluation["features"]["handoff"]
    # The server computed a recommendation but the response did not reach the caller.
    submit("report", {"event": second, "actual": "allow", "outcome": "ok", "fallback": True})
    obj.refresh_from_db()
    assert obj.decision == "notice" and obj.actual == "allow" and obj.fallback and not obj.trusted
    later = sample(subject=e["subject"], at=(timezone.now() - timedelta(days=1)).isoformat())
    submit("report", {"event": later, "actual": "deny", "outcome": "denied", "fallback": True})
    assert Event.objects.get(eid=later["eid"]).evaluation["score"] is None
    submit("assess", {"event": later}, expect=400)
    submit("label", {"subject": e["subject"], "eid": e["eid"], "label": "unknown"})
    assert not Event.objects.get(eid=e["eid"]).trusted
    submit("forget", {"subject": e["subject"]})
    assert not Event.objects.exists()
    submit(
        "report",
        {"event": later, "actual": "deny", "outcome": "denied", "fallback": True},
        expect=400,
    )


def test_stop_persists_until_ack_and_reject_failed_login():
    sync("office")
    e = sample(valid=False)
    assert submit("assess", {"event": e}, "office")["action"] == "deny"
    t = Termination.objects.create(site="office", sid=e["sid"])
    assert sync("office")["stop"] == sync("office")["stop"] == [e["sid"]]
    assert sync()["stop"] == []
    assert sync("office", closed=[e["sid"]])["stop"] == []
    t.refresh_from_db()
    assert t.confirmed
    assert (
        submit("assess", {"event": sample(sid=e["sid"], op="read")}, "office")["action"] == "deny"
    )
    assert (
        submit("assess", {"event": sample(sid=e["sid"], op="logout")}, "office")["action"]
        == "allow"
    )


def test_reject_duplicate_keys():
    with pytest.raises(ValueError):
        wire.decode(b'{"op":"a","op":"b"}')
