"""Subject-weighted pilot summaries. Keep invitation and site identities inside this module."""

import math
import random
import re
from collections import Counter
from dataclasses import dataclass, field
from statistics import quantiles

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from . import research
from .models import Event, PilotEnrollment, Research, Setting
from .pilot.lifecycle import LIFETIME

ARMS = ("A", "B")
SITES = ("shop", "office")
OPERATIONS = ("login", "read")
SLICES = (*SITES, "task", "first", "cold", "read")
MIN_PEOPLE = 20
REPEATS = 5000
CHECKS = (
    "received",
    "simulated",
    "mismatch",
    "invalid",
    "fallback",
    "pending",
    "failed",
    "unknown",
    "unmarked",
    "conflict",
    "ordinary",
    "task",
    "unavailable",
    "wrong_model",
    "missing_support",
    "cold",
    "first",
)


@dataclass
class Sample:
    actions: Counter = field(default_factory=Counter)
    alarms: Counter = field(default_factory=Counter)

    def add(self, person, alert):
        self.actions[person] += 1
        if alert:
            self.alarms[person] += 1

    def rates(self):
        return sorted(self.alarms[person] / total for person, total in self.actions.items())

    def summary(self, detector=True):
        n = len(self.actions)
        count = self.actions.total()
        alerts = self.alarms.total()
        return {
            "people": n,
            "actions": count,
            "detector": detector,
            "affected": len(self.alarms) if detector else None,
            "alerts": alerts if detector else None,
            "rate": alerts / count if detector and count else None,
            "mean": math.fsum(self.rates()) / n if detector and n else None,
        }


def draws(rates, arm):
    """Sample whole people. Each contribution already includes both sites for this person."""
    if len(rates) < MIN_PEOPLE or rates[0] == rates[-1]:
        return []
    rng = random.Random(f"ABM-pilot-v1/{arm}/8601")
    n = len(rates)
    return [math.fsum(rng.choices(rates, k=n)) / n for _ in range(REPEATS)]


def interval(samples, people):
    if not people:
        return {"status": "empty", "low": None, "high": None}
    if people < MIN_PEOPLE:
        return {"status": "few", "low": None, "high": None}
    if not samples or min(samples) == max(samples):
        return {"status": "constant", "low": None, "high": None}
    limits = quantiles(samples, n=40, method="inclusive")
    return {"status": "ok", "low": limits[0], "high": limits[-1]}


def primary(samples):
    """Two independent randomization arms, not matched pairs as in the synthetic tests."""
    result = {}
    repeats = {}
    for arm, sample in samples.items():
        stats = sample.summary()
        n = stats["people"]
        repeats[arm] = draws(sample.rates(), arm)
        result[arm] = {
            **stats,
            "interval": interval(repeats[arm], n),
            # Separate parameter: proportion of people with one or more false alerts.
            "zero_upper": 1 - 0.05 ** (1 / n) if n and not stats["affected"] else None,
        }
    n = min(result[arm]["people"] for arm in ARMS)
    enough = all(result[arm]["interval"]["status"] == "ok" for arm in ARMS)
    delta = [b - a for a, b in zip(repeats["A"], repeats["B"], strict=True)] if enough else []
    result["difference"] = {
        "estimate": result["B"]["mean"] - result["A"]["mean"] if n else None,
        "interval": interval(delta, n),
    }
    return result


@dataclass(frozen=True)
class Observer:
    run: int
    digest: str
    thresholds: dict
    verified: bool

    @classmethod
    def from_run(cls, run):
        data = run.result if isinstance(run.result, dict) else {}
        selected = data.get("selected")
        thresholds = selected.get("thresholds") if isinstance(selected, dict) else None
        verified = (
            run.seed == data.get("seed") == 8601
            and data.get("protocol") == 2
            and data.get("recounted") is True
            and re.fullmatch(r"[a-f0-9]{64}", run.model_digest) is not None
            and run.model_digest == data.get("model_sha256")
            and isinstance(thresholds, dict)
        )
        return cls(run.pk, run.model_digest, thresholds or {}, verified)

    def score(self, evaluation, arm, op):
        if not self.verified:
            return None, "wrong_model"
        if arm == "A":
            # The IP baseline has no read detector. Retain the eligible read count.
            if op == "read":
                return None, None
            value = evaluation.get("baseline")
            return (value, None) if type(value) is bool else (None, "unavailable")
        record = evaluation.get("comparison")
        if not isinstance(record, dict) or record.get("status") != "ok":
            return None, "unavailable"
        threshold, raw, alert = (record.get(k) for k in ("threshold", "raw", "alert"))
        if (
            type(record.get("run")) is not int
            or record["run"] != self.run
            or record.get("digest") != self.digest[:12]
            or type(threshold) is not int
            or not 1 <= threshold <= 99
            or type(self.thresholds.get(op)) is not int
            or self.thresholds[op] != threshold
        ):
            return None, "wrong_model"
        if type(raw) is not int or not 0 <= raw <= 100 or alert is not (raw >= threshold):
            return None, "unavailable"
        return alert, None


def by_arm():
    return {arm: Sample() for arm in ARMS}


class Cohort:
    """One recruitment period and pinned model in one environment."""

    def __init__(self, public, end):
        self.mode = "server" if public else "local"
        self.end = end
        self.people = {arm: {site: set() for site in SITES} for arm in ARMS}
        self.first = set()
        self.samples = {name: by_arm() for name in ("main", *SLICES)}
        self.flow = {
            op: {arm: Counter(dict.fromkeys(CHECKS, 0)) for arm in ARMS} for op in OPERATIONS
        }

    def add(self, event, person, arm, observer):
        op, site = event["op"], event["site"]
        counts = self.flow[op][arm]
        counts["received"] += 1
        observation, evaluation = event["observation"], event["evaluation"]
        if not isinstance(observation, dict):
            counts["mismatch"] += 1
            return
        if not isinstance(evaluation, dict):
            evaluation = {}
        if observation.get("simulated") is True:
            counts["simulated"] += 1
            return
        if observation.get("group") != arm or observation.get("simulated") is not False:
            counts["mismatch"] += 1
            return

        first = op == "login" and (site, person) not in self.first
        if first:
            counts["first"] += 1
            self.first.add((site, person))

        source = event["pilot_label__source"]
        known = event["label"] == "regular" and source in ("ordinary", "task")
        if known:
            counts[source] += 1
        elif event["label"] == "unknown":
            counts["unknown"] += 1
        else:
            counts["unmarked"] += 1

        # These are overlapping diagnostics. A late report can also lack a label and a score.
        failures = []
        if observation.get("valid") is not True:
            failures.append("invalid")
        if event["fallback"]:
            failures.append("fallback")
        if event["outcome"] in ("pending", "waiting"):
            failures.append("pending")
        elif event["outcome"] not in ("ok", "verified"):
            failures.append("failed")
        if event["reviewed"] == "confirmed":
            failures.append("conflict")
        support = evaluation.get("support")
        # Offline ingestion writes a placeholder zero, not a measured history length.
        if evaluation.get("engine") == "offline" or type(support) is not int or support < 0:
            failures.append("missing_support")
        elif support == 0:
            counts["cold"] += 1
        alert, problem = observer.score(evaluation, arm, op)
        if problem:
            failures.append(problem)
        counts.update(failures)
        if failures or not known:
            return

        if op == "read":
            if source == "ordinary" and support > 0:
                self.samples["read"][arm].add(person, alert)
            return
        if first:
            self.samples["first"][arm].add(person, alert)
        if support == 0:
            self.samples["cold"][arm].add(person, alert)
        if source == "task":
            self.samples["task"][arm].add(person, alert)
        elif support > 0:
            self.samples["main"][arm].add(person, alert)
            self.samples[site][arm].add(person, alert)

    def summary(self, now):
        enrolled = {}
        for arm, sites in self.people.items():
            shop, office = sites["shop"], sites["office"]
            enrolled[arm] = {
                "people": len(shop | office),
                "both": len(shop & office),
                "shop": len(shop),
                "office": len(office),
            }
        return {
            "mode": self.mode,
            "end": self.end,
            "finished": self.end <= now.timestamp(),
            "enrolled": enrolled,
            "primary": primary(self.samples["main"]),
            "slices": {
                key: {
                    arm: self.samples[key][arm].summary(detector=not (arm == "A" and key == "read"))
                    for arm in ARMS
                }
                for key in SLICES
            },
            "flow": self.flow,
        }


def cohorts(now):
    enrolled = PilotEnrollment.objects.filter(
        version="1",
        site__in=SITES,
        confirmed_at__lte=now,
        invitation__group__in=ARMS,
    ).filter(
        Q(invitation__retire_at__gt=now)
        | Q(invitation__retire_at=None, confirmed_at__gt=now - LIFETIME)
    )
    observers = {
        run.pk: Observer.from_run(run)
        for run in Research.objects.filter(pk__in=enrolled.values("invitation__research_id")).only(
            "pk", "seed", "model_digest", "result"
        )
    }
    batches = {}
    members = {}
    for row in enrolled.values(
        "site",
        "subject",
        "invitation_id",
        "invitation__group",
        "invitation__public",
        "invitation__study_end",
        "invitation__research_id",
        "confirmed_at",
    ):
        observer = observers.get(row["invitation__research_id"])
        if observer is None:
            continue
        site, person, arm = row["site"], row["invitation_id"], row["invitation__group"]
        public, end = row["invitation__public"], row["invitation__study_end"]
        if row["confirmed_at"].timestamp() > end:
            continue
        key = (public, end, observer.digest)
        if key not in batches:
            batches[key] = Cohort(public, end)
        batch = batches[key]
        batch.people[arm][site].add(person)
        members[site, row["subject"]] = batch, person, arm, observer, row["confirmed_at"]

    if members:
        # Match both the site and the account; a UUID alone is not a cross-site participant key.
        registered = enrolled.filter(site=OuterRef("site"), subject=OuterRef("subject"))
        first_join = min(joined for *_, joined in members.values())
        events = (
            Event.objects.filter(Exists(registered), op__in=OPERATIONS, at__range=(first_join, now))
            .order_by("at", "pk")
            .values(
                "site",
                "subject",
                "op",
                "at",
                "observation",
                "evaluation",
                "fallback",
                "outcome",
                "reviewed",
                "label",
                "pilot_label__source",
            )
        )
        for event in events.iterator(chunk_size=512):
            member = members.get((event["site"], event["subject"]))
            if member is None:
                continue
            batch, person, arm, observer, joined = member
            if joined <= event["at"] and event["at"].timestamp() <= batch.end:
                batch.add(event, person, arm, observer)
    # No key or observation crosses the reporting boundary.
    return [batches[key].summary(now) for key in sorted(batches, reverse=True)]


def delivery():
    """Counters from the last signed site snapshot cover the entire site, including non-pilot work."""
    report = {site: {"queue": None, "lost": None} for site in SITES}
    for key, queue, lost in Setting.objects.filter(
        pk__in=["peer:" + site for site in SITES]
    ).values_list("name", "data__queue", "data__lost"):
        row = report[key.removeprefix("peer:")]
        for name, value in (("queue", queue), ("lost", lost)):
            if type(value) is int and value >= 0:
                row[name] = value
    return report


def overview(request):
    research.owner(request)
    return {
        "protocol": 1,
        "min_people": MIN_PEOPLE,
        "resamples": REPEATS,
        "cohorts": cohorts(timezone.now()),
        "delivery": delivery(),
    }
