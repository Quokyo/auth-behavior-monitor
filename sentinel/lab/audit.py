"""Independent protocol-1 recount. This path uses no generator, estimator or NumPy."""

import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from datetime import datetime
from itertools import product
from statistics import median, quantiles

STRATA = tuple(product(("shop", "office"), ("regular", "mobile", "remote"), ("cold", "warm")))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def checksum(records):
    digest = hashlib.sha256()
    for record in records:
        digest.update(encode(record) + b"\n")
    return digest.hexdigest()


def same(expected, observed, name):
    if isinstance(expected, dict):
        require(isinstance(observed, dict) and expected.keys() == observed.keys(), f"Поля {name}")
        for key, value in expected.items():
            same(value, observed[key], f"{name}.{key}")
    elif isinstance(expected, float):
        require(
            type(observed) in (float, int)
            and math.isclose(expected, observed, rel_tol=0, abs_tol=1e-12),
            f"{name} расходится с журналом",
        )
    else:
        require(
            type(expected) is type(observed) and observed == expected,
            f"{name} расходится с журналом",
        )


def recount(rows, flags, selected=None):
    """Treat the initial ordinary login of a session incident as a benign login."""
    counts = {"login": [0, 0], "read": [0, 0]}
    cases = {"credentials": defaultdict(list), "session": defaultdict(list)}
    for i, r in enumerate(rows):
        if r["truth"] == "normal":
            if selected is None or selected[i]:
                stat = counts[r["op"]]
                stat[0] += int(flags[i])
                stat[1] += 1
        else:
            key = (r["subject"], r["sid"])
            cases[r["truth"]][key].append((datetime.fromisoformat(r["at"]), i))
    report = {}
    for op, (n, total) in counts.items():
        report[op] = {"false": n, "total": total, "rate": n / total if total else None}
    for kind, events in cases.items():
        delays = []
        total = 0
        for seq in events.values():
            start, index = min(seq)
            if selected is not None and not selected[index]:
                continue
            total += 1
            for at, i in sorted(seq):
                elapsed = (at - start).total_seconds()
                if elapsed <= 90 and flags[i]:
                    delays.append(elapsed)
                    break
        n = len(delays)
        report[kind] = {
            "total": total,
            "detected": n,
            "missed": total - n,
            "rate": n / total if total else None,
            "median_s": float(median(delays)) if n else None,
        }
    return report


def stratum(r):
    return r["site"], r["mode"], r["stage"]


def interval(rows, seed):
    differences = defaultdict(Counter)
    for r in rows:
        if r["truth"] == "normal" and r["op"] == "login":
            sign = 1 if r["arm"] == "B" else -1
            differences[stratum(r)][r["pair"]] += sign * int(r[r["arm"]])
    blocks = [[table[k] for k in sorted(table)] for table in (differences[s] for s in STRATA)]
    require(all(len(b) == 10 for b in blocks), "Ожидалось 10 пар в каждой страте")
    randomizer = random.Random(f"ABM-1/{seed}/interval")
    deltas = []
    for _ in range(1000):
        sampled = sum(b[int(randomizer.random() * 10)] for b in blocks for _ in range(10))
        deltas.append(sampled / 1800)
    limits = quantiles(deltas, n=40, method="inclusive")
    return {
        "pairs": 120,
        "resamples": 1000,
        "low": limits[0],
        "high": limits[-1],
        "estimate": sum(map(sum, blocks)) / 1800,
    }


def verify_test_input(rows, expected, size=240, static=True):
    by_user = defaultdict(list)
    for r in rows:
        by_user[r["subject"]].append(r)
    require(len(by_user) == size, f"Ожидалось {size} аккаунтов")
    pairs = defaultdict(list)
    reconstructed = []
    for subject, batch in by_user.items():
        first = batch[0]
        fixed = {k: first[k] for k in ("pair", "site", "mode", "stage", "arm")}
        require(len(batch) == 31 and first["arm"] in ("A", "B"), "Неполный аккаунт")
        pairs[first["pair"]].append((stratum(first), first["arm"]))
        history = first["initial"]
        require(len(history) == (14 if first["stage"] == "warm" else 0), "Длина исходной истории")
        original = {h["ip"] for h in history}
        known = set(original)
        pending = []
        prior = None
        episodes = defaultdict(list)
        for r in batch:
            require(all(r[k] == v for k, v in fixed.items()), "Изменились условия аккаунта")
            obs = r["observation"]
            at = datetime.fromisoformat(r["at"])
            require(prior is None or at > prior, "Нарушена хронология")
            prior = at
            require(
                all(r[k] == obs[k] for k in ("sid", "op", "at")) and at.hour == obs["hour"],
                "Разные наблюдения",
            )
            require(type(r["confirmed"]) is bool, "Некорректное подтверждение")
            login = r["op"] == "login"
            if login:
                known.update(pending)
                pending = []
            require(r["A"] is (login and obs["ip"] not in known), "Правило A")
            if static:
                require(
                    r["A_static"] is (login and obs["ip"] not in original), "Статичное правило A"
                )
            if r["confirmed"]:
                pending.append(obs["ip"])
            episodes[r["sid"]].append((r["op"], r["truth"]))
        require(
            Counter(map(tuple, episodes.values()))
            == {
                (("login", "normal"),): 8,
                (("login", "normal"), ("read", "normal")): 4,
                (("login", "credentials"), ("read", "credentials")): 3,
                (("login", "normal"), ("read", "session"), ("read", "session")): 3,
            },
            "Нарушен состав эпизодов",
        )
        reconstructed.append(
            {
                **fixed,
                "subject": subject,
                "initial": history,
                "observations": [row["observation"] for row in batch],
                "labels": [row["truth"] for row in batch],
                "confirmed": [row["confirmed"] for row in batch],
            }
        )
    require(len(pairs) == size // 2, "Нарушено число пар")
    for pair in pairs.values():
        require(
            len(pair) == 2 and pair[0][0] == pair[1][0] and {p[1] for p in pair} == {"A", "B"},
            "Назначение внутри пары",
        )
    require(checksum(reconstructed) == expected, "Отпечаток тестовых входов")


def verify(result, rows, artifact=None):
    """Fail closed on incomplete rows, non-finite numbers or altered counters."""
    encode(result)  # Reject a non-finite value even in descriptive metadata.
    require(result["protocol"] == 1 and len(rows) == 7440, "Нужен полный журнал первого протокола")
    if artifact is not None:
        require(
            hashlib.sha256(encode(artifact)).hexdigest() == result["model_sha256"],
            "Отпечаток модели",
        )
        for name in ("engine", "threshold", "eligible"):
            same(result["selected"][name], artifact[name], "model." + name)
    by_split = {k: v["input_sha256"] for k, v in result["splits"].items()}
    require(
        hashlib.sha256(encode(by_split)).hexdigest() == result["input_sha256"], "Отпечаток входов"
    )
    verify_test_input(rows, by_split["test"])
    gate = result["selected"]
    engines = {c["engine"]: c for c in result["candidates"]}
    require(
        len(result["candidates"]) == 4 and set(engines) == {"rf", "rf_dbscan", "if", "if_dbscan"},
        "Состав кандидатов",
    )
    for row in rows:
        scores = row["scores"]
        require(
            set(scores) == set(engines)
            and all(
                type(v) is int and 0 <= v <= 100 for v in [row["raw_static"], *scores.values()]
            ),
            "Диапазон балла",
        )
    for label, series in (("test", [r for r in rows if "initial" in r]), ("test_events", rows)):
        counts = Counter(r["cluster"] for r in series)
        require(
            all(type(k) is int and -2 <= k < result["clusters"]["count"] for k in counts),
            "Номер группы",
        )
        same(
            {
                "cold": counts[-2],
                "noise": counts[-1],
                "assigned": len(series) - counts[-2] - counts[-1],
            },
            result["clusters"][label],
            "clusters." + label,
        )
    for candidate in engines.values():
        method = candidate["engine"]
        cut = candidate["threshold"]
        require(type(cut) is int and 5 <= cut <= 95, "Диапазон порога")
        stats = candidate["validation"]
        eligible = (
            stats["credentials"]["rate"] >= 0.8
            and stats["session"]["rate"] >= 0.8
            and stats["login"]["rate"] <= 0.30
        )
        require(eligible is candidate["eligible"], "Критерий допуска")
        decisions = [r["scores"][method] >= cut for r in rows]
        same(recount(rows, decisions), candidate["test"], method)
    require(
        all(engines[gate["engine"]][k] == gate[k] for k in ("threshold", "eligible")),
        "Выбор порога",
    )
    for r in rows:
        require(r["B"] is (r["scores"][gate["engine"]] >= gate["threshold"]), "Решение B")
        require(r["B_static"] is (r["raw_static"] >= gate["threshold"]), "Статичное решение B")
    slices = {
        "shop": [r["site"] == "shop" for r in rows],
        "office": [r["site"] == "office" for r in rows],
        "warm": [r["stage"] == "warm" for r in rows],
        "cold": [r["stage"] == "cold" for r in rows],
        "known_device": [bool(r["features"]["known_device"]) for r in rows],
        "new_device": [
            r["features"]["support"] > 0 and not r["features"]["known_device"] for r in rows
        ],
        "new_network": [bool(r["features"]["network"]) for r in rows],
        "unknown_region": [r["observation"]["region"] is None for r in rows],
    }
    for arm in "AB":
        flags = [r[arm] for r in rows]
        subset = [r["arm"] == arm for r in rows]
        same(recount(rows, flags, subset), result["ab"][arm], "ab." + arm)
        same(recount(rows, flags), result["replay"][arm], "replay." + arm)
        same(
            recount(rows, [r[arm + "_static"] for r in rows]),
            result["static"][arm],
            "static." + arm,
        )
        for key, mask in slices.items():
            same(recount(rows, flags, mask), result["slices"][key][arm], key + "." + arm)
    only = [r["op"] == "login" and r["B"] for r in rows]
    same(recount(rows, only), result["login_only"], "login_only")
    same(interval(rows, result["seed"]), result["delta"], "delta")
    require(checksum(rows) == result["rows_sha256"], "Отпечаток журнала")
    return True
