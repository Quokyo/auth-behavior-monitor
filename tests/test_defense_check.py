"""Boundary conditions that a real-time browser rehearsal cannot reliably schedule."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from scripts import defense_check as check
from sentinel import bridge, collector, rules
from sentinel.models import Event


@pytest.mark.django_db
@pytest.mark.parametrize(("site", "action"), [("shop", "notice"), ("office", "deny")])
def test_midnight_and_pending_receipt(monkeypatch, rf, site, action):
    now = datetime(2026, 12, 19, 0, 0, 1, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: now)
    policy = collector.current(site)
    request = rf.get("/")
    login = dict(
        bridge.fingerprint(request, "home"),
        eid=str(uuid4()),
        subject=str(uuid4()),
        sid=str(uuid4()),
        op="login",
        version=policy.version,
        group="",
        valid=True,
        failures=0,
        at=(now - timedelta(seconds=2)).isoformat(),
    )
    read = {
        **login,
        **bridge.fingerprint(request, "roaming"),
        "op": "read",
        "eid": str(uuid4()),
        "at": now.isoformat(),
    }
    assert collector.assess(site, {"event": login})["score"] == 8
    # Until the login receipt arrives, even the right account lacks a trusted baseline.
    assert collector.classify(site, read, now)["support"] == 0
    collector.report(site, dict(event=login, actual="allow", outcome="ok", fallback=False))
    result = collector.assess(site, {"event": read})
    assert result["score"] == 100 and result["action"] == action
    risk = Event.objects.get(site=site, eid=read["eid"]).evaluation
    assert risk["features"]["hour"] == 0 and risk["support"] == 1
    assert sum(rules.contributions(risk["features"]).values()) == 141
    assert collector.classify(site, dict(read, subject=str(uuid4())), now)["support"] == 0
    new_session = collector.classify(site, dict(read, sid=str(uuid4())), now)
    assert new_session["features"]["handoff"] == 0 and new_session["score"] == 91


def test_receipt_crosses_local_midnight(monkeypatch):
    user = {"sid": "session", "subject": "person"}
    local = dict(
        eid="receipt",
        sid=user["sid"],
        actual="allow",
        outcome="ok",
        op="read",
        fallback=True,
        at="2026-12-18T21:00:00.015Z",
    )
    event = {
        **user,
        **local,
        "site": "shop",
        "context": {"simulated": True},
        "version": 1,
        "at": "2026-12-18T20:59:59.984Z",
    }
    assert check.display_time(event["at"]) == "23:59:59"
    assert check.display_time(local["at"]) == "00:00:00"
    monkeypatch.setattr(check, "info", lambda *_: {"events": [event]})
    assert check.match(None, "shop", user, local) == event
    for changes in ({"sid": "other"}, {"actual": "deny"}, {"at": "2026-12-18T20:59:58Z"}):
        with pytest.raises(check.CheckError):
            check.match(None, "shop", user, {**local, **changes})


@pytest.mark.parametrize(
    ("platform", "available", "attempts"),
    [
        ("win32", "msedge", ["msedge"]),
        ("darwin", "chrome", ["chrome"]),
        ("linux", None, ["chrome", "msedge", None]),
    ],
)
def test_rehearsal_selects_local_browser(monkeypatch, platform, available, attempts):
    from playwright.sync_api import Error

    calls = []
    opened = object()

    def launch(*, channel):
        calls.append(channel)
        if channel != available:
            raise Error("unavailable")
        return opened

    monkeypatch.setattr(check.sys, "platform", platform)
    assert check.launch_browser(launch, "auto") is opened
    assert calls == attempts


def test_rehearsal_reports_missing_browser_without_install_or_raw_errors():
    from playwright.sync_api import Error

    def missing(*, channel):
        raise Error("sensitive path")

    with pytest.raises(check.CheckError, match="Chrome") as error:
        check.launch_browser(missing, "auto")
    assert "sensitive path" not in str(error.value)
    with pytest.raises(Error):
        check.launch_browser(missing, "chrome")
