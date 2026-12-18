"""Deployable two-stage RF using only immutable entry and read trees."""

from ..features import describe, extract, temporal
from ..inference import normalized, point, raw_score

FORMAT = "abm-cascade-v2"


def context(event, known, prior):
    if not prior or prior["sid"] != event["sid"]:
        return None
    if prior["op"] == "login":
        return prior
    candidate = prior.get("entry")
    if not candidate or candidate["op"] != "login" or candidate["sid"] != event["sid"]:
        return None
    _, _, login = temporal(event, known, candidate)
    if login and prior.get("at") and login.get("at"):
        _, _, login = temporal(prior, (), login)
    return login


def predict(artifact, observation, history, previous=None):
    event, known, prior = temporal(observation, history, previous)
    known = [row for row in known if row["sid"] != event["sid"]]
    clusters = artifact["clusters"]
    features, cluster, _ = extract(event, known, prior, clusters)
    operation = "login" if event["op"] == "login" else "read"
    if operation == "read":
        entry = context(event, known, prior)
        features["missing_context"] = int(entry is None)
        raw = -1
        if entry:
            entry, past_history, _ = temporal(entry, known, None)
            past, _, _ = extract(entry, past_history, None, clusters)
            raw = point(raw_score(artifact["login"], past))
        key = "entry_raw" if artifact["engine"] == "cascade" else "grouped_entry_raw"
        features[key] = raw
    raw = point(raw_score(artifact[operation], features))
    threshold = artifact["thresholds"][operation]
    reasons = describe(features)
    if features.get("missing_context"):
        reasons.append("Вход в этот сеанс не наблюдался")
    return {
        "score": normalized(raw, threshold),
        "raw": raw,
        "threshold": threshold,
        "alert": raw >= threshold,
        "engine": artifact["engine"],
        "cluster": cluster,
        "reasons": reasons,
    }
