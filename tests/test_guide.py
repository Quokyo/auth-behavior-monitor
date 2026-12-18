import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import guide, lesson
from sentinel import rules


def test_practice_examples_and_two_different_totals():
    cases = guide.table()
    assert len(cases) == 290
    for key, (_, _, risk, shop, office) in zip(
        ["first-0-0", "login-1-0", "read-2-7"], lesson.walkthrough(), strict=True
    ):
        score, raw, names, actions, baseline, _ = cases[key]
        assert score == risk["score"]
        assert names == list(rules.contributions(risk["features"]))
        assert [shop, office] == actions
        assert baseline is (None if key.startswith("read") else True)
    assert cases["read-2-7"][:2] == [100, 116]
    assert cases["read-2-15"][:2] == [100, 141]
    for key, (score, raw, names, actions, baseline, band) in cases.items():
        assert raw == sum(rules.WEIGHTS[name] for name in names)
        assert score == min(100, raw)
        assert band == rules.band(score, rules.defaults("office")["thresholds"])
        op = "read" if key.startswith("read") else "login"
        assert actions == [rules.respond(rules.defaults(site), op, score) for site in rules.SITES]
        assert (baseline is None) == (op == "read")


def test_guide_shows_the_actual_code_and_published_denominators():
    book = guide.content()
    assert len(book["schedule"]) == 7
    assert len(book["profiles"]) == 5
    assert len(book["route"]) == 11
    assert len(book["gate"]) == 4
    assert [row[-1] for row in book["gate"]].count("Выполнено") == 2
    assert book["proof"][0][0][2].startswith("21/1 800")
    assert book["proof"][1][3][2].startswith("388/432")
    for item in book["route"]:
        lines = (guide.ROOT / item["path"]).read_text("utf-8").splitlines()
        i = item["line"] - 1
        assert item["code"] == lines[i : i + len(item["code"])]
    lesson_step = book["route"][-1]
    assert lesson_step["code"][0].strip() == "risk = rules.evaluate(event, history)"
    assert lesson_step["code"][-1].strip() == "yield title, event, risk, at_shop, at_office"
    assert all(key in lesson_step["text"] for key in ("F9", "F5", "F11", "yield"))
    assert book["fallback"][0][1:] == [["allow", "challenge"], ["deny", "deny"]]
    assert book["fallback"][-1][1:] == [["allow", "allow"], ["allow", "allow"]]


def test_rehearsal_separates_trial_arms_from_independent_admission():
    book = guide.content()
    first, second = book["proof"]
    for rows, totals in ((first, (1800, 480, 360, 360)), (second, (2160, 576, 432, 432))):
        for (_, a, b), total in zip(rows, totals, strict=True):
            for hit in (a, b):
                assert int(hit.replace(" ", "").split("/")[1].split("(")[0]) == total
    assert [row[1].split(" (")[0] for row in book["gate"]] == [
        "677/4 320",
        "241/1 152",
        "770/864",
        "763/864",
    ]
    reply = dict(book["quiz"])["Что проверяет пересчёт по журналу?"]
    assert "сохранённым баллам B" in reply and "без повторного обхода деревьев" in reply


def test_standalone_file_can_be_built_with_only_stdlib(tmp_path):
    destination = tmp_path / "Пример без сети.html"
    subprocess.run(
        [sys.executable, "-S", "-m", "scripts.guide", "--out", str(destination)],
        cwd=guide.ROOT,
        check=True,
        timeout=30,
    )
    text = destination.read_text("utf-8")
    assert str(guide.ROOT) not in text and str(tmp_path) not in text
    assert "connect-src http" not in text and "default-src 'none'" in text
    assert not re.search(r'(?i)<(?:script|img|link)\b[^>]+(?:src|href)="https?://', text)
    match = re.search(r'<script type="application/json" id="data">(.*?)</script>', text, re.S)
    assert match
    body = json.loads(match[1])
    assert len(body["cases"]) == 290
    assert body["base"] is None


def test_sources_are_encoded_as_data(tmp_path, monkeypatch):
    example = guide.content()
    marker = "</script><p>changed</p>"
    example["quiz"].append(["?", marker])
    monkeypatch.setattr(guide, "content", lambda: example)
    output = guide.build(tmp_path / "demo.html")
    assert marker not in output
    assert r"\u003c/script>" in output


@pytest.mark.parametrize("filename", ["test.py", "env", "report.md"])
def test_output_rejects_non_html(tmp_path, monkeypatch, filename):
    target = tmp_path / filename
    target.write_text("unchanged", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["guide", "--out", str(target)])
    with pytest.raises(SystemExit):
        guide.main()
    assert Path(target).read_text("utf-8") == "unchanged"


def test_guide_uses_archive_reference_instead_of_moving_branch(tmp_path, monkeypatch):
    monkeypatch.setattr(guide, "ROOT", tmp_path)
    monkeypatch.setattr(guide, "archive_revision", lambda: "d" * 40)
    assert guide.commit() == "d" * 40
    monkeypatch.setattr(guide, "archive_revision", lambda: "unknown")
    assert guide.commit() == "main"
