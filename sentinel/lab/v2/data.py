"""Independent streams and causal replay, including the incomplete view of a visit."""

import random
from datetime import UTC, datetime

from ..features import extract
from ..generator import cohort

DATES = {"train": 2, "tuning": 5, "admission": 7, "test": 11}
PAIRS = 12
P_LOSS = 0.1


def stream(seed, *parts):
    return random.Random("/".join(("ABM-2", str(seed), *parts)))


def accounts(seed, split):
    start = datetime(2026, DATES[split], 15, tzinfo=UTC)
    return list(cohort(seed, split, start, PAIRS, stream, "ABM-2/"))


def losses(account, seed, split):
    visits = stream(seed, split, account.subject, "visit-loss")
    records = stream(seed, split, account.subject, "record-loss")
    lost = False
    for event in account.observations:
        if event["op"] == "login":
            lost = visits.random() < P_LOSS
        yield "visit" if lost else "event" if records.random() < P_LOSS else None


def collect(users, clusters, *, incomplete=None):
    """Omit lost observations before calculating history, session context or model scores."""
    rows = []
    dropped = {}
    for user in users:
        history = list(user.initial)
        pending = []
        prior = entry = None
        mask = losses(user, *incomplete) if incomplete else [None] * len(user.observations)
        visits = zip(user.observations, user.labels, user.confirmed, mask, strict=True)
        for i, (event, truth, confirmed, loss) in enumerate(visits):
            if event["op"] == "login":
                history[:0] = reversed(pending)
                del history[60:]
                pending = []
                prior = entry = None
            if loss:
                dropped[(user.subject, event["at"])] = loss
                continue
            features, cluster, baseline = extract(event, history, prior, clusters)
            row = {
                "subject": user.subject,
                "pair": user.pair,
                "site": user.site,
                "mode": user.mode,
                "stage": user.stage,
                "arm": user.arm,
                "sid": event["sid"],
                "at": event["at"],
                "op": event["op"],
                "observation": event,
                "truth": truth,
                "confirmed": confirmed,
                "A": baseline,
                "features": features,
                "cluster": cluster,
                "scores": {},
            }
            if i == 0:
                row["initial"] = user.initial
            if event["op"] == "login":
                entry = row
            else:
                features["missing_context"] = int(entry is None or prior is None)
                # A temporary link to this visit's visible login, never a future record.
                row["_entry"] = entry
            rows.append(row)
            if confirmed:
                pending.append(event)
            prior = event
    return rows, dropped


def join_views(full, partial, dropped):
    remaining = {(row["subject"], row["at"]): row for row in partial}
    for r in full:
        key = r["subject"], r["at"]
        r["loss"] = dropped.get(key)
        if r["loss"] is not None:
            r["partial"] = None
        else:
            observed = remaining.pop(key)
            r["partial"] = {k: observed[k] for k in ("A", "B", "scores", "features", "cluster")}
    if remaining or len(full) != len(partial) + len(dropped):
        raise ValueError("Нарушена связь полных и неполных наблюдений")
