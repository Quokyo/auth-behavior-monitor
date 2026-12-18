"""Account-wise cross-fitting, complete/incomplete training views and fixed controls."""

import hashlib

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GroupKFold

from ..experiment import canonical, materialize, verify_export
from ..features import COLD, COLUMNS, NOISE, PROFILE, augmented, group
from ..generator import accounts as first_accounts
from ..training import (
    MAX_DEPTH,
    MIN_LEAF,
    TREES,
    fit,
    fit_groups,
    matrix,
    points,
    portable,
    strengths,
)
from .data import collect
from .scoring import FORMAT

FOLDS = 5
NAMES = ("B", "grouped")
ENTRY = {"B": "entry_raw", "grouped": "grouped_entry_raw"}
REFERENCE = "ba1c594224d5f8e188364c51d1942368dbbaf506cdd4d9be07b6fbba436e002e"


def frozen():
    """Reconstruct only the published v1 winner on its own original training set."""
    users = list(first_accounts(224, "train"))
    clusters, _ = fit_groups(users)
    rows = list(materialize(users, clusters))
    estimator, columns = fit("rf", rows, clusters, 224)
    winner = {"engine": "rf", "threshold": 65, "eligible": True}
    trees = portable(estimator, columns, clusters, winner)
    trees["seed"] = 224
    if hashlib.sha256(canonical(trees)).hexdigest() != REFERENCE:
        raise ValueError("Не удалось воспроизвести замороженную модель первого опыта")
    return estimator, columns


def fit_rf(rows, columns, seed):
    forest = RandomForestClassifier(
        n_estimators=TREES,
        max_depth=MAX_DEPTH,
        min_samples_leaf=MIN_LEAF,
        random_state=seed,
        n_jobs=1,
    )
    labels = [int(row["truth"] != "normal") for row in rows]
    forest.fit(matrix(rows, columns), labels)
    return forest, columns


def columns_for(name, clusters):
    return augmented(COLUMNS, clusters) if name == "grouped" else list(COLUMNS)


def regroup(rows, clusters):
    """No full-cohort cluster identity or geometry may enter the held-out login forest."""
    converted = []
    for r in rows:
        f = r["features"]
        curve = None if f["short_profile"] else [f[k] for k in PROFILE]
        label = group(curve, clusters)
        sub = {k: f[k] for k in COLUMNS}
        sub.update(short_profile=int(label == COLD), outside=int(label == NOISE))
        for k in range(clusters["count"]):
            sub[f"cluster_{k}"] = int(label == k)
        converted.append({"features": sub, "truth": r["truth"]})
    return converted


def folds(users, rows):
    groups = np.asarray([r["subject"] for r in rows])
    used = set()
    for inside, outside in GroupKFold(n_splits=FOLDS).split(rows, groups=groups):
        fit_ids = set(groups[inside])
        held = set(groups[outside])
        if fit_ids & held or used & held:
            raise ValueError("Один аккаунт попал в разные части обучения")
        used.update(held)
        warm = [u for u in users if u.subject in fit_ids]
        train = [rows[i] for i in inside if rows[i]["op"] == "login"]
        target = [rows[i] for i in outside if rows[i]["op"] == "login"]
        yield warm, train, target
    if used != {u.subject for u in users}:
        raise ValueError("Одна из групп обучения не была отложена")


def attach_entry(reads, names=NAMES):
    for row in reads:
        entry = row.pop("_entry")
        for key in names:
            row["features"][ENTRY[key]] = entry["scores"][key] if entry else -1


def fit_cascades(users, clusters, seed):
    rows, _ = collect(users, clusters)
    partial, dropped = collect(users, clusters, incomplete=(seed, "train"))
    rows.extend(partial)
    logins = [r for r in rows if r["op"] == "login"]
    reads = [r for r in rows if r["op"] == "read"]
    sizes = []
    for training, observed, held in folds(users, rows):
        subgroups, _ = fit_groups(training)
        sizes.append(len(users) - len(training))
        for name in NAMES:
            inside = regroup(observed, subgroups) if name == "grouped" else observed
            outside = regroup(held, subgroups) if name == "grouped" else held
            model, columns = fit_rf(inside, columns_for(name, subgroups), seed)
            raw = points(model, matrix(outside, columns))
            for login, value in zip(held, raw, strict=True):
                login["scores"][name] = int(value)
    if any(set(row["scores"]) != set(NAMES) for row in logins):
        raise ValueError("Не хватает отложенных оценок входа")
    attach_entry(reads)
    models = {}
    for name in NAMES:
        columns = columns_for(name, clusters)
        models[name] = {
            "login": fit_rf(logins, columns, seed),
            "read": fit_rf(reads, [*columns, ENTRY[name], "missing_context"], seed),
        }
    return models, {
        "fold_accounts": sizes,
        "login": len(logins),
        "read": len(reads),
        "partial_events": len(partial),
        "dropped": len(dropped),
        "missing_entries": sum(r["features"]["missing_context"] for r in reads),
    }


def score(rows, models, reference=None):
    for operation in ("login", "read"):
        selected = [r for r in rows if r["op"] == operation]
        if operation == "read":
            attach_entry(selected, models)
        for name, cascade in models.items():
            forest, columns = cascade[operation]
            raw = points(forest, matrix(selected, columns))
            for row, value in zip(selected, raw, strict=True):
                row["scores"][name] = int(value)
    if reference:
        forest, columns = reference
        raw = points(forest, matrix(rows, columns))
        for row, value in zip(rows, raw, strict=True):
            row["scores"]["frozen"] = int(value)


def export(models, name, clusters, thresholds, seed, tuning):
    artifact = {
        "format": FORMAT,
        "engine": "cascade" if name == "B" else "cascade_dbscan",
        "clusters": clusters,
        "seed": seed,
        "thresholds": dict(thresholds),
    }
    checked = 0
    for op, (forest, columns) in models[name].items():
        selected = [r for r in tuning if r["op"] == op]
        tree = portable(forest, columns, {}, {"engine": "rf"})
        reference = strengths(forest, matrix(selected, columns))
        checked += verify_export(tree, reference, selected)
        artifact[op] = {k: tree[k] for k in ("engine", "columns", "trees")}
    if checked != len(tuning):
        raise ValueError("Неполная проверка экспорта")
    return artifact
