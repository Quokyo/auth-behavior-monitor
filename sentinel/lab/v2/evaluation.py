"""Fixed selection rule and paired uncertainty estimates for the second protocol."""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product

import numpy as np

from ..generator import STRATA
from ..metrics import Population
from .data import PAIRS, stream

GRID = range(5, 96, 5)
MEASURES = ("login", "read", "credentials", "session")
METHODS = ("A", "B", "grouped", "shared", "frozen")
REPEATS = 5000
TARGET = 0.85
MIN_DETECT = 0.80
MAX_FALSE = 0.15
TAIL = 0.05 / len(MEASURES)


def priority(choice):
    stats = choice["stats"]
    worst = min(stats[key]["rate"] for key in ("credentials", "session"))
    login, read = (Fraction(stats[k]["false"], stats[k]["total"]) for k in ("login", "read"))
    return (
        max(0, TARGET - worst),
        max(login, read),
        login + read,
        -worst,
        -choice["thresholds"]["login"],
        -choice["thresholds"]["read"],
    )


def certificate(rows, name):
    """Sufficient counts to audit all 361 cutoffs without publishing individual tuning logs."""
    counts = {k: Counter() for k in MEASURES}
    cases = defaultdict(list)
    for row in rows:
        value = row["scores"][name]
        kind = row["truth"]
        if kind == "normal":
            counts[row["op"]][value,] += 1
        else:
            cases[kind, row["subject"], row["sid"]].append(value)
    for (kind, _, _), raw in cases.items():
        counts[kind][tuple(raw)] += 1
    return {k: [[*scores, n] for scores, n in sorted(v.items())] for k, v in counts.items()}


def tune(rows, name):
    sample = Population(rows)
    login = np.asarray([r["op"] == "login" for r in rows])
    raw = np.asarray([r["scores"][name] for r in rows])
    choices = []
    for first, later in product(GRID, repeat=2):
        stats = sample.measure(raw >= np.where(login, first, later))
        choices.append(
            {
                "thresholds": {"login": first, "read": later},
                "stats": stats,
                "passed": all(stats[k]["rate"] >= TARGET for k in ("credentials", "session")),
            }
        )
    return {**min(choices, key=priority), "counts": certificate(rows, name)}


def decisions(rows, tuning):
    for r in rows:
        op = r["op"]
        r["B"] = r["scores"]["B"] >= tuning["B"]["thresholds"][op]


def flags(row, tuning):
    op = row["op"]
    raw = row["scores"]
    return {
        "A": row["A"],
        "B": row["B"],
        "frozen": raw["frozen"] >= 65,
        "grouped": raw["grouped"] >= tuning["grouped"]["thresholds"][op],
        "shared": raw["grouped"] >= tuning["B"]["thresholds"][op],
    }


def pairs(rows):
    by_pair = defaultdict(list)
    for row in rows:
        cell = row["site"], row["mode"], row["stage"]
        by_pair[cell, row["pair"]].append(row)
    ordered = []
    for cell in STRATA:
        names = sorted(pair for s, pair in by_pair if cell == s)
        if len(names) != PAIRS:
            raise ValueError("Недостаточно пар для оценки неопределённости")
        for pair in names:
            batch = by_pair[cell, pair]
            if len(batch) != 62 or Counter(r["arm"] for r in batch) != {"A": 31, "B": 31}:
                raise ValueError("Неполная пара")
            ordered.append(batch)
    if len(ordered) != len(by_pair):
        raise ValueError("Неизвестная страта")
    return ordered


def bootstrap(counts, seed, label):
    n = len(STRATA)
    block = np.asarray(counts, dtype=np.int16).reshape(n, PAIRS, -1)
    rng = stream(seed, label)
    size = REPEATS * n * PAIRS
    indices = np.fromiter((int(rng.random() * PAIRS) for _ in range(size)), dtype=np.int16)
    drawn = block[np.arange(n)[:, None], indices.reshape(REPEATS, n, PAIRS)]
    return drawn.sum(axis=(1, 2), dtype=np.int64)


def at_first_event(visits, scenario):
    first = {}
    for r in visits:
        if r["truth"] == scenario:
            key = r["subject"], r["sid"]
            first.setdefault(key, r["B"])
    return sum(first.values())


def admission(rows, tuning, seed):
    sample = Population(rows)
    stats = sample.measure([r["B"] for r in rows])
    records, counts = [], []
    for batch in pairs(rows):
        stat = Population(batch).measure([r["B"] for r in batch])
        observed = [stat[k]["total"] for k in MEASURES]
        if observed != [30, 8, 6, 6]:
            raise ValueError("Неполные знаменатели проверки допуска")
        record = {k: batch[0][k] for k in ("pair", "site", "mode", "stage")}
        record["login"] = stat["login"]["false"]
        record["read"] = stat["read"]["false"]
        for key in ("credentials", "session"):
            record[key] = stat[key]["detected"]
            record[key + "_delayed"] = record[key] - at_first_event(batch, key)
        records.append(record)
        counts.append([record[k] for k in MEASURES])
    denominator = [stats[k]["total"] for k in MEASURES]
    samples = bootstrap(counts, seed, "admission-interval") / denominator
    bounds = {}
    for i, key in enumerate(MEASURES):
        false = key in ("login", "read")
        quantile = float(np.quantile(samples[:, i], 1 - TAIL if false else TAIL))
        variable = bool(np.ptp(samples[:, i]) > 0)
        bounds[key] = {
            "bound": quantile,
            "limit": MAX_FALSE if false else MIN_DETECT,
            "variable": variable,
            "passed": variable and (quantile <= MAX_FALSE if false else quantile >= MIN_DETECT),
        }
    return {
        "stats": stats,
        "records": records,
        "resamples": REPEATS,
        "pairs": len(records),
        "bounds": bounds,
        "passed": tuning["B"]["passed"] and all(item["passed"] for item in bounds.values()),
    }


def interval(rows, seed):
    counts = []
    for batch in pairs(rows):
        ordinary = [r for r in batch if r["truth"] == "normal" and r["op"] == "login"]
        if Counter(r["arm"] for r in ordinary) != {"A": 15, "B": 15}:
            raise ValueError("Неравные знаменатели")
        counts.append(sum(int(r["B"]) if r["arm"] == "B" else -int(r["A"]) for r in ordinary))
    n = 15 * len(counts)
    low, high = np.quantile(bootstrap(counts, seed, "test-interval") / n, (0.025, 0.975))
    return {
        "estimate": sum(counts) / n,
        "low": float(low),
        "high": float(high),
        "pairs": len(counts),
        "resamples": REPEATS,
    }


def compare(rows, tuning, seed):
    sample = Population(rows)
    complete = [flags(r, tuning) for r in rows]
    incomplete = [
        flags({**r["partial"], "op": r["op"]}, tuning)
        if r["partial"] is not None
        else dict.fromkeys(METHODS, False)
        for r in rows
    ]
    seen = [r["partial"] is not None for r in rows]
    visits, cases = set(), set()
    for r in rows:
        if r["partial"] is not None:
            visits.add((r["subject"], r["sid"]))
            if r["truth"] != "normal":
                cases.add((r["subject"], r["sid"]))
    # Keep the original incident start even when the first event was lost.
    observed = [
        visible if r["truth"] == "normal" else (r["subject"], r["sid"]) in cases
        for r, visible in zip(rows, seen, strict=True)
    ]

    def measure(view, mask=None):
        return {k: sample.measure([v[k] for v in view], mask) for k in METHODS}

    all_events = measure(complete)
    overall = measure(incomplete)
    conditional = measure(incomplete, observed)

    def coverage(visible, total):
        return {"seen": visible, "total": total, "rate": visible / total}

    coverage_report = {
        "events": coverage(sum(seen), len(rows)),
        "visits": coverage(len(visits), len({(r["subject"], r["sid"]) for r in rows})),
    }
    for key in MEASURES:
        coverage_report[key] = coverage(conditional["B"][key]["total"], overall["B"][key]["total"])
    return {
        "ab": {
            arm: sample.measure([r[arm] for r in rows], [r["arm"] == arm for r in rows])
            for arm in "AB"
        },
        "replay": all_events,
        "delta": interval(rows, seed),
        "stress": {
            "coverage": coverage_report,
            "observed": conditional,
            "overall": overall,
            "lost_visits": len({(r["subject"], r["sid"]) for r in rows if r["loss"] == "visit"}),
            "lost_events_in_remaining": sum(r["loss"] == "event" for r in rows),
        },
    }
