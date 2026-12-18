"""Artificial participants only, inside pytest's transient database."""

import json
import secrets
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from sentinel.identity import Problem
from sentinel.models import (
    Event,
    PilotEnrollment,
    PilotInvitation,
    PilotLabel,
    Research,
    Setting,
)
from sentinel.pilot_stats import Sample, overview, primary

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(settings):
    settings.ROLE = "console"
    user = SimpleNamespace(is_staff=True, is_superuser=True, is_active=True)
    return SimpleNamespace(access=True, user=user)


@pytest.fixture
def model():
    digest = uuid4().hex + uuid4().hex
    return Research.objects.create(
        seed=8601,
        model_digest=digest,
        result={
            "protocol": 2,
            "seed": 8601,
            "recounted": True,
            "model_sha256": digest,
            "selected": {"thresholds": {"login": 15, "read": 70}, "eligible": False},
        },
    )


@pytest.fixture
def now():
    return timezone.now().replace(microsecond=0)


def signup(model, arm, now, *, site="shop", public=True, end=None, until=None):
    invitation = PilotInvitation.objects.create(
        group=arm,
        research=model,
        public=public,
        digest=uuid4().hex + uuid4().hex,
        expires=now - timedelta(hours=4),
        study_end=int((end or now + timedelta(hours=12)).timestamp()),
        retire_at=until or now + timedelta(days=28),
    )
    return enroll(invitation, now, site)


def enroll(invitation, now, site):
    return PilotEnrollment.objects.create(
        invitation=invitation,
        site=site,
        subject=uuid4(),
        version="1",
        confirmed_at=now - timedelta(days=2),
    )


def action(
    member,
    *,
    op="login",
    at=None,
    support=1,
    alert=False,
    source="ordinary",
    label="regular",
    observation=None,
    evaluation=None,
    score=None,
    **overrides,
):
    pinned = member.invitation.research
    threshold = pinned.result["selected"]["thresholds"].get(op, 15)
    score = {
        "status": "ok",
        "digest": pinned.model_digest[:12],
        "run": pinned.pk,
        "alert": alert,
        "threshold": threshold,
        "raw": threshold if alert else threshold - 1,
        **(score or {}),
    }
    assigned = member.invitation.group
    event = Event.objects.create(
        **{
            "site": member.site,
            "subject": member.subject,
            "eid": uuid4(),
            "sid": uuid4(),
            "at": at or timezone.now() - timedelta(hours=1),
            "op": op,
            "decision": "allow",
            "actual": "allow",
            "rule": 1,
            "outcome": "ok",
            "label": label,
            "observation": {
                "group": assigned,
                "valid": True,
                "simulated": False,
                "device": "synthetic-only-device",
                **(observation or {}),
            },
            "evaluation": {
                "baseline": alert if assigned == "A" else not alert,
                "comparison": score if assigned == "B" else None,
                "support": support,
                **(evaluation or {}),
            },
            **overrides,
        }
    )
    if source:
        PilotLabel.objects.create(event=event, source=source, revision=1)
    return event


def test_restricted_even_on_an_empty_server(admin, settings, django_assert_num_queries):
    report = overview(admin)
    assert report["cohorts"] == []
    assert report["delivery"]["office"] == {"queue": None, "lost": None}
    admin.user.is_superuser = False
    with django_assert_num_queries(0), pytest.raises(Problem) as exc:
        overview(admin)
    assert exc.value.status == 403
    admin.user.is_superuser = True
    settings.ROLE = "shop"
    with pytest.raises(Problem) as wrong_role:
        overview(admin)
    assert wrong_role.value.status == 403


def test_one_person_can_use_both_sites_without_overweighting_frequent_logins(
    model, now, admin, django_assert_num_queries
):
    a1 = signup(model, "A", now)
    a2 = signup(model, "A", now)
    office = enroll(a2.invitation, now, "office")
    b = signup(model, "B", now)
    event = action(a1, alert=True, outcome="verified", trusted=False)
    for _ in range(5):
        action(a2)
    for _ in range(4):
        action(office)
    action(b)
    action(office, op="read", alert=True)
    action(b, op="read", alert=True)
    Setting.objects.create(
        name="peer:shop",
        data={"lost": 3, "queue": 4, "sessions": [{"subject": str(a1.subject)}]},
    )
    with django_assert_num_queries(4):
        report = overview(admin)
    assert report["delivery"]["shop"] == {"lost": 3, "queue": 4}
    (combined,) = report["cohorts"]
    assert combined["enrolled"]["A"] == {"people": 2, "both": 1, "shop": 2, "office": 1}
    main, slices = combined["primary"], combined["slices"]
    assert main["A"]["mean"] == 0.5
    assert main["A"]["rate"] == 0.1
    assert main["A"]["interval"] == {"status": "few", "low": None, "high": None}
    assert main["A"]["zero_upper"] is None
    assert main["B"]["mean"] == 0.0 and main["B"]["zero_upper"] == 0.95
    assert main["difference"]["estimate"] == -0.5
    assert main["difference"]["interval"]["status"] == "few"
    assert slices["office"]["A"]["actions"] == 4
    assert slices["shop"]["A"]["actions"] == 6
    assert slices["first"]["A"]["actions"] == 3 and slices["first"]["A"]["people"] == 2
    assert slices["read"]["A"] == {
        "people": 1,
        "actions": 1,
        "detector": False,
        "affected": None,
        "alerts": None,
        "rate": None,
        "mean": None,
    }
    assert slices["read"]["B"]["rate"] == 1
    text = json.dumps(report, allow_nan=False)
    for value in (
        event.eid,
        event.sid,
        a1.subject,
        a1.invitation_id,
        a1.invitation.digest,
        model.model_digest[:12],
        "synthetic-only-device",
    ):
        assert str(value) not in text


def test_first_attempt_is_not_first_success_and_missing_evidence_never_counts_as_normal(
    model, now, admin
):
    a = signup(model, "A", now)
    # Insert out of order. Neither a simulation nor an invalid assignment consumes first login.
    action(a, source="task", support=0, alert=True)
    action(a, at=now - timedelta(hours=8), observation={"simulated": True})
    action(a, at=now - timedelta(hours=7), observation={"group": "B"})
    action(a, at=now - timedelta(hours=6), observation={"valid": False}, outcome="denied")
    action(a, fallback=True, support=0, evaluation={"engine": "offline", "baseline": None})
    action(a, label="unknown")
    action(a, source=None)
    action(a, label="", source=None)
    action(a, reviewed="confirmed")
    action(a, outcome="waiting")
    action(a, support=True)
    action(a, evaluation={"baseline": 1})
    action(a, support=0)
    action(a, op="read", source="task")
    action(a, op="read", label="unknown")
    action(a, op="password")
    (batch,) = overview(admin)["cohorts"]
    flow = batch["flow"]["login"]["A"]
    assert flow["received"] == 13
    assert flow["simulated"] == flow["mismatch"] == flow["first"] == 1
    assert flow["pending"] == flow["invalid"] == flow["failed"] == 1
    assert flow["conflict"] == flow["unknown"] == flow["fallback"] == 1
    assert flow["unmarked"] == flow["unavailable"] == flow["missing_support"] == 2
    assert flow["cold"] == 2
    assert batch["flow"]["read"]["A"]["unknown"] == 1
    assert batch["slices"]["read"]["A"]["actions"] == 0
    assert batch["slices"]["task"]["A"]["rate"] == 1
    assert batch["slices"]["cold"]["A"]["rate"] == 0.5
    assert batch["slices"]["first"]["A"]["actions"] == 0
    assert batch["primary"]["A"]["mean"] is None
    assert batch["primary"]["difference"]["estimate"] is None
    assert batch["enrolled"]["A"]["people"] == 1


def test_only_pinned_and_internally_consistent_scores_count(model, now, admin):
    b = signup(model, "B", now)
    for bad in ({"run": model.id + 1}, {"digest": "unknown"}, {"threshold": 70}, {"run": True}):
        action(b, score=bad)
    for bad in (
        {"status": "missing"},
        {"alert": True},
        {"alert": 0},
        {"raw": -1},
        {"raw": True},
        {"raw": 101},
    ):
        action(b, score=bad)
    current = action(b, alert=True, label="unknown")
    (batch,) = overview(admin)["cohorts"]
    flow = batch["flow"]["login"]["B"]
    assert flow["wrong_model"] == 4 and flow["unavailable"] == 6
    assert batch["primary"]["B"]["actions"] == 0
    current.label = "regular"
    current.save(update_fields=["label"])
    PilotLabel.objects.filter(event=current).update(revision=2)
    (updated,) = overview(admin)["cohorts"]
    assert updated["primary"]["B"]["mean"] == 1 and updated["primary"]["B"]["actions"] == 1
    model.result["recounted"] = False
    model.save(update_fields=["result"])
    (invalid,) = overview(admin)["cohorts"]
    assert invalid["primary"]["B"]["actions"] == 0


def test_no_cross_site_linkage_no_observation_after_end_or_withdrawal(model, admin, now):
    cutoff = now - timedelta(hours=1)
    member = signup(model, "A", now, end=cutoff)
    action(member, at=cutoff, alert=True)
    action(member, at=cutoff + timedelta(seconds=1))
    action(member, at=member.confirmed_at - timedelta(seconds=1))
    action(member, at=cutoff, site="office")
    action(member, at=cutoff, subject=uuid4())
    retired = signup(model, "A", now, until=now - timedelta(seconds=1))
    action(retired)
    local = signup(model, "B", now, public=False)
    action(local, at=now + timedelta(hours=1))
    another = signup(model, "A", now)
    action(another)
    different = Research.objects.get(pk=model.pk)
    different.pk = None
    different.model_digest = uuid4().hex + uuid4().hex
    different.result["model_sha256"] = different.model_digest
    different.save()
    action(signup(different, "B", now))
    batches = overview(admin)["cohorts"]
    assert len(batches) == 4
    (finished,) = (c for c in batches if c["finished"])
    assert finished["mode"] == "server"
    assert finished["primary"]["A"]["actions"] == finished["primary"]["A"]["alerts"] == 1
    assert finished["flow"]["login"]["A"]["received"] == 1
    (rehearsal,) = (c for c in batches if c["mode"] == "local")
    assert rehearsal["enrolled"]["B"]["people"] == 1
    assert rehearsal["flow"]["login"]["B"]["received"] == 0
    member.invitation.delete()
    assert all(not c["finished"] for c in overview(admin)["cohorts"])


def test_bootstrap_at_person_level_and_exact_zero_bound():
    a, b = Sample(), Sample()
    for person in range(20):
        # Strongly different exposure, identical participant-level distributions.
        a.add(person, person % 2 == 1)
        for _ in range(person + 1):
            b.add(person, person % 2 == 1)
    stats = primary({"A": a, "B": b})
    assert stats == primary({"B": b, "A": a})
    assert stats["A"]["mean"] == stats["B"]["mean"] == 0.5
    assert stats["A"]["rate"] != stats["B"]["rate"]
    # Independent binomial draws from the two fixed random streams give different upper ranks.
    assert stats["A"]["interval"] == {"status": "ok", "low": 0.3, "high": 0.75}
    assert stats["B"]["interval"] == {"status": "ok", "low": 0.3, "high": 0.7}
    difference = stats["difference"]
    assert difference["estimate"] == 0
    assert difference["interval"]["low"] < 0 < difference["interval"]["high"]
    zero = Sample()
    for person in range(20):
        zero.add(person, False)
    stats = primary({"A": a, "B": zero})
    assert stats["B"]["zero_upper"] == pytest.approx(0.13910834)
    assert stats["B"]["interval"]["status"] == "constant"
    assert stats["difference"]["interval"] == {"status": "constant", "low": None, "high": None}


def test_owner_route_serializes_only_current_aggregates(model, now, settings):
    settings.ROLE = "console"
    settings.PUBLIC = False
    member = signup(model, "A", now)
    action(member, alert=True)
    browser = Client(HTTP_HOST=settings.ORIGINS["console"].split("//")[1], enforce_csrf_checks=True)
    route = "/api/pilot-stats"
    assert browser.get(route).status_code == 401
    token = browser.get("/api/state").json()["csrf"]
    registered = browser.post(
        "/api/register",
        {"username": "pilotadmin", "password": secrets.token_urlsafe(24), "id": str(uuid4())},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert registered.status_code == 200
    report = browser.get(route)
    assert report.status_code == 200
    assert report.json()["cohorts"][0]["primary"]["A"]["mean"] == 1
    assert (
        b"pilotadmin" not in report.content and str(member.subject).encode() not in report.content
    )
    member.invitation.delete()
    assert browser.get(route).json()["cohorts"] == []
    User.objects.filter(username="pilotadmin").update(is_superuser=False)
    assert browser.get(route).status_code == 403
