"""Data isolation tests that do not require a fitted model."""

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime

import pytest

from sentinel.lab.features import (
    COLD,
    COLUMNS,
    NOISE,
    augmented,
    circle,
    group,
    profile,
    temporal,
    timeline,
)
from sentinel.lab.generator import STRATA, accounts

CLUSTERS = {"cores": [], "eps": 0.26, "count": 0}


def test_precommitted_sample_and_independence():
    users = set()
    pairs = set()
    latest = ""
    for split, total in (("train", 192), ("validation", 96), ("test", 240)):
        group_users = list(accounts(224, split))
        assert len(group_users) == total
        stamps = []
        assignments = defaultdict(list)
        for a in group_users:
            assert a.subject not in users and a.pair not in pairs
            users.add(a.subject)
            assignments[a.pair].append((a.site, a.mode, a.stage, a.arm))
            assert len(a.initial) == (0 if a.stage == "cold" else 14)
            times = [r["at"] for r in a.initial[::-1] + a.observations]
            assert times == sorted(set(times))
            stamps.extend(times)
            assert len(a.observations) == 31
            assert len({r["sid"] for r in a.observations}) == 18
            assert Counter(a.labels) == {"normal": 19, "credentials": 6, "session": 6}
            assert (
                sum(
                    r["op"] == "login" and t == "normal"
                    for r, t in zip(a.observations, a.labels, strict=True)
                )
                == 15
            )
        assert latest < min(stamps)
        latest = max(stamps)
        assert Counter(rows[0][:3] for rows in assignments.values()) == {
            s: total // 24 for s in STRATA
        }
        for left, right in assignments.values():
            assert left[:3] == right[:3]
            assert {left[3], right[3]} == {"A", "B"}
        pairs.update(assignments)


def test_same_seed_and_independent_randomization():
    assert next(accounts(224, "train")) == next(accounts(224, "train"))
    assert next(accounts(224, "train")) != next(accounts(225, "train"))
    arms = {next(accounts(seed, "test")).arm for seed in range(10)}
    assert arms == {"A", "B"}


@pytest.mark.parametrize("static", [False, True])
def test_features_ignore_assignment_truth_and_future(static):
    a = next(accounts(224, "test"))
    baseline = list(timeline(a, CLUSTERS, static))
    altered = replace(a, labels=["changed"] * 31, arm="other", mode="other", subject="other")
    assert baseline == list(timeline(altered, CLUSTERS, static))
    assert set(baseline[0][0]) == set(augmented(COLUMNS, CLUSTERS))
    # A proof during an ongoing visit cannot be observed by a read in that visit.
    final_visit = a.observations[0]["sid"]
    size = sum(r["sid"] == final_visit for r in a.observations)
    alternate = replace(a, confirmed=[not x for x in a.confirmed])
    assert baseline[:size] == list(timeline(alternate, CLUSTERS, static))[:size]
    if static:
        assert all(row[0]["support"] == 0 for row in baseline)
    else:
        assert baseline[0][0]["support"] == 0 < baseline[-1][0]["support"]


def test_support_noise_and_circular_clock():
    warm = next(a for a in accounts(224, "train") if a.initial)
    assert circle(23, 1) == 2
    assert group(profile(warm.initial[:4]), CLUSTERS) == COLD
    curve = profile(warm.initial)
    assert group(curve, CLUSTERS) == NOISE
    fitted = {"eps": 0.2, "cores": [(curve, 2), (curve, 1)]}
    assert group(curve, fitted) == 1


def test_defensive_time_filter():
    row = next(accounts(224, "test")).observations[0]
    event = {**row, "site": "shop", "subject": "abc"}
    prev = {**event, "at": "2026-09-10T12:00:00+00:00"}
    del prev["hour"]
    assert datetime.fromisoformat(prev["at"]) < datetime.fromisoformat(event["at"])
    _, kept, other = temporal(
        event,
        [
            event,
            dict(prev, subject="xyz"),
            dict(prev, site="office"),
            dict(prev, at="2024-12-10T09:00:00+00:00"),
            prev,
        ],
        event,
    )
    assert kept == [{**prev, "hour": 12}] and other is None
