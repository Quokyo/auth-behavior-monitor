"""Separately count benign actions and episodes, with an explicit detection window."""

from collections import defaultdict
from datetime import datetime

import numpy as np

from .generator import STRATA, stream

SCENARIOS = ("credentials", "session")
WINDOW = 90
RESAMPLES = 1000


def ratio(n, total):
    return n / total if total else None


class Population:
    """Precompute denominators once, before looking at a detector's alerts."""

    def __init__(self, rows):
        self.size = len(rows)
        self.benign = {
            op: np.array([r["op"] == op and r["truth"] == "normal" for r in rows], dtype=bool)
            for op in ("login", "read")
        }
        visits = defaultdict(list)
        for i, r in enumerate(rows):
            if r["truth"] != "normal":
                if r["truth"] not in SCENARIOS:
                    raise ValueError("Неизвестный сценарий")
                visits[r["truth"], r["subject"], r["sid"]].append(
                    (datetime.fromisoformat(r["at"]), i)
                )
        self.episodes = {}
        for kind in SCENARIOS:
            starts, events, visits_idx, seconds = [], [], [], []
            for (scenario, _, _), records in visits.items():
                if scenario != kind:
                    continue
                at, first = min(records)
                index = len(starts)
                starts.append(first)
                for when, j in records:
                    delay = (when - at).total_seconds()
                    if delay <= WINDOW:
                        events.append(j)
                        visits_idx.append(index)
                        seconds.append(delay)
            self.episodes[kind] = (
                np.asarray(starts, dtype=int),
                np.asarray(events, dtype=int),
                np.asarray(visits_idx, dtype=int),
                np.asarray(seconds, dtype=float),
            )

    def measure(self, alerts, mask=None):
        flags = np.asarray(alerts, dtype=bool)
        include = np.ones(self.size, dtype=bool) if mask is None else np.asarray(mask, dtype=bool)
        if flags.shape != (self.size,) or include.shape != flags.shape:
            raise ValueError("Число решений не совпало с числом событий")
        stats = {}
        for op, benign in self.benign.items():
            present = include & benign
            total = int(np.count_nonzero(present))
            count = int(np.count_nonzero(flags & present))
            stats[op] = {"false": count, "total": total, "rate": ratio(count, total)}
        for kind, (starts, events, visits_idx, seconds) in self.episodes.items():
            # A subgroup is assigned at the first malicious observation; later alerts still count.
            selected = include[starts]
            total = int(np.count_nonzero(selected))
            first = np.full(len(starts), np.inf)
            hits = flags[events]
            np.minimum.at(first, visits_idx[hits], seconds[hits])
            detected = first[selected & np.isfinite(first)]
            count = len(detected)
            stats[kind] = {
                "detected": count,
                "total": total,
                "missed": total - count,
                "rate": ratio(count, total),
                "median_s": float(np.median(detected)) if count else None,
            }
        return stats


def paired_interval(rows, seed):
    """Resample whole account pairs, preserving sites, history and behaviour strata."""
    totals = defaultdict(lambda: defaultdict(lambda: {"A": [0, 0], "B": [0, 0]}))
    for row in rows:
        if row["truth"] == "normal" and row["op"] == "login":
            stratum = (row["site"], row["mode"], row["stage"])
            arm = row["arm"]
            group = totals[stratum][row["pair"]][arm]
            group[0] += int(row[arm])
            group[1] += 1
    # Exactly 15 eligible logins per account. Thus the mean of pairwise differences
    # equals the difference between the two pooled proportions.
    pairs = []
    for stratum in STRATA:
        cell = []
        for pair in sorted(totals[stratum]):
            a, b = (totals[stratum][pair][k] for k in ("A", "B"))
            if not a[1] == b[1] == 15:
                raise ValueError("Неравные знаменатели в паре")
            cell.append(b[0] - a[0])
        if not cell:
            raise ValueError("Пустая страта")
        pairs.append(cell)
    rng = stream(seed, "interval")
    n = sum(map(len, pairs))
    estimates = [
        sum(sum(rng.choices(cell, k=len(cell))) for cell in pairs) / (15 * n)
        for _ in range(RESAMPLES)
    ]
    low, high = np.quantile(estimates, [0.025, 0.975])
    return {
        "estimate": sum(map(sum, pairs)) / (15 * n),
        "low": float(low),
        "high": float(high),
        "pairs": n,
        "resamples": RESAMPLES,
    }


def compare(rows, seed):
    population = Population(rows)
    columns = {
        k: np.array([r[k] for r in rows], dtype=bool) for k in ("A", "B", "A_static", "B_static")
    }
    filters = {
        "warm": lambda r: r["stage"] == "warm",
        "cold": lambda r: r["stage"] == "cold",
        "known_device": lambda r: r["features"]["known_device"],
        "new_device": lambda r: r["features"]["support"] > 0 and not r["features"]["known_device"],
        "new_network": lambda r: r["features"]["network"],
        "unknown_region": lambda r: r["observation"].get("region") is None,
        "shop": lambda r: r["site"] == "shop",
        "office": lambda r: r["site"] == "office",
    }
    subsets = {k: [bool(fn(r)) for r in rows] for k, fn in filters.items()}
    return {
        "ab": {
            arm: population.measure(columns[arm], [r["arm"] == arm for r in rows]) for arm in "AB"
        },
        "replay": {arm: population.measure(columns[arm]) for arm in "AB"},
        "static": {arm: population.measure(columns[arm + "_static"]) for arm in "AB"},
        "login_only": population.measure(columns["B"] & [r["op"] == "login" for r in rows]),
        "delta": paired_interval(rows, seed),
        "slices": {
            k: {arm: population.measure(columns[arm], mask) for arm in "AB"}
            for k, mask in subsets.items()
        },
    }
