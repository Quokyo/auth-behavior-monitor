from copy import deepcopy

import pytest

from sentinel.rules import band, defaults, evaluate, respond, validate


def test_same_risk_different_sites_and_independent_configs():
    shop, office = defaults("shop"), defaults("office")
    assert respond(shop, "login", 74) == "notice"
    assert respond(office, "login", 74) == "challenge"
    assert respond(shop, "login", None) == "allow"
    assert respond(office, "login", None) == "challenge"
    assert respond(office, "password", None) == "deny"
    for r in (0, 100, None):
        assert respond(office, "logout", r) == "allow"
    p = deepcopy(office)
    p["matrix"]["login"][4] = "deny"
    validate(p)
    assert respond(p, "login", None) == "deny"
    assert respond(office, "login", None) == "challenge"


def test_rejects_malformed_and_ambiguous_policies():
    for thresholds in (
        [45, 15, 80],
        [0, 20, 30],
        [25, 50, 101],
        [True, 40, 90],
        [20, 20, 80],
        [20, 90],
    ):
        with pytest.raises(ValueError):
            validate({**defaults("shop"), "thresholds": thresholds})
    p = defaults("office")
    p["matrix"]["read"][1] = "skip"
    with pytest.raises(ValueError):
        validate(p)
    assert [band(x, [25, 50, 80]) for x in (0, 24, 25, 49, 50, 79, 80, 100)] == [
        0,
        0,
        1,
        1,
        2,
        2,
        3,
        3,
    ]


def test_empty_history_is_not_an_attack():
    e = {
        "device": "Desktop",
        "network": "A",
        "region": None,
        "browser": "D",
        "os": "X",
        "hour": 14,
        "op": "login",
        "ip": "1",
        "sid": "s",
    }
    first = evaluate(e, [])
    assert first["score"] < 25 and first["baseline"]
    assert evaluate(e, [e])["score"] == 0
    assert evaluate({**e, "region": "new"}, [e])["score"] == 0
    assert not evaluate({**e, "op": "read", "ip": "2"}, [e])["baseline"]


def test_detect_context_change_on_existing_session():
    e = {
        "device": "Desktop",
        "network": "A",
        "region": "Moscow",
        "browser": "D",
        "os": "X",
        "hour": 14,
        "op": "login",
        "ip": "1",
        "sid": "s",
    }
    a = {
        **e,
        "device": "Mobile",
        "network": "B",
        "region": "Paris",
        "browser": "B",
        "os": "S",
        "hour": 3,
        "op": "read",
        "ip": "2",
    }
    assert evaluate(a, [e])["score"] >= 80
    assert evaluate(a, [e])["features"]["handoff"] == 1
    assert evaluate({**a, "sid": "another"}, [e])["features"]["handoff"] == 0
    assert evaluate({**e, "hour": 0}, [{**e, "hour": 23}])["score"] == 0
