import json
import secrets
import time
from datetime import timedelta
from uuid import uuid4

import pyotp
import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.test import Client
from django.utils import timezone

from sentinel import bridge, identity, pilot, rules
from sentinel.models import (
    Access,
    Delivery,
    Document,
    Intent,
    PilotEntry,
    PilotRemoval,
    Profile,
    Purchase,
    Rate,
    Setting,
    Trail,
)
from sentinel.pilot import participant
from sentinel.pilot.lifecycle import GATE

pytestmark = pytest.mark.django_db


def uid():
    return str(uuid4())


def browser():
    return Client(
        HTTP_HOST=settings.ORIGINS[settings.ROLE].split("//")[1],
        enforce_csrf_checks=True,
    )


def post(client, route="pilot", status=200, **values):
    token = client.get("/api/state").json()["csrf"]
    response = client.post(
        "/api/" + route,
        {"id": uid(), **values},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == status
    return response.json()


def credentials():
    return {"username": "trial-" + secrets.token_hex(4), "password": secrets.token_urlsafe(24)}


def join():
    return {
        "kind": "join",
        "code": secrets.token_urlsafe(24),
        "version": "1",
        "consent": True,
        **credentials(),
    }


def login_fields(data):
    return {"username": data["username"], "password": data["password"]}


class Console:
    """Only transport is replaced. Auth, policy cache, CSRF, OTP and DB are real."""

    def __init__(self):
        self.open = True
        self.offline = False
        self.invalid = False
        self.remove = []
        self.calls = []
        self.policy = rules.defaults(settings.ROLE)

    def __call__(self, kind, data, timeout=None):
        self.calls.append((kind, data))
        if self.offline:
            raise bridge.Unavailable
        if kind == "sync":
            return {"version": 1, "rules": self.policy, "stop": []}
        if kind == "assess":
            event = data["event"]
            return {
                "eid": event["eid"],
                "action": "allow" if event["valid"] else "deny",
                "score": 17,
                "version": event["version"],
            }
        if kind == "report":
            return {"received": True}
        assert kind == "pilot"
        if data["kind"] == "poll":
            return {"open": self.open, "end": settings.PILOT_END, "remove": self.remove}
        if data["kind"] == "claim":
            if self.invalid:
                return {"accepted": False}
            return {
                "subject": data["subject"],
                "group": "A",
                "end": settings.PILOT_END,
                "retire": int(time.time()) + 29 * 86400,
                "version": "1",
            }
        if data["kind"] == "withdraw":
            return {"received": True, "pending": False}
        assert data["kind"] == "label"
        return {"received": True}


@pytest.fixture
def console(settings, monkeypatch):
    settings.ROLE = "shop"
    settings.PILOT_OPEN = True
    settings.PILOT_END = int(time.time()) + 3600
    settings.CONTACT = "study@example.test"
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    service = Console()
    monkeypatch.setattr(bridge, "call", service)
    bridge.refresh()
    return service


def test_rejected_unconfirmed_or_offline_join_cannot_leave_an_account(console, settings):
    client = browser()
    data = join()
    assert client.post("/api/pilot", data, content_type="application/json").status_code == 403
    for changes, status in (
        ({"consent": False}, 403),
        ({"consent": 1}, 403),
        ({"version": "old"}, 403),
        ({"group": "B"}, 400),
        ({"code": "invalid"}, 400),
        ({"password": "short"}, 400),
    ):
        post(client, status=status, **{**data, **changes})
    settings.PILOT_OPEN = False
    post(client, status=403, **data)
    settings.PILOT_OPEN = True
    assert not any(d.get("kind") == "claim" for _, d in console.calls)
    console.invalid = True
    post(client, status=409, **data)
    console.invalid = False
    console.offline = True
    post(client, status=503, **data)
    assert not User.objects.exists() and not Profile.objects.exists()
    assert not Access.objects.exists() and not Intent.objects.exists()
    sent = console.calls[-1][1]
    assert set(sent) == {"kind", "nonce", "token", "subject", "version", "end"}
    assert sent["token"] == participant.token(data["code"])
    console.offline = False
    assert not post(client, **data)["open"]
    retry = console.calls[-1][1]
    assert retry["nonce"] != sent["nonce"] and retry["subject"] == sent["subject"]
    assert str(Profile.objects.get().subject) == retry["subject"]
    assert not client.get("/api/state").json()["user"]
    for field in ("username", "password", "code"):
        assert data[field] not in json.dumps(console.calls)
        assert data[field] not in str(list(Profile.objects.values()))


def test_public_enrollment_and_login_always_require_fresh_otp(console, settings):
    settings.PUBLIC = True
    client, data = browser(), join()
    post(client, status=403, **data)
    post(client, "register", status=403, **login_fields(data))
    secret = post(client, "enroll", username=data["username"])["secret"]
    assert data["username"] not in str(client.session["enroll"])
    assert secret not in str(client.session["enroll"])
    otp = pyotp.TOTP(secret)
    enrollment_code = otp.now()
    post(client, status=400, **{**data, "username": "other", "otp": enrollment_code})
    assert not User.objects.exists()
    post(client, **data, otp=enrollment_code)
    profile = Profile.objects.get()
    assert profile.otp and profile.otp != secret
    assert secret not in json.dumps(console.calls)
    assert "enroll" not in client.session
    login = {"id": uid(), **login_fields(data)}
    # Even a signed but inconsistent online allow cannot weaken authentication.
    ask = post(client, "login", **login)
    assert ask["challenge"] and "fallback" not in ask
    assert post(client, "login", otp=enrollment_code, **login)["challenge"]
    assert not Access.objects.exists()
    result = post(client, "login", otp=otp.at((profile.last_step + 1) * 30), **login)
    assert not {"challenge", "decision", "fallback", "group"} & set(result)
    assert Access.objects.count() == 1
    assert PilotEntry.objects.count() == 1
    assert Intent.objects.get().ticket["actual"] == "challenge"


@pytest.mark.parametrize("group", ["A", "B"])
@pytest.mark.parametrize("reserve", ["allow", "notice", "challenge", "deny"])
def test_public_reserve_is_at_least_a_challenge_for_both_arms(console, settings, group, reserve):
    settings.PUBLIC = True
    console.policy["matrix"]["login"][-1] = reserve
    Setting.objects.filter(pk="policy").delete()
    bridge.refresh()
    console.offline = True

    def decide(group, valid=True):
        return bridge.decide({}, uid(), uid(), "login", group=group, valid=valid)

    ticket = decide(group)
    assert ticket["fallback"]
    assert ticket["actual"] == ("deny" if reserve == "deny" else "challenge")
    assert decide(group, False)["actual"] == "deny"
    assert decide("")["actual"] == reserve
    Setting.objects.filter(pk="policy").delete()
    assert decide(group)["actual"] == "deny"


@pytest.mark.parametrize("cause", ["remote", "local", "expired", "stale", "missing"])
def test_closed_study_ends_session_and_stops_events_but_permits_withdrawal(
    console, settings, cause
):
    client, data = browser(), join()
    post(client, **data)
    post(client, "login", **login_fields(data))
    if cause == "remote":
        console.open = False
        bridge.refresh()
    elif cause == "local":
        settings.PILOT_OPEN = False
    elif cause == "expired":
        settings.PILOT_END = int(time.time()) - 1
    elif cause == "stale":
        console.offline = True
        Setting.objects.filter(pk=GATE).update(updated=timezone.now() - timedelta(seconds=31))
    else:
        Setting.objects.filter(pk=GATE).delete()
    assert client.get("/api/account").status_code == 401
    assert Access.objects.get().revoked is not None
    post(client, "login", status=403, **login_fields(data))
    post(client, "login", status=401, username=data["username"], password="wrong")
    assert PilotEntry.objects.count() == 1 and Delivery.objects.count() == 1
    post(client, status=400, kind="withdraw", confirm=False, **login_fields(data))
    post(
        client,
        status=403,
        kind="withdraw",
        confirm=True,
        username=data["username"],
        password="wrong",
    )
    assert User.objects.count() == 1
    post(client, kind="withdraw", confirm=True, **login_fields(data))
    assert not User.objects.exists() and not Delivery.objects.exists()


def test_public_withdrawal_after_closure_requires_new_otp_without_anonymous_events(
    console, settings
):
    settings.PUBLIC = True
    client, data = browser(), join()
    otp = pyotp.TOTP(post(client, "enroll", username=data["username"])["secret"])
    code = otp.now()
    post(client, **data, otp=code)
    next_code = otp.at((Profile.objects.get().last_step + 1) * 30)
    settings.PILOT_OPEN = False
    post(client, "enroll", status=403, username=data["username"])
    post(client, "login", status=401, **credentials())
    assert not Delivery.objects.exists()
    fields = {"kind": "withdraw", "confirm": True, **login_fields(data)}
    post(client, status=403, **fields)
    post(client, status=403, **fields, otp=code)
    post(client, **fields, otp=next_code)
    assert not User.objects.exists() and not Profile.objects.exists()


def test_blind_history_and_revised_labels_only_for_self(console):
    first, second = browser(), browser()
    for client in (first, second):
        data = join()
        post(client, "scenario", name="travel")
        post(client, **data)
        assert not client.get("/api/state").json()["scenario"]
        post(client, "login", **login_fields(data))
        post(client, "scenario", status=403, name="roaming")
        post(client, "resource", kind="history")
        assert client.get("/api/account").json()["recent"] == []
    listing = first.get("/api/pilot").json()
    assert listing["active"] and not listing["owner"] and "group" not in listing
    assert {row["op"] for row in listing["events"]} == {"login", "read"}
    assert all(set(row) == {"op", "at", "eid", "label", "source"} for row in listing["events"])
    assert not any(d["event"]["simulated"] for k, d in console.calls if k == "assess")
    event = listing["events"][0]["eid"]
    label = {"kind": "label", "eid": event, "label": "regular", "source": "task"}
    post(second, status=404, **label)
    post(first, status=400, **{**label, "label": "free text"})
    post(first, status=400, **{**label, "source": "notes"})
    console.offline = True
    assert post(first, **label)["pending"]
    assert post(first, **label)["pending"]
    assert PilotEntry.objects.get(pk=event).revision == 1
    post(first, **{**label, "label": "unknown", "source": "ordinary"})
    assert first.get("/api/pilot").json()["pending"] == 1
    console.offline = False
    PilotEntry.objects.filter(pk=event).update(retry=timezone.now())
    participant.deliver()
    sent = console.calls[-1][1]
    assert sent["revision"] == 2 and sent["label"] == "unknown" and sent["source"] == "ordinary"
    assert not PilotEntry.objects.filter(pending=True).exists()


def test_offline_withdrawal_erases_all_related_data_and_survives_queue_pressure(
    console, monkeypatch
):
    client, other, data = browser(), browser(), join()
    post(client, **data)
    post(client, "login", **login_fields(data))
    post(other, "login", **login_fields(data))
    registration = browser()
    post(registration, "enroll", username=data["username"])
    user = User.objects.get()
    subject = user.identity.subject
    sid = str(Access.objects.first().sid)
    independent = identity.create("independent", secrets.token_urlsafe(24))
    Purchase.objects.create(buyer=user, items=[], location="central", total=1)
    Document.objects.create(author=user, title="Example", body="Sample")
    Document.objects.create(author=independent, title="Keep", body="Unrelated")
    identity.throttle("password:" + str(user.pk), 10)
    bridge.put("stop:" + sid, {})
    bridge.put("closed", [sid])
    console.offline = True
    monkeypatch.setattr(bridge, "MAX_QUEUE", 0)
    assert post(client, kind="withdraw", confirm=True)["pending"]
    assert PilotRemoval.objects.get().subject == subject
    assert User.objects.get() == independent and Profile.objects.count() == 1
    assert Document.objects.get().author == independent
    for table in (Purchase, Intent, Delivery, Access, PilotEntry, Trail):
        assert not table.objects.exists()
    assert not Rate.objects.filter(
        token=bridge.digest("frequency", "password:" + str(user.pk))
    ).exists()
    assert not Setting.objects.filter(name="stop:" + sid).exists()
    assert not Setting.objects.get(pk="closed").data
    assert not any(
        "_auth_user_id" in row.get_decoded() or "enroll" in row.get_decoded()
        for row in Session.objects.all()
    )
    assert other.get("/api/account").status_code == 401
    # A cached consent code and alias cannot resurrect a pending removal.
    console.offline = False
    post(client, status=409, **data)
    assert User.objects.count() == 1
    PilotRemoval.objects.all().update(retry=timezone.now())
    bridge.drain()
    assert console.calls[-1][1]["kind"] == "withdraw"
    assert not PilotRemoval.objects.exists()


def test_console_revocation_and_retention_are_independent_of_site_policy(console):
    client, data = browser(), join()
    post(client, **data)
    post(client, "login", **login_fields(data))
    old = Profile.objects.get()
    console.remove = [str(old.subject)]
    bridge.refresh()
    assert not Profile.objects.exists()
    assert PilotRemoval.objects.count() == 1
    assert client.get("/api/account").status_code == 401
    participant.deliver()
    assert not PilotRemoval.objects.exists()
    # A late receipt from another worker must not reconstruct the erased history.
    bridge.finish({"event": {"group": old.group, "subject": str(old.subject)}}, "ok")
    assert not PilotEntry.objects.exists() and not Trail.objects.exists()
    console.remove = []
    data = join()
    post(client, **data)
    console.offline = True
    pilot.cleanup(timezone.now() + timedelta(days=31))
    assert not User.objects.exists() and not Profile.objects.exists()


def test_ordinary_accounts_work_while_the_pilot_is_closed(console, settings):
    settings.ROLE = "office"
    bridge.refresh()
    client, data = browser(), join()
    post(client, **data)
    assert Profile.objects.get().extra["role"] == "member"
    settings.PILOT_OPEN = False
    ordinary = credentials()
    post(client, "register", **ordinary)
    result = post(client, "login", **ordinary)
    assert result["decision"] == "allow"
    assert client.get("/api/state").json()["user"]["role"] == "editor"
    post(client, status=403, kind="withdraw", confirm=True)
    assert User.objects.count() == 2
