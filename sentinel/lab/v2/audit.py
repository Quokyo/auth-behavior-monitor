"""Independent recount of protocol 2 with no dependencies on its simulator or estimators."""

import hashlib
import random
from collections import defaultdict
from itertools import product
from statistics import quantiles

from ..audit import STRATA, checksum, encode, recount, require, same, stratum, verify_test_input
from .reference import REFERENCE

KEYS = ("login", "read", "credentials", "session")
METHODS = ("A", "B", "grouped", "shared", "frozen")
DENOMINATORS = (4320, 1152, 864, 864)


def counters(hits, delayed):
    """Both synthetic incident types have two labelled events spaced 30 seconds apart."""
    answer = {}
    for i, key in enumerate(KEYS):
        n = hits[i]
        total = DENOMINATORS[i]
        stat = {"total": total, "rate": n / total}
        if i < 2:
            stat["false"] = n
        else:
            late = delayed[i - 2]
            early = n - late
            delay = 30 if late > early else 0 if late < early else 15
            stat.update(detected=n, missed=total - n, median_s=float(delay) if n else None)
        answer[key] = stat
    return answer


def tuning(entry):
    source = entry["counts"]
    for i, key in enumerate(KEYS):
        for row in source[key]:
            require(
                len(row) == (2 if i < 2 else 3)
                and all(type(v) is int and 0 <= v <= 100 for v in row[:-1])
                and type(row[-1]) is int
                and row[-1] > 0,
                "Формат частот подбора",
            )
        require(sum(x[-1] for x in source[key]) == DENOMINATORS[i], "Знаменатели подбора")
    options = []
    for first, later in product(range(5, 96, 5), repeat=2):
        hits = [
            sum(n for x, n in source["login"] if x >= first),
            sum(n for x, n in source["read"] if x >= later),
        ]
        late = []
        for key, left in (("credentials", first), ("session", later)):
            hits.append(sum(n for a, b, n in source[key] if a >= left or b >= later))
            late.append(sum(n for a, b, n in source[key] if a < left and b >= later))
        # Integer comparisons avoid floating-point tie breaks. Denominators are fixed.
        fp = hits[0] * 1152, hits[1] * 4320
        worst = min(hits[2:])
        gap = max(0, 85 * 864 - 100 * worst)
        rank = (gap, max(fp), sum(fp), -worst, -first, -later)
        options.append((rank, first, later, hits, late))
    rank, first, later, hits, late = min(options)
    same({"login": first, "read": later}, entry["thresholds"], "tuning.thresholds")
    same(counters(hits, late), entry["stats"], "tuning.stats")
    same(rank[0] == 0, entry["passed"], "tuning.passed")


def resample(blocks, seed, label, size):
    require(set(blocks) == set(STRATA), "Неполный набор страт")
    cells = []
    for s in STRATA:
        require(len(blocks[s]) == 12, "Неполный набор пар")
        cells.append([blocks[s][k] for k in sorted(blocks[s])])
    draw = random.Random(f"ABM-2/{seed}/{label}-interval")
    values = [[] for _ in range(size)]
    for _ in range(5000):
        chosen = [cell[int(draw.random() * 12)] for cell in cells for _ in range(12)]
        for col, terms in enumerate(zip(*chosen, strict=True)):
            values[col].append(sum(terms))
    return values


def gate(result):
    evidence = result["admission"]
    require(evidence["pairs"] == 144 and evidence["resamples"] == 5000, "Параметры допуска")
    blocks = defaultdict(dict)
    hits, delayed = [0] * 4, [0] * 2
    require(len(evidence["records"]) == 144, "Число пар допуска")
    names = set()
    for r in evidence["records"]:
        require(r["pair"] not in names, "Повтор пары")
        names.add(r["pair"])
        group = [r[k] for k in KEYS]
        blocks[stratum(r)][r["pair"]] = group
        for i, n in enumerate(group):
            require(type(n) is int and 0 <= n <= DENOMINATORS[i] // 144, "Счётчик допуска")
            hits[i] += n
            if i >= 2:
                extra = r[KEYS[i] + "_delayed"]
                require(type(extra) is int and 0 <= extra <= n, "Задержанные обнаружения")
                delayed[i - 2] += extra
    same(counters(hits, delayed), evidence["stats"], "admission.stats")
    bounds = {}
    for i, samples in enumerate(resample(blocks, result["seed"], "admission", 4)):
        cuts = quantiles(samples, n=80, method="inclusive")
        value = (cuts[-1] if i < 2 else cuts[0]) / DENOMINATORS[i]
        variable = min(samples) != max(samples)
        bounds[KEYS[i]] = {
            "bound": value,
            "limit": 0.15 if i < 2 else 0.80,
            "variable": variable,
            "passed": variable and (value <= 0.15 if i < 2 else value >= 0.80),
        }
    same(bounds, evidence["bounds"], "admission.bounds")
    passed = result["tuning"]["B"]["passed"] and all(v["passed"] for v in bounds.values())
    same(passed, evidence["passed"], "admission.passed")
    return passed


def interval(rows, seed):
    groups = defaultdict(dict)
    delta = 0
    for r in rows:
        if r["op"] == "login" and r["truth"] == "normal":
            sign = 1 if r["arm"] == "B" else -1
            value = sign * int(r[r["arm"]])
            groups[stratum(r)].setdefault(r["pair"], [0])[0] += value
            delta += value
    draws = resample(groups, seed, "test", 1)[0]
    limits = quantiles(draws, n=40, method="inclusive")
    return {
        "pairs": 144,
        "resamples": 5000,
        "estimate": delta / 2160,
        "low": limits[0] / 2160,
        "high": limits[-1] / 2160,
    }


def decisions(rows, result):
    complete, incomplete = [], []
    seen_cases, seen_visits = set(), set()
    visits_lost, events_lost = 0, 0
    main = result["tuning"]["B"]["thresholds"]
    grouped = result["tuning"]["grouped"]["thresholds"]
    for r in rows:
        if "initial" in r:
            prefix = f"ABM-2/{result['seed']}/test/{r['subject']}/"
            visits = random.Random(prefix + "visit-loss")
            events = random.Random(prefix + "record-loss")
            known = {h["ip"] for h in r["initial"]}
            pending = []
        op = r["op"]
        if op == "login":
            missing = visits.random() < 0.10
            visits_lost += int(missing)
            known.update(pending)
            pending = []
            entries = [None, None]
        loss = "visit" if missing else "event" if events.random() < 0.10 else None
        same(loss, r["loss"], "loss")
        events_lost += int(loss == "event")
        require((r["partial"] is None) == (loss is not None), "Не совпала маска наблюдения")
        for index, (view, target) in enumerate(((r, complete), (r["partial"], incomplete))):
            if view is None:
                target.append(dict.fromkeys(METHODS, False))
                continue
            if index:
                key = r["subject"], r["sid"]
                seen_visits.add(key)
                if r["truth"] != "normal":
                    seen_cases.add(key)
                ip = r["observation"]["ip"]
                require(view["A"] is (op == "login" and ip not in known), "Неполная история A")
                if r["confirmed"]:
                    pending.append(ip)
            raw = view["scores"]
            require(
                set(raw) == {"B", "grouped", "frozen"}
                and all(type(x) is int and 0 <= x <= 100 for x in raw.values()),
                "Балл вне диапазона",
            )
            if op == "login":
                entries[index] = raw
            else:
                login = entries[index]
                features = view["features"]
                same(int(login is None), features["missing_context"], "missing_context")
                for name, field in (("B", "entry_raw"), ("grouped", "grouped_entry_raw")):
                    same(login[name] if login else -1, features[field], field)
            require(view["B"] is (raw["B"] >= main[op]), "Порог B")
            target.append(
                {
                    "A": view["A"],
                    "B": view["B"],
                    "frozen": raw["frozen"] >= 65,
                    "grouped": raw["grouped"] >= grouped[op],
                    "shared": raw["grouped"] >= main[op],
                }
            )
    visible = [
        r["loss"] is None if r["truth"] == "normal" else (r["subject"], r["sid"]) in seen_cases
        for r in rows
    ]
    lost = result["stress"]
    same(visits_lost, lost["lost_visits"], "lost_visits")
    same(events_lost, lost["lost_events_in_remaining"], "lost_events_in_remaining")
    seen = [sum(r["loss"] is None for r in rows), len(seen_visits)]
    return complete, incomplete, visible, seen


def verify(result, rows, artifact=None):
    encode(result)
    same(REFERENCE, result["reference_sha256"], "reference_sha256")
    require(result["protocol"] == 2 and len(rows) == 8928, "Нужен полный журнал второго опыта")
    if artifact is not None:
        require(
            hashlib.sha256(encode(artifact)).hexdigest() == result["model_sha256"],
            "Отпечаток модели",
        )
        same(result["selected"]["thresholds"], artifact["thresholds"], "model.thresholds")
    fingerprints = {k: v["input_sha256"] for k, v in result["splits"].items()}
    require(
        hashlib.sha256(encode(fingerprints)).hexdigest() == result["input_sha256"],
        "Отпечаток входов",
    )
    verify_test_input(rows, fingerprints["test"], size=288, static=False)
    for name in ("B", "grouped"):
        tuning(result["tuning"][name])
    admitted = gate(result)
    same(
        {
            "engine": "cascade",
            "thresholds": result["tuning"]["B"]["thresholds"],
            "eligible": admitted,
        },
        result["selected"],
        "selected",
    )
    complete, partial, visible, seen = decisions(rows, result)
    for arm in "AB":
        flags = [v[arm] for v in complete]
        same(recount(rows, flags, [r["arm"] == arm for r in rows]), result["ab"][arm], "ab." + arm)
    for method in METHODS:
        same(
            recount(rows, [v[method] for v in complete]),
            result["replay"][method],
            "replay." + method,
        )
        alerts = [v[method] for v in partial]
        same(recount(rows, alerts), result["stress"]["overall"][method], "overall." + method)
        observed = recount(rows, alerts, visible)
        same(observed, result["stress"]["observed"][method], "observed." + method)
        if method == "B":
            seen.extend(observed[k]["total"] for k in KEYS)
    for key, observed, total in zip(
        ("events", "visits", *KEYS), seen, (8928, 5184, *DENOMINATORS), strict=True
    ):
        same(
            {"seen": observed, "total": total, "rate": observed / total},
            result["stress"]["coverage"][key],
            "coverage." + key,
        )
    same(interval(rows, result["seed"]), result["delta"], "delta")
    require(checksum(rows) == result["rows_sha256"], "Отпечаток журнала")
    return True
