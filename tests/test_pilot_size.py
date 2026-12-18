"""Independent small-sample counts and numerical checks for the prospective design."""

import json
import math
import subprocess
import sys
from fractions import Fraction

import pytest

from scripts import pilot_size as size
from sentinel.pilot_stats import MIN_PEOPLE


def direct_probability(n, m, q):
    # Directly enumerate the three categories A, B and not included. No conditional recursion.
    return sum(
        math.comb(n, a) * math.comb(n - a, b) * (q / 2) ** (a + b) * (1 - q) ** (n - a - b)
        for a in range(m, n - m + 1)
        for b in range(m, n - a + 1)
    )


@pytest.mark.parametrize("q", [Fraction(0), Fraction(1, 4), Fraction(54, 100), Fraction(1)])
def test_random_arms_against_exact_multinomial_sum(q):
    for n in range(13):
        for m in range(1, 5):
            direct = float(direct_probability(n, m, q))
            assert size.both(n, m, float(q)) == pytest.approx(direct, abs=2e-15)


def test_one_missing_arm_and_large_balanced_counts():
    q = 0.54
    assert size.both(24, 1, q) == pytest.approx(1 - 2 * (1 - q / 2) ** 24 + (1 - q) ** 24)
    assert size.both(40, 20, 1) == math.comb(40, 20) / 2**40
    assert size.both(39, 20, 1) == 0
    assert size.invitations(1, 1) == 5
    assert size.both(2000, 1000, 1) == math.comb(2000, 1000) / 2**2000
    assert size.both(10000, 100, 0.9) == pytest.approx(1)


def test_individual_rates_and_random_imbalance_are_accounted_for():
    plan = size.plan()
    assert plan["report_floor_per_arm"] == MIN_PEOPLE == 20
    assert plan["recruitment"]["usable"] == 0.54
    selected = plan["selected"]
    assert selected["precision_per_arm"] == 123
    assert selected["power_per_arm"] == 63
    assert selected["power_with_margin_per_arm"] == 81
    assert selected["per_arm"] == 123 and selected["invites"] == 515
    assert selected["joint_count_probability"] == pytest.approx(0.902694721814962)
    assert selected["mean_only_invites"] == 456
    assert selected["mean_only_probability"] == pytest.approx(0.21340431119538)
    assert selected["expected_usable"] == pytest.approx(278.1)
    assert selected["nominal_half_width_pp"] <= 5 < size.Z * 20 * math.sqrt(2 / 122)
    assert selected["conditional_normal_power"] == pytest.approx(0.97506823538495)
    assert selected["normal_power_lower_bound"] == pytest.approx(0.88018894949142)
    assert [row["invites"] for row in plan["losses"]] == [273, 515, 1070]


def test_two_sided_power_and_monotonicity():
    assert size.power_for(20, 0, 20, 20) == pytest.approx(0.05)
    assert size.power_for(20, -10, 80, 40) == size.power_for(20, 10, 40, 80)
    assert size.power_for(20, 10, 40, 80) < size.power_for(20, 10, 60, 60)
    assert size.power_for(20, 10, 62, 62) < 0.8 <= size.power_for(20, 10, 63, 63)
    assert size.scenario(half_width=10)["per_arm"] == 81
    assert size.scenario(half_width=3)["per_arm"] == 342
    assert size.scenario(sigma=1, delta=25, half_width=5)["per_arm"] == MIN_PEOPLE


def test_each_invite_target_is_minimal_for_the_selected_joint_probability():
    for path in (size.Recruitment(100, 0, 100), size.Recruitment(), size.Recruitment(75, 30, 50)):
        p = size.plan(recruitment=path)
        for row in p["sensitivity"]:
            assert row["one_fewer_probability"] < p["assurance"] <= row["joint_count_probability"]
            assert row["nominal_half_width_pp"] <= row["target_half_width_pp"]
            assert row["normal_power_lower_bound"] >= p["power"]
            assert row["power_with_margin_per_arm"] >= row["power_per_arm"]
            assert row["per_arm"] >= p["report_floor_per_arm"]


def test_procedure_rehearsal_cannot_reach_the_publication_minimum():
    report = size.plan()
    small = report["rehearsal"]
    assert small["invites"] == 24
    assert small["expected_usable"] == pytest.approx(12.96)
    assert small["at_least_floor_per_arm"] == 0
    assert report["invites_for_count_floor"] == 99
    assert size.both(98, 20, 0.54) < 0.9 <= report["count_floor_probability"]
    assert (
        size.plan(recruitment=size.Recruitment(100, 0, 100))["rehearsal"]["at_least_floor_per_arm"]
        == 0
    )


def test_reject_unattainable_rates_or_impossible_bounded_variance():
    for args in ((0, 0, 75), (90, 100, 75), (90, 20, 0), (101, 0, 90)):
        with pytest.raises(ValueError):
            size.Recruitment(*args)
    for args in ((0, 10, 5), (20, 0, 5), (20, 10, 0), (50, 1, 1), (30, 81, 3)):
        with pytest.raises(ValueError):
            size.scenario(*args)
    with pytest.raises(ValueError):
        size.invitations(20, 0)
    with pytest.raises(ValueError):
        size.both(50, 20, 1.1)


def test_cli_runs_outside_the_repository_with_standard_library_alone(tmp_path):
    cmd = [
        sys.executable,
        "-S",
        size.__file__,
        "--json",
        "--sigma",
        "20",
        "--delta",
        "5",
        "--half-width",
        "5",
        "--consent",
        "100",
        "--dropout",
        "0",
        "--eligible",
        "100",
    ]
    raw = subprocess.check_output(cmd, cwd=tmp_path)
    assert raw == subprocess.check_output(cmd, cwd=tmp_path)
    data = json.loads(raw)
    assert data["selected"]["per_arm"] == 324
    assert data["selected"]["invites"] > 2 * 324
    assert data["recruitment"]["usable"] == 1
    assert not list(tmp_path.iterdir())
