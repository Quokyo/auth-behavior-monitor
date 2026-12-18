"""Pre-registered protocol 2. Open each later split only after freezing the preceding step."""

import hashlib
import platform

import numpy as np
import scipy
import sklearn

from ..experiment import canonical, cluster_counts, describe_split, digest_rows
from ..training import MAX_DEPTH, MIN_LEAF, TREES, fit_groups
from .audit import verify
from .data import P_LOSS, accounts, collect, join_views
from .evaluation import (
    GRID,
    MAX_FALSE,
    MIN_DETECT,
    TAIL,
    TARGET,
    admission,
    compare,
    decisions,
    tune,
)
from .reference import REFERENCE, frozen
from .training import FOLDS, NAMES, export, fit_cascades, score


class Cohorts:
    def __init__(self, seed):
        self.seed = seed
        self.users = set()
        self.pairs = set()
        self.splits = {}
        self.last = ""

    def open(self, split):
        users = accounts(self.seed, split)
        ids = {u.subject for u in users}
        pairs = {u.pair for u in users}
        facts = describe_split(users)
        if (
            len(ids) != 288
            or len(pairs) != 144
            or facts["events"] != 8928
            or facts["history_start"] <= self.last
            or ids & self.users
            or pairs & self.pairs
        ):
            raise ValueError("Нарушена независимость выборок")
        self.last = facts["end"]
        self.users.update(ids)
        self.pairs.update(pairs)
        self.splits[split] = facts
        return users


def sha(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def run(seed=8601, revision="unknown"):
    if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
        raise ValueError("Зерно должно быть целым числом от 0 до 2147483647")
    if not isinstance(revision, str) or len(revision) > 128:
        raise ValueError("Укажите строковый идентификатор версии кода")
    control = frozen()
    data = Cohorts(seed)
    train = data.open("train")
    clusters, groups = fit_groups(train)
    models, fitted = fit_cascades(train, clusters, seed)
    del train

    development, _ = collect(data.open("tuning"), clusters)
    score(development, models)
    tuning = {name: tune(development, name) for name in NAMES}
    exports = {
        name: export(models, name, clusters, tuning[name]["thresholds"], seed, development)
        for name in NAMES
    }
    hashes = {name: sha(artifact) for name, artifact in exports.items()}
    artifact = exports["B"]
    del development, exports

    check, _ = collect(data.open("admission"), clusters)
    score(check, {"B": models["B"]})
    decisions(check, tuning)
    gate = admission(check, tuning, seed)
    del check

    test = data.open("test")
    rows, _ = collect(test, clusters)
    partial, dropped = collect(test, clusters, incomplete=(seed, "test"))
    for view in (rows, partial):
        score(view, models, control)
        decisions(view, tuning)
    join_views(rows, partial, dropped)
    del test, partial, dropped, control, models
    groups["test"] = cluster_counts([r for r in rows if "initial" in r])
    groups["test_events"] = cluster_counts(rows)
    result = {
        "protocol": 2,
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
            "folds": FOLDS,
            "threshold_grid": [GRID.start, GRID.stop - 1, GRID.step],
            "window_s": 90,
            "target_tuning": TARGET,
            "min_detection": MIN_DETECT,
            "max_false_rate": MAX_FALSE,
            "tail": TAIL,
            "loss_probability": P_LOSS,
        },
        "input_sha256": sha({k: v["input_sha256"] for k, v in data.splits.items()}),
        "model_sha256": hashes["B"],
        "grouped_sha256": hashes["grouped"],
        "reference_sha256": REFERENCE,
        "rows_sha256": digest_rows(rows),
        "splits": data.splits,
        "clusters": groups,
        "fitted": fitted,
        "tuning": tuning,
        "admission": gate,
        "selected": {
            "engine": "cascade",
            "thresholds": dict(tuning["B"]["thresholds"]),
            "eligible": gate["passed"],
        },
        **compare(rows, tuning, seed),
    }
    result["recounted"] = verify(result, rows, artifact)
    return result, artifact, rows
