"""Fit solely on the training cohort. Choose four fixed methods on validation only."""

import math

import numpy as np
from sklearn.cluster import DBSCAN
from sklearn.ensemble import IsolationForest, RandomForestClassifier

from .features import COLUMNS, EPS, MIN_SAMPLES, NOISE, augmented, profile
from .generator import MODES
from .inference import FORMAT, point
from .metrics import SCENARIOS, Population

ENGINES = ("rf", "rf_dbscan", "if", "if_dbscan")
TREES = 64
MAX_SAMPLES = 256
MAX_DEPTH = 8
MIN_LEAF = 8
MAX_FALSE = 0.30
MIN_DETECT = 0.80
GRID = range(5, 96)


def fit_groups(train):
    warm = [a for a in train if a.initial]
    coordinates = [profile(a.initial) for a in warm]
    fitted = DBSCAN(eps=EPS, min_samples=MIN_SAMPLES, n_jobs=1).fit(coordinates)
    labels = fitted.labels_.tolist()
    count = len(set(labels) - {NOISE})
    clusters = {
        "cores": [[coordinates[int(i)], labels[int(i)]] for i in fitted.core_sample_indices_],
        "count": count,
        "eps": EPS,
        "min_samples": MIN_SAMPLES,
    }

    def composition(k):
        return {
            mode: sum(label == k and a.mode == mode for a, label in zip(warm, labels, strict=True))
            for mode in MODES
        }

    report = {
        **{k: v for k, v in clusters.items() if k != "cores"},
        "profiles": len(warm),
        "noise": labels.count(NOISE),
        "noise_modes": composition(NOISE),
        "groups": [{"id": i, **composition(i)} for i in range(count)],
    }
    return clusters, report


def matrix(rows, columns, kind="features"):
    return np.asarray([[r[kind][col] for col in columns] for r in rows], dtype=np.float32)


def fit(engine, train, clusters, seed):
    columns = augmented(COLUMNS, clusters) if engine.endswith("_dbscan") else list(COLUMNS)
    x = matrix(train, columns)
    y = np.array([r["truth"] != "normal" for r in train], dtype=int)
    if engine.startswith("if"):
        # Clean training cohort for the one-class alternative. No test data or labels.
        model = IsolationForest(
            n_estimators=TREES, max_samples=MAX_SAMPLES, random_state=seed, n_jobs=1
        )
        model.fit(x[y == 0])
    else:
        model = RandomForestClassifier(
            n_estimators=TREES,
            max_depth=MAX_DEPTH,
            min_samples_leaf=MIN_LEAF,
            random_state=seed,
            n_jobs=1,
        )
        model.fit(x, y)
    return model, columns


def strengths(model, x):
    if isinstance(model, IsolationForest):
        return -model.score_samples(x)
    return model.predict_proba(x)[:, 1]


def points(model, x):
    return np.asarray([point(float(p)) for p in strengths(model, x)])


def priority(item):
    stats = item["validation"]
    worst = min(stats[k]["rate"] for k in SCENARIOS)
    login = stats["login"]["rate"]
    read = stats["read"]["rate"]
    # If none qualifies, minimize the worst shortfall, then use the same tie-breaks.
    shortfall = max(0.0, MIN_DETECT - worst, login - MAX_FALSE)
    return (
        shortfall,
        login,
        read,
        -worst,
        item["engine"].endswith("_dbscan"),
        item["nodes"],
        item["engine"],
        -item["threshold"],
    )


def choose(train, validation, clusters, seed):
    population = Population(validation)
    fitted = {}
    candidates = []
    for engine in ENGINES:
        model, columns = fit(engine, train, clusters, seed)
        fitted[engine] = (model, columns)
        scores = points(model, matrix(validation, columns))
        options = []
        nodes = sum(int(t.tree_.node_count) for t in model.estimators_)
        for cut in GRID:
            stats = population.measure(scores >= cut)
            eligible = (
                all(stats[k]["rate"] >= MIN_DETECT for k in SCENARIOS)
                and stats["login"]["rate"] <= MAX_FALSE
            )
            options.append(
                {
                    "engine": engine,
                    "threshold": cut,
                    "eligible": eligible,
                    "validation": stats,
                    "nodes": nodes,
                }
            )
        candidates.append(min(options, key=priority))
    winner = min(candidates, key=priority)
    selection = {k: winner[k] for k in ("engine", "threshold", "eligible")}
    return selection, candidates, fitted


def correction(n):
    if n <= 1:
        return 0.0
    if n == 2:
        return 1.0
    return 2 * (math.log(n - 1) + 0.5772156649015329) - 2 * (n - 1) / n


def portable(model, columns, clusters, selection):
    """JSON leaves contain vote shares (RF) or corrected isolation depths (IF)."""
    anomaly = isinstance(model, IsolationForest)
    trees = []
    for estimator in model.estimators_:
        tree = estimator.tree_
        depths = tree.compute_node_depths()
        nodes = []
        for i in range(tree.node_count):
            left, right = int(tree.children_left[i]), int(tree.children_right[i])
            if left != right:
                nodes.append([int(tree.feature[i]), float(tree.threshold[i]), left, right])
            elif anomaly:
                nodes.append(float(depths[i] - 1) + correction(int(tree.n_node_samples[i])))
            else:
                votes = tree.value[i, 0]
                nodes.append(float(votes[1] / votes.sum()))
        trees.append(nodes)
    return {
        "format": FORMAT,
        **selection,
        "columns": columns,
        "clusters": clusters,
        "trees": trees,
        "normalizer": correction(int(model.max_samples_)) if anomaly else 1.0,
    }
