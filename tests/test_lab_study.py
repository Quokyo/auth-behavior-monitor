import copy
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sentinel.lab import predict, run
from sentinel.lab.audit import verify
from sentinel.lab.experiment import canonical
from sentinel.lab.inference import normalized
from sentinel.lab.metrics import Population
from sentinel.lab.training import ENGINES, priority


@pytest.fixture(scope="module")
def result():
    return run(seed=224, revision="test")


def test_primary_plan_and_recount(result):
    report, artifact, rows = result
    assert report["recounted"] is True
    assert len(rows) == 7440
    assert report["splits"]["validation"]["events"] == 2976
    assert report["splits"]["train"]["end"] < report["splits"]["validation"]["history_start"]
    assert report["splits"]["validation"]["end"] < report["splits"]["test"]["history_start"]
    assert set(ENGINES) == {candidate["engine"] for candidate in report["candidates"]}
    assert all(c["checked"] == 2976 for c in report["candidates"])
    winner = min(report["candidates"], key=priority)
    assert report["selected"]["engine"] == winner["engine"] == artifact["engine"]
    assert report["selected"]["threshold"] == winner["threshold"] == artifact["threshold"]
    assert winner["test"] == report["replay"]["B"]
    assert all(report["ab"][a]["login"]["total"] == 1800 for a in "AB")
    assert report["ab"]["A"]["session"]["detected"] == 0
    assert report["ab"]["A"]["session"]["median_s"] is None
    assert report["login_only"]["session"]["detected"] == 0
    assert report["delta"]["low"] <= report["delta"]["estimate"] <= report["delta"]["high"]
    assert report["delta"]["pairs"] == 120 and report["delta"]["resamples"] == 1000
    assert report["clusters"]["profiles"] == 96
    assert sum(report["clusters"]["test"].values()) == 240
    assert sum(report["clusters"]["test_events"].values()) == len(rows)
    assert canonical(report) and canonical(artifact)


def test_portable_data_matches_dynamic_and_static_decisions(result):
    report, artifact, rows = result
    compact = json.loads(canonical(artifact))
    assert not (
        {"site", "mode", "truth", "arm", "sid", "subject", "pair", "confirmed", "at"}
        & set(artifact["columns"])
    )
    # One complete account from each stratum, in streaming order.
    seen = set()
    for i in range(0, len(rows), 31):
        account = rows[i : i + 31]
        first = account[0]
        cell = (first["site"], first["mode"], first["stage"])
        if cell in seen:
            continue
        seen.add(cell)
        confirmed = list(first["initial"])
        pending = []
        prior = None
        for row in account:
            event = row["observation"]
            if event["op"] == "login":
                prior = None
                confirmed[:0] = reversed(pending)
                pending = []
            pred = predict(compact, event, confirmed, prior)
            assert pred["raw"] == row["scores"][report["selected"]["engine"]]
            assert pred["cluster"] == row["cluster"]
            assert pred["alert"] == row["B"] == (pred["score"] >= 25)
            fixed = predict(compact, event, first["initial"], prior)
            assert fixed["raw"] == row["raw_static"]
            if row["confirmed"]:
                pending.append(event)
            prior = event
    assert len(seen) == 12


def test_tampering_is_detected(result):
    report, artifact, rows = result
    invalid = copy.deepcopy(report)
    invalid["ab"]["A"]["login"]["false"] += 1
    with pytest.raises(ValueError, match="ab.A.login"):
        verify(invalid, rows)
    with pytest.raises(ValueError, match="модели"):
        verify(report, rows, {**artifact, "threshold": -1})
    with pytest.raises(ValueError, match="Правило A"):
        verify(report, [{**rows[0], "A": not rows[0]["A"]}, *rows[1:]])
    with pytest.raises(ValueError):
        verify(report, rows[:-1])
    invalid = copy.deepcopy(report)
    invalid["clusters"]["test"]["noise"] += 1
    with pytest.raises(ValueError, match="clusters.test.noise"):
        verify(invalid, rows)
    with pytest.raises(ValueError, match="Диапазон балла"):
        verify(report, [{**rows[0], "raw_static": 102}, *rows[1:]])
    with pytest.raises(ValueError):
        verify({**report, "extra": float("inf")}, rows)


def test_recount_without_external_dependencies(result, tmp_path):
    report, artifact, rows = result
    export = tmp_path / "export.json"
    export.write_bytes(canonical({"result": report, "rows": rows, "artifact": artifact}))
    script = Path(__file__).parents[1] / "scripts" / "recount.py"
    args = [sys.executable, "-S", "-X", "utf8", str(script), str(export)]
    check = subprocess.run(args, cwd=tmp_path, capture_output=True, check=True)
    assert b"7440" in check.stdout and report["rows_sha256"].encode() in check.stdout
    export.write_text('{"rows":[],"rows":null}', encoding="utf8")
    broken = subprocess.run(args, cwd=tmp_path, capture_output=True, check=False)
    assert broken.returncode == 1


def test_recount_window_and_no_detection():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [
        dict(
            op="read",
            truth="session",
            sid="s1",
            subject="p",
            at=(start + timedelta(seconds=n)).isoformat(),
        )
        for n in (0, 90, 91)
    ]
    test = Population(rows)
    detected = test.measure([False, True, True])["session"]
    assert detected["detected"] == 1 and detected["median_s"] == 90
    missed = test.measure([False, False, True])
    assert missed["session"]["missed"] == 1 and missed["session"]["median_s"] is None
    assert missed["login"]["rate"] is None and missed["credentials"]["rate"] is None


def test_no_tuning_on_held_out_outcomes():
    def candidate(rate, misses, test):
        return {
            "validation": {
                "login": {"rate": rate},
                "read": {"rate": 0.12},
                "credentials": {"rate": 1 - misses},
                "session": {"rate": 0.9},
            },
            "engine": "rf",
            "threshold": 50,
            "nodes": 30,
            "test": test,
        }

    eligible = candidate(0.02, 0.2, {"login": {"rate": 0.81}})
    missed = candidate(0, 0.21, {"login": {"rate": 0}})
    assert priority(eligible) < priority(missed)
    assert priority(eligible) == priority({**eligible, "test": {"arbitrary": 1}})


def test_all_thresholds_are_monotone_and_in_range():
    for threshold in range(5, 96):
        scores = [normalized(x, threshold) for x in range(101)]
        assert scores == sorted(scores)
        assert (
            scores[0] == 0
            and scores[threshold - 1] < 25
            and scores[threshold] == 25
            and scores[-1] == 100
        )


@pytest.mark.parametrize("seed", (-1, True, 2**31, "224"))
def test_invalid_seed(seed):
    with pytest.raises(ValueError):
        run(seed)


def test_defense_summary_keeps_full_export_and_default_json(result, monkeypatch, capsys, tmp_path):
    from scripts import experiment

    report, artifact, rows = result

    def repeat(seed, revision):
        assert seed == 224
        return result

    monkeypatch.setattr(experiment, "run", repeat)
    monkeypatch.setattr(sys, "argv", ["experiment", "--revision", "test"])
    experiment.main()
    assert json.loads(capsys.readouterr().out) == report

    journal, model = tmp_path / "report.json", tmp_path / "model.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "experiment",
            "--brief",
            "--seed",
            "224",
            "--revision",
            "test",
            "--output",
            str(journal),
            "--model",
            str(model),
        ],
    )
    experiment.main()
    text = capsys.readouterr().out
    assert "Протокол 1 · зерно 224" in text
    assert "7 440 событий" in text and "240 аккаунтов" in text
    assert "Подбор на валидации" in text and "Допуск на отдельной группе" not in text
    assert "0/360" in text and "Пересчёт показателей по журналу совпал" in text
    assert len(text.splitlines()) <= 16 and max(map(len, text.splitlines())) <= 90
    median = next(line for line in text.splitlines() if "Задержка при смене" in line)
    assert "—" in median
    assert json.loads(journal.read_text("utf-8")) == {"result": report, "rows": rows}
    assert json.loads(model.read_text("utf-8")) == artifact
