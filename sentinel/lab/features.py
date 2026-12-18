"""One implementation of time-ordered feature extraction for training and live scoring."""

from datetime import datetime
from itertools import pairwise
from math import dist

from sentinel.rules import TITLES, evaluate

EPS = 0.26
MIN_SAMPLES = 5
MIN_LOGINS = 5
NOISE, COLD = -1, -2
PROFILE = ("network_rate", "client_rate", "hour_drift", "missing_rate", "network_share")
COLUMNS = (
    "device",
    "os",
    "browser",
    "region",
    "network",
    "ip",
    "hour",
    "cold",
    "failed",
    "known_device",
    "unknown_region",
    "read",
    "session_network",
    "session_device",
    "support",
    *PROFILE,
)


def client(event):
    return event["device"], event["os"], event["browser"]


def circle(first, second):
    diff = abs(first - second)
    return min(diff, 24 - diff)


def profile(history):
    """Bounded coordinates have the same transform in all splits. No population statistics."""
    logins = [h for h in history if h.get("op", "login") == "login"]
    n = len(logins)
    if n < MIN_LOGINS:
        return None
    return [
        sum(a["network"] != b["network"] for a, b in pairwise(logins)) / (n - 1),
        sum(client(a) != client(b) for a, b in pairwise(logins)) / (n - 1),
        sum(circle(a["hour"], b["hour"]) for a, b in pairwise(logins)) / (12 * (n - 1)),
        sum(not h.get("region") for h in logins) / n,
        len({h["network"] for h in logins}) / n,
    ]


def group(curve, clusters):
    """Frozen nearest-core assignment. DBSCAN itself does not have a predict method."""
    if curve is None:
        return COLD
    # Stable tie break, including duplicated training profiles.
    distance, number = min(
        ((dist(curve, x), k) for x, k in clusters["cores"]),
        default=(float("inf"), NOISE),
    )
    return number if distance <= clusters["eps"] else NOISE


def augmented(columns, clusters):
    return [
        *columns,
        "short_profile",
        "outside",
        *(f"cluster_{k}" for k in range(clusters["count"])),
    ]


def extract(event, history, previous, clusters):
    """History newest first. Only the immediately preceding observation can describe a handoff."""
    base = evaluate(event, history)
    prior = (
        previous
        if event["op"] != "login" and previous and previous["sid"] == event["sid"]
        else None
    )
    curve = profile(history)
    label = group(curve, clusters)
    features = base["features"]
    features.pop("handoff")
    features.update(
        known_device=int(any(client(event) == client(h) for h in history)),
        unknown_region=int(not event.get("region")),
        read=int(event["op"] != "login"),
        session_network=int(bool(prior and prior["network"] != event["network"])),
        session_device=int(bool(prior and client(prior) != client(event))),
        support=min(60, len(history)) / 60,
        short_profile=int(label == COLD),
        outside=int(label == NOISE),
    )
    features.update(zip(PROFILE, curve if curve is not None else [-1] * len(PROFILE), strict=True))
    for k in range(clusters["count"]):
        features[f"cluster_{k}"] = int(k == label)
    return features, label, base["baseline"]


def describe(f):
    reasons = [TITLES[k] for k in TITLES if f.get(k)]
    if f["session_network"]:
        reasons.append("Сеть сменилась в ходе сеанса")
    if f["session_device"]:
        reasons.append("В этом сеансе изменились устройство или браузер")
    if f["unknown_region"]:
        reasons.append("Регион неизвестен")
    if not reasons:
        reasons.append("Явных изменений привычного контекста нет")
    return reasons


def temporal(event, history, previous):
    """Discard cross-subject or future rows when calling the public inference API."""

    def stamp(row):
        return datetime.fromisoformat(row["at"]) if row.get("at") else None

    def normalized(row):
        if "hour" not in row:
            return {**row, "hour": stamp(row).hour}
        return row

    now = stamp(event)

    def earlier(row):
        if not all(
            row.get(k, event.get(k)) == event.get(k) for k in ("site", "subject") if k in event
        ):
            return False
        then = stamp(row)
        return now is None or then is None or 0 < (now - then).total_seconds() <= 30 * 86400

    known = [normalized(h) for h in history if earlier(h)][:60]
    prior = normalized(previous) if previous and earlier(previous) else None
    return normalized(event), known, prior


def timeline(account, clusters, static=False):
    """Only independent confirmations from finished visits can update a profile."""
    history = list(account.initial)
    previous = None
    pending = []
    for event, confirmed in zip(account.observations, account.confirmed, strict=True):
        if event["op"] == "login":
            previous = None
            if not static and pending:
                history[:0] = reversed(pending)
                del history[60:]
            pending = []
        yield extract(event, history, previous, clusters)
        if confirmed:
            pending.append(event)
        previous = event
