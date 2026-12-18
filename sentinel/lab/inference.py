"""Pure-data decision trees. Inference uses no pickle or executable estimator objects."""

import math
from struct import Struct

from .features import describe, extract, temporal

FORMAT = "abm-trees-v1"
FLOAT = Struct("f")


def point(value):
    """One integer conversion for validation, exported evidence and live use."""
    return min(100, max(0, math.floor(100 * value + 0.5)))


def normalized(raw, threshold):
    """The detector threshold is the first policy alert boundary, 25 of 100."""
    if raw < threshold:
        return 25 * raw // threshold
    return 25 + 75 * (raw - threshold) // (100 - threshold)


def raw_score(artifact, features):
    # scikit-learn feeds tree traversal with float32, including fractional history rates.
    vector = [FLOAT.unpack(FLOAT.pack(features[k]))[0] for k in artifact["columns"]]
    total = 0.0
    for tree in artifact["trees"]:
        node = tree[0]
        for _ in range(32):
            if not isinstance(node, list):
                total += node
                break
            j, threshold, left, right = node
            node = tree[left if vector[j] <= threshold else right]
        else:
            raise ValueError("Глубина дерева превышает предел формата")
    if artifact["engine"].startswith("if"):
        return 2.0 ** (-total / (len(artifact["trees"]) * artifact["normalizer"]))
    return total / len(artifact["trees"])


def predict(artifact, observation, history, previous=None):
    """No learning on the request path. Inputs use site-local addresses and integer UTC hours."""
    from .v2.scoring import FORMAT as CASCADE_FORMAT
    from .v2.scoring import predict as cascade_predict

    if artifact["format"] == CASCADE_FORMAT:
        return cascade_predict(artifact, observation, history, previous)
    if artifact["format"] != FORMAT:
        raise ValueError("Неизвестный формат модели")
    event, known, prior = temporal(observation, history, previous)
    features, cluster, _ = extract(event, known, prior, artifact["clusters"])
    raw = point(raw_score(artifact, features))
    threshold = artifact["threshold"]
    return {
        "score": normalized(raw, threshold),
        "raw": raw,
        "threshold": threshold,
        "alert": raw >= threshold,
        "cluster": cluster,
        "engine": artifact["engine"],
        "reasons": describe(features),
    }
