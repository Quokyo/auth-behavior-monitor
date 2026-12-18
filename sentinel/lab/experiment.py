"""Reproducible protocol 1. The test cohort is generated after the model is locked."""

import hashlib
import json
import platform

import numpy as np
import scipy
import sklearn

from .audit import verify
from .features import COLD, NOISE, timeline
from .generator import accounts
from .inference import point, raw_score
from .metrics import WINDOW, Population, compare
from .training import (
    GRID,
    MAX_DEPTH,
    MAX_FALSE,
    MAX_SAMPLES,
    MIN_DETECT,
    MIN_LEAF,
    TREES,
    choose,
    fit_groups,
    matrix,
    points,
    portable,
    strengths,
)


def canonical(obj):
    return json.dumps(
        obj, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":")
    ).encode()


def digest_rows(rows):
    h = hashlib.sha256()
    for row in rows:
        h.update(canonical(row))
        h.update(b"\n")
    return h.hexdigest()


def describe_split(users):
    events = [row for a in users for row in a.observations]
    at = [row["at"] for row in events]
    history = [r["at"] for a in users for r in a.initial]
    return {
        "accounts": len(users),
        "pairs": len({a.pair for a in users}),
        "events": len(events),
        "start": min(at),
        "end": max(at),
        "history_start": min(history),
        "input_sha256": digest_rows(vars(a) for a in users),
    }


def materialize(users, clusters, include_static=False):
    for a in users:
        working = timeline(a, clusters)
        static = timeline(a, clusters, static=True) if include_static else None
        for i, event in enumerate(a.observations):
            features, cluster, baseline = next(working)
            row = {
                "sid": event["sid"],
                "subject": a.subject,
                "op": event["op"],
                "at": event["at"],
                "truth": a.labels[i],
                "features": features,
            }
            if include_static:
                if i == 0:
                    row["initial"] = a.initial
                fixed, _, frozen_baseline = next(static)
                row.update(
                    site=a.site,
                    mode=a.mode,
                    stage=a.stage,
                    pair=a.pair,
                    arm=a.arm,
                    observation=event,
                    confirmed=a.confirmed[i],
                    A=baseline,
                    A_static=frozen_baseline,
                    cluster=cluster,
                    fixed=fixed,
                    scores={},
                )
            yield row


def verify_export(artifact, reference, rows):
    # Compare every point, including float32 feature coercion at tree branches.
    exported = np.asarray([raw_score(artifact, r["features"]) for r in rows])
    gap = float(np.max(np.abs(exported - reference)))
    if gap > 1e-10 or any(point(x) != point(y) for x, y in zip(exported, reference, strict=True)):
        raise ArithmeticError("Перенос дерева изменил оценку")
    return len(rows)


def cluster_counts(rows):
    cold = sum(r["cluster"] == COLD for r in rows)
    noise = sum(r["cluster"] == NOISE for r in rows)
    return {"cold": cold, "noise": noise, "assigned": len(rows) - cold - noise}


def run(seed=224, revision="unknown"):
    if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
        raise ValueError("Зерно должно быть целым числом от 0 до 2147483647")
    if not isinstance(revision, str) or len(revision) > 128:
        raise ValueError("Укажите строковый идентификатор версии кода")
    training = list(accounts(seed, "train"))
    validation = list(accounts(seed, "validation"))
    splits = {"train": describe_split(training), "validation": describe_split(validation)}
    clusters, groups = fit_groups(training)
    train = list(materialize(training, clusters))
    valid = list(materialize(validation, clusters))
    selected, candidates, fitted = choose(train, valid, clusters, seed)
    for candidate in candidates:
        model, columns = fitted[candidate["engine"]]
        descriptor = {k: candidate[k] for k in ("engine", "threshold", "eligible")}
        converted = portable(model, columns, clusters, descriptor)
        reference = strengths(model, matrix(valid, columns))
        candidate["checked"] = verify_export(converted, reference, valid)
    del training, validation, train, valid, converted
    winner = selected["engine"]
    model, columns = fitted[winner]
    artifact = portable(model, columns, clusters, selected)
    artifact["seed"] = seed
    model_sha256 = hashlib.sha256(canonical(artifact)).hexdigest()

    # No test labels, features or accounts are visible to DBSCAN, the forests or the selector.
    test = list(accounts(seed, "test"))
    splits["test"] = describe_split(test)
    rows = list(materialize(test, clusters, include_static=True))
    groups["test"] = cluster_counts([r for r in rows if "initial" in r])
    groups["test_events"] = cluster_counts(rows)
    population = Population(rows)
    for candidate in candidates:
        engine = candidate["engine"]
        estimator, names = fitted[engine]
        score = points(estimator, matrix(rows, names))
        for row, value in zip(rows, score, strict=True):
            row["scores"][engine] = int(value)
        candidate["test"] = population.measure(score >= candidate["threshold"])
    static = points(model, matrix(rows, columns, kind="fixed"))
    for row, value in zip(rows, static, strict=True):
        del row["fixed"]
        row["raw_static"] = int(value)
        row["B_static"] = row["raw_static"] >= selected["threshold"]
        row["B"] = row["scores"][winner] >= selected["threshold"]
    result = {
        "protocol": 1,
        "seed": seed,
        "revision": revision,
        "versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "scikit_learn": sklearn.__version__,
        },
        "parameters": {
            "trees": TREES,
            "rf_max_depth": MAX_DEPTH,
            "rf_min_leaf": MIN_LEAF,
            "if_max_samples": MAX_SAMPLES,
            "threshold_grid": [GRID.start, GRID.stop - 1],
            "window_s": WINDOW,
            "min_detection": MIN_DETECT,
            "max_false_rate": MAX_FALSE,
        },
        "input_sha256": hashlib.sha256(
            canonical({k: v["input_sha256"] for k, v in splits.items()})
        ).hexdigest(),
        "model_sha256": model_sha256,
        "rows_sha256": digest_rows(rows),
        "splits": splits,
        "clusters": groups,
        "candidates": candidates,
        "selected": selected,
        **compare(rows, seed),
    }
    result["recounted"] = verify(result, rows, artifact)
    return result, artifact, rows
