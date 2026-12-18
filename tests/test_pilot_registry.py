import hashlib
import json
import secrets
import time
from datetime import timedelta
from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from sentinel import collector, pilot, rules, wire
from sentinel.models import (
    Event,
    PilotEnrollment,
    PilotInvitation,
    PilotLabel,
    PilotRemoval,
    Research,
    Setting,
    Termination,
    Trail,
)
from sentinel.pilot import participant, registry

pytestmark = pytest.mark.django_db


def uid():
    return str(uuid4())


@pytest.fixture(autouse=True)
def config(settings):
    settings.PILOT_OPEN = True
    settings.PILOT_END = int(time.time()) + 3600
    settings.CONTACT = "study@example.test"
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def browser():
    return Client(
        HTTP_HOST=settings.ORIGINS["console"].split("//")[1],
        enforce_csrf_checks=True,
    )


def post(client, route="pilot", status=200, **body):
    token = client.get("/api/state").json()["csrf"]
    response = client.post(
        "/api/" + route,
        {"id": uid(), **body},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == status
    return response.json()


@pytest.fixture
def owner():
    admin = browser()
    post(admin, "register", username="primary", password=secrets.token_urlsafe(24))
    return admin


@pytest.fixture
def model():
    artifact = {"transport_fixture": True}
    digest = hashlib.sha256(wire.encode(artifact)).hexdigest()
    result = {"protocol": 2, "seed": 8601, "recounted": True, "model_sha256": digest}
    return Research.objects.create(
        seed=8601, active=True, model_digest=digest, artifact=artifact, result=result
    )


def submit(site, kind, status=200, *, path="pilot", nonce=None, **values):
    message = {**values, "kind": kind, "nonce": nonce or uid()} if path == "pilot" else values
    body = wire.encode(message)
    key = settings.SITE_KEYS[site]
    headers = wire.headers(key, site, path, body)
    rsp = browser().post(
        "/v1/" + path, data=body, content_type=headers.pop("Content-Type"), headers=headers
    )
    assert rsp.status_code == status
    if status == 200:
        assert rsp["X-ABM-Signature"] == wire.sign(
            key, site, path, headers["X-ABM-Time"], rsp.content, headers["X-ABM-Signature"]
        )
    return rsp.json()


def activation(code, subject=None):
    return {
        "subject": subject or uid(),
        "token": participant.token(code),
        "version": "1",
        "end": settings.PILOT_END,
    }


@pytest.fixture
def joined(owner, model):
    issue = post(owner, kind="invite")
    result = {}
    for site in ("shop", "office"):
        use = activation(issue["code"])
        result[site] = submit(site, "claim", **use)
    return issue, result


def test_owner_only_csrf_expiry_and_model_gate(owner, settings, model):
    assert (
        browser()
        .post("/api/pilot", {"kind": "invite"}, content_type="application/json")
        .status_code
        == 403
    )
    post(browser(), kind="invite", status=403)
    login = {"username": "operator", "password": secrets.token_urlsafe(24)}
    post(owner, "operator", kind="add", sites=["shop"], **login)
    limited = browser()
    post(limited, "login", **login)
    post(limited, kind="invite", status=403)
    settings.PILOT_OPEN = False
    post(owner, kind="invite", status=409)
    settings.PILOT_OPEN = True
    settings.PILOT_END = int(time.time()) - 1
    post(owner, kind="invite", status=409)
    settings.PILOT_END = int(time.time()) + 600
    for changes in (
        {"active": False},
        {"seed": 1},
        {"model_digest": "0" * 64},
        {"result": {**model.result, "recounted": False}},
        {"artifact": {"changed": True}},
    ):
        Research.objects.filter(pk=model.pk).update(**changes)
        assert not owner.get("/api/pilot").json()["canInvite"]
        post(owner, kind="invite", status=409)
        model.save()
    assert not PilotInvitation.objects.exists()
    assert owner.get("/api/pilot").json()["canInvite"]


def test_one_code_two_distinct_bindings_no_replay_or_plaintext(owner, model):
    invitation_id = uid()
    first = post(owner, kind="invite", id=invitation_id)
    post(owner, kind="invite", id=invitation_id, status=409)
    item = PilotInvitation.objects.get()
    assert first["code"] not in json.dumps(list(PilotInvitation.objects.values()), default=str)
    assert first["code"] not in owner.get("/api/pilot").content.decode()
    assert "group" not in owner.get("/api/pilot").content.decode()
    assert not browser().get("/api/pilot").json()["invitations"]
    assert item.research_id == model.pk and not item.public and item.group in ("A", "B")
    assert item.expires.timestamp() <= settings.PILOT_END
    assert not pilot.compatible("1" * 64)
    assert pilot.compatible(model.model_digest)
    use = activation(first["code"])
    nonce = uid()
    response = submit("shop", "claim", nonce=nonce, **use)
    submit("shop", "claim", nonce=nonce, status=400, **use)
    assert submit("shop", "claim", **use) == response
    assert submit("shop", "claim", **activation(first["code"])) == {"accepted": False}
    assert owner.get("/api/pilot").json()["invitations"][0]["status"] == "started"
    assert pilot.model_for("shop", use["subject"]) == model.pk
    assert pilot.model_for("office", use["subject"]) == 0
    submit("office", "claim", status=400, **use)
    other = submit("office", "claim", **activation(first["code"]))
    assert other["group"] == response["group"] and other["subject"] != response["subject"]
    assert PilotEnrollment.objects.count() == 2
    assert owner.get("/api/pilot").json()["invitations"][0]["status"] == "used"
    later = post(owner, kind="invite")
    PilotInvitation.objects.filter(pk=later["id"]).update(
        expires=timezone.now() - timedelta(seconds=1)
    )
    assert submit("office", "claim", **activation(later["code"])) == {"accepted": False}


def sample(binding, **changes):
    return {
        "eid": uid(),
        "sid": uid(),
        "subject": binding["subject"],
        "at": timezone.now().isoformat(),
        "op": "read",
        "device": "desktop",
        "os": "Windows",
        "browser": "Edge",
        "ip": "e" * 32,
        "network": "f" * 32,
        "region": None,
        "simulated": False,
        "failures": 0,
        "group": binding["group"],
        "version": 1,
        "valid": True,
        **changes,
    }


def test_group_and_source_are_bound_to_actual_enrollment(joined, settings):
    _, members = joined
    binding = members["shop"]
    event = sample(binding)
    for changes in (
        {"group": ""},
        {"group": "B" if binding["group"] == "A" else "A"},
        {"simulated": True},
        {"subject": uid()},
        {"at": (timezone.now() - timedelta(minutes=5)).isoformat()},
    ):
        with pytest.raises(ValueError):
            collector.ingest("shop", {**event, **changes}, True)
    with pytest.raises(ValueError):
        collector.ingest("office", event, True)
    settings.PUBLIC = True
    assert collector.recommend({**event, "op": "login"}, {}, rules.defaults("shop")) == "challenge"
    assert collector.recommend(event, {}, rules.defaults("shop")) == "allow"
    with pytest.raises(ValueError):
        collector.ingest("shop", event, True)
    settings.PUBLIC = False
    obj = collector.ingest("shop", event, True)
    annotation = {
        "subject": event["subject"],
        "eid": event["eid"],
        "label": "unknown",
        "source": "ordinary",
        "revision": 2,
    }
    submit("office", "label", status=400, **annotation)
    submit("shop", "label", status=400, **{**annotation, "source": "free text"})
    submit("shop", "label", **annotation)
    submit("shop", "label", **annotation)
    submit("shop", "label", **{**annotation, "label": "regular", "source": "task", "revision": 1})
    submit("shop", "label", **{**annotation, "source": "task"}, status=400)
    submit(
        "shop",
        "label",
        path="label",
        status=400,
        subject=event["subject"],
        eid=event["eid"],
        label="regular",
    )
    submit("shop", "forget", path="forget", status=400, subject=event["subject"])
    obj.refresh_from_db()
    assert obj.label == "unknown" and not obj.trusted
    assert obj.pilot_label.source == "ordinary" and obj.pilot_label.revision == 2


def test_owner_revoke_and_late_report_cannot_restore_history(joined, owner):
    invitation, members = joined
    for site, binding in members.items():
        event = sample(binding)
        collector.ingest(site, event, True)
        submit(
            site,
            "label",
            eid=event["eid"],
            subject=binding["subject"],
            source="task",
            label="regular",
            revision=1,
        )
        Termination.objects.create(site=site, sid=event["sid"])
        Trail.objects.create(site=site, verb="review", actor="owner", ref=event["eid"])
        Setting.objects.create(
            name="peer:" + site,
            data={"count": 1, "sessions": [{"subject": binding["subject"], "sid": event["sid"]}]},
        )
    assert post(owner, kind="revoke", invitation=invitation["id"])["pending"]
    for table in (PilotEnrollment, PilotInvitation, Event, PilotLabel, Termination):
        assert not table.objects.exists()
    assert not Trail.objects.filter(verb="review").exists()
    assert PilotRemoval.objects.count() == 2
    for site, binding in members.items():
        assert submit(site, "poll")["remove"] == [binding["subject"]]
        assert Setting.objects.get(pk="peer:" + site).data == {"count": 0, "sessions": []}
        assert registry.filter_sessions(site, [{"subject": binding["subject"]}], 1) == ([], 0)
        submit(site, "withdraw", subject=binding["subject"])
        submit(site, "withdraw", subject=binding["subject"])
        assert submit(site, "poll")["remove"] == []
        with pytest.raises(ValueError):
            collector.ingest(site, sample(binding), True)
    assert not PilotRemoval.objects.exists()


def test_remote_withdrawal_and_independent_retention_cleanup(joined):
    _, members = joined
    response = submit("shop", "withdraw", subject=members["shop"]["subject"])
    assert response["received"] and response["pending"]
    assert submit("office", "poll")["remove"] == [members["office"]["subject"]]
    assert not PilotEnrollment.objects.exists()
    assert not PilotInvitation.objects.exists()
    pilot.cleanup(timezone.now() + timedelta(days=31))
    assert not PilotRemoval.objects.exists()
    assert not Setting.objects.filter(name__startswith="pilot:nonce:").exists()


def test_unclaimed_and_enrolled_records_expire_together(joined, owner):
    post(owner, kind="invite")
    pilot.cleanup(timezone.now() + timedelta(days=31))
    assert not PilotInvitation.objects.exists()
    assert not PilotEnrollment.objects.exists()
    assert User.objects.count() == 1
