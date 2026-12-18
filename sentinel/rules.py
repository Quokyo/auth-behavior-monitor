"""Pure functions. All session and IP references here are site-specific pseudonyms."""

from bisect import bisect_right

SITES = ("shop", "office")
ACTIONS = ("allow", "notice", "challenge", "deny")
OPS = ("login", "read", "order", "address", "document", "password", "logout")
TITLES = {
    "device": "Новый тип устройства",
    "os": "Другая ОС",
    "browser": "Новый браузер",
    "region": "Новый регион",
    "network": "Другая сеть",
    "ip": "Изменился IP",
    "hour": "Необычное время",
    "handoff": "Устройство и сеть сменились внутри сеанса",
    "failed": "Ошибки при входе",
    "cold": "Недостаточно истории",
}


WEIGHTS = {
    "device": 18,
    "os": 15,
    "browser": 10,
    "region": 25,
    "network": 18,
    "ip": 5,
    "hour": 16,
    "handoff": 50,
    "failed": 32,
    "cold": 8,
}


def contributions(features):
    """Keep the same order as the reported reasons and omit inactive flags."""
    return {key: WEIGHTS[key] * value for key, value in features.items() if value}


def defaults(site):
    if site not in SITES:
        raise ValueError("Неизвестный сайт")
    soft = site == "shop"
    matrix = {}
    for op in OPS[:-1]:
        sensitive = op in ("document", "address", "password", "order")
        fallback = (
            "deny"
            if site == "office" and op == "password"
            else "challenge"
            if sensitive or not soft
            else "allow"
        )
        matrix[op] = ["allow", "notice", "challenge", "deny", fallback]
        if sensitive:
            matrix[op][1] = "challenge"
    return {"mode": "observe" if soft else "active", "thresholds": [25, 50, 80], "matrix": matrix}


def validate(p):
    def require(ok):
        if not ok:
            raise ValueError("Проверьте режим, границы и все действия")

    require(type(p) is dict and set(p) == {"mode", "thresholds", "matrix"})
    require(p["mode"] in ("observe", "active"))
    t = p["thresholds"]
    require(
        type(t) is list
        and len(t) == 3
        and all(type(n) is int for n in t)
        and 0 < t[0] < t[1] < t[2] <= 100
    )
    m = p["matrix"]
    require(type(m) is dict and set(m) == set(OPS[:-1]))
    for row in m.values():
        require(type(row) is list and len(row) == 5 and all(v in ACTIONS for v in row))
    return p


def band(score, thresholds):
    return bisect_right(thresholds, score)


def respond(policy, op, score):
    if op == "logout":
        return "allow"
    if not policy:
        return "deny"
    action = policy["matrix"][op][4 if score is None else band(score, policy["thresholds"])]
    if score is not None and policy["mode"] == "observe" and action != "allow":
        return "notice"
    return action


def evaluate(e, history):
    """history contains earlier trusted observations only, newest first."""

    def known(k):
        return {h[k] for h in history if h.get(k)}

    def changed(k):
        return int(bool(e.get(k) and known(k) and e[k] not in known(k)))

    f = {k: changed(k) for k in ("device", "os", "browser", "region", "network", "ip")}
    f["cold"] = int(not history)
    f["hour"] = int(
        bool(history)
        and min(min(abs(h["hour"] - e["hour"]), 24 - abs(h["hour"] - e["hour"])) for h in history)
        >= 5
    )
    prior = next((h for h in history if h["sid"] == e["sid"]), None)
    f["handoff"] = int(
        bool(
            prior
            and e["op"] != "login"
            and prior["network"] != e["network"]
            and any(prior[k] != e[k] for k in ("device", "browser", "os"))
        )
    )
    f["failed"] = int(e.get("failures", 0) >= 3)
    score = min(100, sum(contributions(f).values()))
    return {
        "score": score,
        "features": f,
        "baseline": e["op"] == "login" and e["ip"] not in known("ip"),
        "reasons": [TITLES[k] for k, v in f.items() if v],
    }


def safe_fallback(op):
    return "allow" if op == "logout" else "deny"
