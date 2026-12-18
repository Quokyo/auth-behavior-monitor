"""Seeded, labelled rows, isolated from production users, sessions and site keys."""

import hashlib
import itertools
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sentinel.rules import SITES

MODES = ("regular", "mobile", "remote")
STAGES = ("cold", "warm")
STRATA = tuple(itertools.product(SITES, MODES, STAGES))
SPLITS = {
    "train": (datetime(2026, 1, 15, tzinfo=UTC), 8),
    "validation": (datetime(2026, 4, 15, tzinfo=UTC), 4),
    "test": (datetime(2026, 9, 15, tzinfo=UTC), 10),
}
PLAN = ("single",) * 8 + ("routine",) * 4 + ("credentials",) * 3 + ("session",) * 3
CLIENTS = (
    ("desktop", "Windows", "Chrome"),
    ("desktop", "macOS", "Safari"),
    ("desktop", "Linux", "Firefox"),
    ("phone", "Android", "Chrome"),
    ("phone", "iOS", "Safari"),
)


def stream(seed: int, *labels: str) -> random.Random:
    """Draws in one split, account or randomization cannot shift any other stream."""
    return random.Random("/".join(("ABM-1", str(seed), *labels)))


def token(value: str) -> str:
    # Stable synthetic names. There is no mapping back to users or IP addresses.
    return hashlib.sha256(value.encode("ascii")).hexdigest()[:16]


@dataclass(frozen=True)
class Account:
    pair: str
    subject: str
    site: str
    mode: str
    stage: str
    arm: str
    initial: list[dict]
    observations: list[dict]
    labels: list[str]
    confirmed: list[bool]


@dataclass(frozen=True)
class Pattern:
    start_hour: int
    usual: int
    alternatives: tuple[int, ...]
    networks: tuple[int, ...]
    hour_radius: int
    rotate: float
    move: float
    missing: float


def pattern(mode: str, rng: random.Random) -> Pattern:
    """Overlapping tendencies rather than a fixed device, subnet or time for each class."""
    hour = rng.randint(8, 16)
    desktop = rng.randrange(3)
    phone = rng.choice((3, 4))
    if mode == "regular":
        return Pattern(hour, desktop, (phone,), (0,) * 11 + (1,), 1, 0.25, 0.07, 0.07)
    if mode == "mobile":
        return Pattern(hour, phone, (desktop,), (0, 0, 1, 1, 2, 3), 4, 0.72, 0.26, 0.12)
    return Pattern(
        hour, desktop, (phone, (desktop + 1) % 3), (0, 0, 1, 2, 3, 4), 3, 0.58, 0.12, 0.87
    )


def context(p: Pattern, rng: random.Random, episode: int, unfamiliar: bool) -> tuple:
    network = rng.choice(p.networks)
    client = rng.choice(p.alternatives) if rng.random() < p.move else p.usual
    shift = rng.randint(-p.hour_radius, p.hour_radius)
    if rng.random() < (0.70 if unfamiliar else 0.06):
        network = 10 + rng.randrange(6)
    if rng.random() < (0.70 if unfamiliar else 0.03):
        client = rng.choice([i for i in range(len(CLIENTS)) if i != p.usual])
    if rng.random() < (0.65 if unfamiliar else 0.05):
        shift = rng.choice((-1, 1)) * rng.randint(6, 11)
    address = episode + 20 if rng.random() < p.rotate or network >= 10 else 1
    return (p.start_hour + shift) % 24, network, address, client


def observation(subject, sid, at, op, network, address, client, unknown, failures):
    device, os, browser = CLIENTS[client]
    region = ("RU-MOW", "RU-SPE", "RU-KZN")[network % 3] if network < 10 else "FR-IDF"
    return {
        "sid": sid,
        "at": at.isoformat(),
        "hour": at.hour,
        "op": op,
        "network": token(f"network/{subject}/{network}"),
        "ip": token(f"address/{subject}/{network}/{address}"),
        "device": device,
        "browser": browser,
        "os": os,
        "region": None if unknown else region,
        "failures": failures,
    }


def initial_profile(subject, p, start, rng):
    rows = []
    for i in range(14):
        hour, net, address, client = context(p, rng, -i - 1, False)
        at = start + timedelta(days=-1 - i // 2, hours=hour, minutes=5 + 30 * (i % 2))
        rows.append(
            observation(
                subject,
                token(f"prior/{subject}/{i}"),
                at,
                "login",
                net,
                address,
                client,
                rng.random() < p.missing,
                0,
            )
        )
    return sorted(rows, key=lambda r: r["at"], reverse=True)


def episode(subject, p, start, index, kind, rng):
    """The two incident scenarios are rows in memory. There is no network simulation."""
    sid = token(f"episode/{subject}/{index}")
    credentials = kind == "credentials"
    hour, net, address, client = context(p, rng, index, credentials)
    at = start + timedelta(days=index, hours=hour, minutes=rng.randrange(55))
    missing = rng.random() < p.missing
    failures = (
        rng.randint(3, 5) if rng.random() < (0.14 if credentials else 0.03) else rng.randint(0, 1)
    )
    first = observation(subject, sid, at, "login", net, address, client, missing, failures)
    yield first, "credentials" if credentials else "normal"
    if kind == "single":
        return
    for seconds in (45, 75) if kind == "session" else (30,):
        # Benign changes are possible too. No indicator of the cause enters the model.
        change_net, change_client = {
            "routine": (0.12, 0.05),
            "credentials": (0.17, 0.13),
            "session": (0.74, 0.67) if seconds == 45 else (0.26, 0.27),
        }[kind]
        if rng.random() < change_net:
            net = rng.choice([n for n in range(6) if n != net])
            address = 3 + rng.randrange(10)
        if rng.random() < change_client:
            client = rng.choice([i for i in range(len(CLIENTS)) if i != client])
        row = observation(
            subject, sid, at + timedelta(seconds=seconds), "read", net, address, client, missing, 0
        )
        yield row, "normal" if kind == "routine" else kind


def accounts(seed: int, split: str):
    """Counterbalanced pairs. Members draw their own behaviours and visit order."""
    return cohort(seed, split, *SPLITS[split], stream, "")


def cohort(seed, split, start, pairs, make_rng, prefix):
    """Reuse the distributions while separating protocol namespaces and dates."""
    for site, mode, stage in STRATA:
        for index in range(pairs):
            pair = token(f"{prefix}{seed}/{split}/{site}/{mode}/{stage}/{index}")
            arms = list("AB")
            make_rng(seed, "assignment", split, pair).shuffle(arms)
            for position, arm in enumerate(arms):
                subject = token(f"user/{pair}/{position}")
                p = pattern(mode, make_rng(seed, split, subject, "preferences"))
                initial = (
                    initial_profile(subject, p, start, make_rng(seed, split, subject, "history"))
                    if stage == "warm"
                    else []
                )
                kinds = list(PLAN)
                make_rng(seed, split, subject, "order").shuffle(kinds)
                proof = make_rng(seed, split, subject, "confirmation")
                rows, labels, confirmed = [], [], []
                for i, kind in enumerate(kinds):
                    rng = make_rng(seed, split, subject, str(i))
                    for row, truth in episode(subject, p, start, i, kind, rng):
                        rows.append(row)
                        labels.append(truth)
                        # Simulated proof is imperfect. It becomes available between visits.
                        confirmed.append(proof.random() < (0.84 if truth == "normal" else 0.03))
                yield Account(
                    pair, subject, site, mode, stage, arm, initial, rows, labels, confirmed
                )
