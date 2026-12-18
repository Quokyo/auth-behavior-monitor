"""Regression and independence checks for the pre-registered second experiment."""

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from sentinel.lab import predict, run_v2
from sentinel.lab.experiment import canonical, describe_split
from sentinel.lab.generator import accounts as first_accounts
from sentinel.lab.v2 import audit
from sentinel.lab.v2.data import accounts, collect
from sentinel.lab.v2.evaluation import priority
from sentinel.lab.v2.reference import REFERENCE, frozen
from sentinel.lab.v2.scoring import context
from sentinel.lab.v2.training import folds


@pytest.fixture(scope="module")
def result():
    return run_v2(revision="test")


def test_at_most_one_held_out_prediction_per_profile():
    train = accounts(8601, "train")
    empty = {"count": 0, "cores": [], "eps": 0.26}
    ordinary, _ = collect(train, empty)
    partial, losses = collect(train, empty, incomplete=(8601, "train"))
    assert len(ordinary) == len(partial) + len(losses) == 8928
    seen = set()
    for fitted, inputs, targets in folds(train, ordinary + partial):
        omitted = {r["subject"] for r in targets}
        assert not omitted & seen
        assert not omitted & {r["subject"] for r in inputs}
        assert not omitted & {profile.subject for profile in fitted}
        assert sum(len(u.initial) == 14 for u in fitted) < 144
        seen.update(omitted)
    assert seen == {u.subject for u in train}


def test_distinct_accounts_times_and_locked_control(result):
    report, artifact, rows = result
    assert report["recounted"] and len(rows) == 8928
    assert report["reference_sha256"] == REFERENCE
    assert sum(report["fitted"]["fold_accounts"]) == 288
    assert report["fitted"]["missing_entries"] > 0
    assert artifact["thresholds"] == report["selected"]["thresholds"]
    previous_end = ""
    for split in ("train", "tuning", "admission", "test"):
        data = report["splits"][split]
        assert data["accounts"] == 288 and data["pairs"] == 144 and data["events"] == 8928
        assert previous_end < data["history_start"] < data["start"] < data["end"]
        previous_end = data["end"]
    first = list(first_accounts(224, "test"))
    assert {u.subject for u in first}.isdisjoint(r["subject"] for r in rows)
    first_dates = describe_split(first)
    assert first_dates["history_start"] > report["splits"]["admission"]["end"]
    assert first_dates["end"] < report["splits"]["test"]["history_start"]
    for op in ("login", "read"):
        assert not {
            "subject",
            "site",
            "at",
            "sid",
            "arm",
            "truth",
            "confirmed",
            "mode",
            "op",
            "previous_op",
            "stage",
            "pair",
            "grouped_entry_raw",
            "outside",
            "short_profile",
        } & set(artifact[op]["columns"])
        assert ("entry_raw" in artifact[op]["columns"]) == (op == "read")
        assert ("missing_context" in artifact[op]["columns"]) == (op == "read")
        assert len(artifact[op]["trees"]) == 64


def test_gate_and_paired_interval(result):
    report, _, _ = result
    gate = report["admission"]
    tuning = report["tuning"]
    assert report["selected"]["thresholds"] == tuning["B"]["thresholds"]
    assert set(gate["bounds"]) == {"login", "read", "session", "credentials"}
    for kind, bound in gate["bounds"].items():
        ok = bound["bound"] <= 0.15 if kind in ("login", "read") else bound["bound"] >= 0.80
        assert bound["passed"] == (ok and bound["variable"])
    expected = all(v["passed"] for v in gate["bounds"].values()) and tuning["B"]["passed"]
    assert report["selected"]["eligible"] == gate["passed"] == expected
    assert gate["resamples"] == report["delta"]["resamples"] == 5000
    assert gate["pairs"] == report["delta"]["pairs"] == len(gate["records"]) == 144
    assert all(report["ab"][a]["login"]["total"] == 2160 for a in "AB")
    gap = report["ab"]["B"]["login"]["rate"] - report["ab"]["A"]["login"]["rate"]
    assert gap == pytest.approx(report["delta"]["estimate"], abs=1e-12)
    if tuning["B"]["thresholds"] == tuning["grouped"]["thresholds"]:
        assert report["replay"]["grouped"] == report["replay"]["shared"]


def test_dropouts_do_not_disappear_from_end_to_end_metrics(result):
    report, _, rows = result
    stress = report["stress"]
    coverage = stress["coverage"]
    assert coverage["events"]["seen"] == sum(r["loss"] is None for r in rows)
    assert coverage["visits"]["total"] == 5184
    assert coverage["events"]["total"] == 8928
    assert stress["lost_events_in_remaining"] > 0 and stress["lost_visits"] > 0
    for kind in ("credentials", "session"):
        assert 0 < coverage[kind]["seen"] < coverage[kind]["total"] == 864
        for method in ("A", "B", "grouped", "shared", "frozen"):
            observed = stress["observed"][method][kind]
            overall = stress["overall"][method][kind]
            assert observed["detected"] == overall["detected"]
            assert overall["missed"] - observed["missed"] == 864 - coverage[kind]["seen"]
            assert observed["median_s"] == overall["median_s"]
            assert observed["rate"] >= overall["rate"]


@pytest.mark.parametrize("partial", [False, True])
def test_exported_predictions_with_and_without_context(result, partial):
    _, model, rows = result
    portable = json.loads(canonical(model))
    missing = 0
    checked = 0
    cells = set()
    for index in range(0, len(rows), 31):
        account = rows[index : index + 31]
        first = account[0]
        cell = first["site"], first["mode"], first["stage"]
        if cell in cells:
            continue
        cells.add(cell)
        history, pending = list(first["initial"]), []
        for r in account:
            event = r["observation"]
            if r["op"] == "login":
                history[:0] = reversed(pending)
                pending = []
                previous = entry = None
            expected = r["partial"] if partial else r
            if expected is None:
                continue
            if r["op"] == "login":
                entry = event
            elif entry is None:
                missing += 1
                assert expected["features"]["entry_raw"] == -1
            hit = predict(portable, event, history, previous)
            assert hit["raw"] == expected["scores"]["B"]
            assert hit["threshold"] == portable["thresholds"][r["op"]]
            assert hit["alert"] == expected["B"] == (hit["score"] >= 25)
            assert hit["cluster"] == expected["cluster"]
            previous = {**event, "entry": entry}
            if r["confirmed"]:
                pending.append(event)
            checked += 1
    assert len(cells) == 12
    assert 0 < checked <= 12 * 31
    assert (missing > 0) == partial


def test_ignore_cross_user_entry_and_future_read(result):
    _, _, rows = result
    login, read, last = next(
        (a, b, c)
        for a, b, c in zip(rows, rows[1:], rows[2:], strict=False)
        if a["op"] == "login" and b["truth"] == c["truth"] == "session" and a["sid"] == c["sid"]
    )
    event = {**last["observation"], "subject": last["subject"]}
    entry = {**login["observation"], "subject": last["subject"]}
    previous = {**read["observation"], "entry": entry}
    assert context(event, [], previous) == entry
    assert context(event, [], {**previous, "entry": {**entry, "subject": "other"}}) is None
    assert context(event, [], {**previous, "entry": {**entry, "sid": "other"}}) is None
    assert context(event, [], {**previous, "entry": {**entry, "at": event["at"]}}) is None


def test_threshold_rule_and_fallback_order():
    def candidate(login, read, detected, first=40, later=70):
        return {
            "stats": {
                "login": {"false": login, "total": 100},
                "read": {"false": read, "total": 100},
                "credentials": {"rate": detected},
                "session": {"rate": 0.91},
            },
            "thresholds": {"login": first, "read": later},
        }

    assert priority(candidate(11, 12, 0.85)) < priority(candidate(0, 0, 0.84))
    assert priority(candidate(12, 12, 0.85)) < priority(candidate(1, 13, 0.86))
    assert priority(candidate(8, 12, 0.85)) < priority(candidate(9, 12, 0.86))
    assert priority(candidate(8, 12, 0.86)) < priority(candidate(8, 12, 0.85))
    assert priority(candidate(8, 12, 0.86, 45, 70)) < priority(candidate(8, 12, 0.86, 40, 75))
    assert priority(candidate(12, 12, 0.83)) < priority(candidate(0, 0, 0.82))


def test_audit_catches_changed_cutoff_admission_or_missing_login(result):
    report, _, rows = result
    changed = copy.deepcopy(report["tuning"]["B"])
    changed["thresholds"]["read"] += 5
    with pytest.raises(ValueError, match="tuning.thresholds"):
        audit.tuning(changed)
    corrupted = copy.deepcopy(report)
    corrupted["admission"]["bounds"]["read"]["bound"] += 0.01
    with pytest.raises(ValueError, match="admission.bounds"):
        audit.gate(corrupted)
    forged = list(rows)
    i = next(i for i, r in enumerate(rows) if r["loss"])
    forged[i] = {**rows[i], "loss": None}
    with pytest.raises(ValueError, match="loss"):
        audit.decisions(forged, report)


def test_separate_cli_recovers_all_decisions(result, tmp_path):
    report, artifact, rows = result
    path = tmp_path / "events.json"
    trees = tmp_path / "model.json"
    path.write_bytes(canonical({"result": report, "rows": rows}))
    trees.write_bytes(canonical(artifact))
    script = Path(__file__).parents[1] / "scripts" / "recount.py"
    args = [sys.executable, "-S", "-X", "utf8", str(script), str(path), "--model", str(trees)]
    check = subprocess.run(args, cwd=tmp_path, capture_output=True, check=True)
    assert b"8928" in check.stdout and report["rows_sha256"].encode() in check.stdout


def test_fixed_control_has_the_original_fingerprint_and_rejects_tampering(tmp_path):
    source = frozen()
    assert source["engine"] == "rf" and source["threshold"] == 65 and source["seed"] == 224
    path = tmp_path / "model.json"
    path.write_bytes(canonical(source))
    assert frozen(path) == source
    for target in ("columns", "threshold", "tree"):
        changed = copy.deepcopy(source)
        if target == "columns":
            changed["columns"].reverse()
        elif target == "threshold":
            changed["threshold"] = 64
        else:
            changed["trees"][0][0][1] += 0.1
        path.write_bytes(canonical(changed))
        with pytest.raises(ValueError, match="отпечаток"):
            frozen(path)
    path.write_text('{"threshold":5,"threshold":65}', encoding="utf-8")
    with pytest.raises(ValueError, match="Повтор поля"):
        frozen(path)


def test_control_reproduces_original_holdout_counts(result):
    report, _, rows = result
    expected = report["replay"]["frozen"]
    assert (expected["login"]["false"], expected["read"]["false"]) == (31, 247)
    assert (expected["credentials"]["detected"], expected["session"]["detected"]) == (634, 775)
    with pytest.raises(ValueError, match="reference_sha256"):
        audit.verify({**report, "reference_sha256": "0" * 64}, rows)


def test_brief_report_explains_admission_separately_from_test(result):
    from scripts.experiment import brief

    report, _, _ = result
    text = brief(report)
    assert "Протокол 2 · зерно 8601" in text
    assert "8 928 событий" in text and "288 аккаунтов" in text
    assert "вход 15" in text and "чтение 70" in text
    assert "Допуск на отдельной группе не пройден" in text
    assert "Подбор на валидации" not in text
    for group in ("A", "B"):
        for name in ("login", "read", "credentials", "session"):
            item = report["ab"][group][name]
            assert f"{item.get('false', item.get('detected'))}/{item['total']}" in text
    assert "0 с" in text and "—" in text
    assert "не блокирует" in text
    assert len(text.splitlines()) <= 16 and max(map(len, text.splitlines())) <= 90
    failed = brief({**report, "recounted": False})
    assert "Пересчёт показателей по журналу совпал" not in failed
