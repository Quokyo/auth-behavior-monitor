"""Prospective sensitivity analysis for pilot 1. No service imports, data or random draws."""

import argparse
import json
import math
from dataclasses import dataclass
from functools import lru_cache
from statistics import NormalDist

NORMAL = NormalDist()
CONFIDENCE = 0.95
POWER = 0.80
ASSURANCE = 0.90
MIN_PEOPLE = 20  # The existing publication floor in docs/pilot-stats.md.
Z = NORMAL.inv_cdf((1 + CONFIDENCE) / 2)


@dataclass(frozen=True)
class Recruitment:
    """Percentages at successive steps, each conditional on reaching that step."""

    consent: int = 90
    dropout: int = 20
    eligible: int = 75

    def __post_init__(self):
        if not (0 < self.consent <= 100 and 0 <= self.dropout < 100 and 0 < self.eligible <= 100):
            raise ValueError(
                "Нужны положительные доли согласия и подходящих входов, выбытие ниже 100 %."
            )

    @property
    def usable(self):
        return self.consent * (100 - self.dropout) * self.eligible / 1_000_000

    def summary(self):
        return {
            "consent_pct": self.consent,
            "dropout_pct": self.dropout,
            "eligible_pct": self.eligible,
            "usable": self.usable,
        }


@lru_cache(maxsize=32)
def conditional_table(m):
    """P(both arms have at least m | k usable), indexed from k = 2m."""
    k = 2 * m
    chance = math.comb(k, m) / (1 << k)
    chances = [chance]
    edge = chance * m / (m + 1)  # P(A = m - 1 | k)
    while chance < 1:
        # Either arm could lack just one person. Each is chosen with probability 1/2.
        updated = chance + edge
        if updated == chance:
            break
        chance = min(1.0, updated)
        chances.append(chance)
        edge *= (k + 1) / (2 * (k - m + 2))
        k += 1
    return tuple(chances)


def binomial_weights(n, q):
    """Relative weights from the binomial mode outwards, avoiding tiny starting masses."""
    mode = min(n, math.floor((n + 1) * q))
    yield mode, 1.0
    odds = q / (1 - q)
    weight = 1.0
    for k in range(mode, 0, -1):
        weight *= k / ((n - k + 1) * odds)
        if weight == 0:
            break
        yield k - 1, weight
    weight = 1.0
    for k in range(mode, n):
        weight *= (n - k) * odds / (k + 1)
        if weight == 0:
            break
        yield k + 1, weight


def both(invited, m, q):
    """Probability of at least m eligible people in each randomly assigned arm."""
    if invited < 0 or m < 1 or not 0 <= q <= 1:
        raise ValueError("Проверьте размер группы и вероятность включения.")
    if invited < 2 * m or q == 0:
        return 0.0
    table = conditional_table(m)

    def split(k):
        offset = k - 2 * m
        if offset < 0:
            return 0.0
        return table[offset] if offset < len(table) else 1.0

    if q == 1:
        return split(invited)
    weights = list(binomial_weights(invited, q))
    numerator = math.fsum(w * split(k) for k, w in weights)
    denominator = math.fsum(w for _, w in weights)
    return numerator / denominator


def invitations(m, q):
    """Smallest fixed count attaining the joint probability. No interim recruitment rule."""
    if not 0 < q <= 1 or m < 1:
        raise ValueError("При заданных условиях набрать группы невозможно.")
    low, high = 2 * m - 1, math.ceil(2 * m / q)
    while both(high, m, q) < ASSURANCE:
        high *= 2
    while low + 1 < high:
        middle = (low + high) // 2
        if both(middle, m, q) >= ASSURANCE:
            high = middle
        else:
            low = middle
    return high


def power_for(sigma, delta, n_a, n_b):
    """Two-sided normal approximation, using the SD of individual rates in percentage points."""
    effect = abs(delta) / (sigma * math.sqrt(1 / n_a + 1 / n_b))
    return NORMAL.cdf(effect - Z) + NORMAL.cdf(-effect - Z)


def required_for_power(sigma, delta, power):
    return math.ceil(2 * (sigma * (Z + NORMAL.inv_cdf(power)) / delta) ** 2)


def scenario(sigma=20, delta=10, half_width=5, recruitment=Recruitment()):
    if not 0 < half_width <= 100 or not 0 < sigma <= 50 or not 0 < delta <= 100:
        raise ValueError("Задайте положительные значения разброса, разницы и полуширины в п. п.")
    # At least one mean is delta/2 or more from 50. Its variance is at most mean * (100-mean).
    if 4 * sigma**2 + delta**2 > 100**2:
        raise ValueError("Такие разброс и разница вместе невозможны для долей от 0 до 100 %.")
    precision = math.ceil(2 * (Z * sigma / half_width) ** 2)
    usual = required_for_power(sigma, delta, POWER)
    protected = required_for_power(sigma, delta, POWER / ASSURANCE)
    m = max(MIN_PEOPLE, precision, protected)
    q = recruitment.usable
    count = invitations(m, q)
    naive = math.ceil(2 * m / q)
    coverage = both(count, m, q)
    power = power_for(sigma, delta, m, m)
    return {
        "sigma_pp": sigma,
        "delta_pp": delta,
        "target_half_width_pp": half_width,
        "precision_per_arm": precision,
        "power_per_arm": usual,
        "power_with_margin_per_arm": protected,
        "per_arm": m,
        "invites": count,
        "joint_count_probability": coverage,
        "one_fewer_probability": both(count - 1, m, q),
        "nominal_half_width_pp": Z * sigma * math.sqrt(2 / m),
        "conditional_normal_power": power,
        "normal_power_lower_bound": coverage * power,
        "mean_only_invites": naive,
        "mean_only_probability": both(naive, m, q),
        "expected_usable": count * q,
    }


def plan(sigma=20, delta=10, half_width=5, recruitment=Recruitment()):
    selected = scenario(sigma, delta, half_width, recruitment)
    q = recruitment.usable
    needed = selected["per_arm"]
    losses = []
    for path in dict.fromkeys((Recruitment(100, 0, 100), recruitment, Recruitment(75, 30, 50))):
        count = invitations(needed, path.usable)
        losses.append(
            {
                **path.summary(),
                "invites": count,
                "joint_count_probability": both(count, needed, path.usable),
            }
        )
    small = 24
    floor_count = invitations(MIN_PEOPLE, q)
    return {
        "confidence": CONFIDENCE,
        "power": POWER,
        "assurance": ASSURANCE,
        "report_floor_per_arm": MIN_PEOPLE,
        "recruitment": recruitment.summary(),
        "selected": selected,
        "sensitivity": [
            scenario(sd, effect, half_width, recruitment)
            for sd in (10, 20, 30)
            for effect in (10, 5)
        ],
        "losses": losses,
        "rehearsal": {
            "invites": small,
            "expected_usable": small * q,
            "at_least_one_per_arm": both(small, 1, q),
            "at_least_floor_per_arm": both(small, MIN_PEOPLE, q),
        },
        "invites_for_count_floor": floor_count,
        "count_floor_probability": both(floor_count, MIN_PEOPLE, q),
    }


def render(data):
    main, small = data["selected"], data["rehearsal"]
    print("Сценарный расчёт по индивидуальным долям. Разброс, разница и полуширина в п. п.")
    print(
        f"Разброс {main['sigma_pp']}, разница {main['delta_pp']}, "
        f"полуширина 95%-го интервала = {main['target_half_width_pp']}."
    )
    print(
        f"Нужно по {main['per_arm']} человек с данными, всего {main['invites']} приглашений "
        f"при доле участников с данными среди приглашённых {data['recruitment']['usable']:.2%}."
    )
    print(
        f"Шанс набрать обе группы {main['joint_count_probability']:.2%}. "
        f"Нижняя оценка мощности в нормальной модели {main['normal_power_lower_bound']:.2%}."
    )
    print(" SD  Эфф.     n точности      n 80%    n с запасом   На группу   Приглашения")
    for row in data["sensitivity"]:
        print(
            f"{row['sigma_pp']:3}  {row['delta_pp']:3}  {row['precision_per_arm']:14}"
            f"{row['power_per_arm']:11}{row['power_with_margin_per_arm']:15}"
            f"{row['per_arm']:12}{row['invites']:14}"
        )
    print("Согласие  Выбытие  Есть входы  Доля с данными  Приглашения для выбранной цели")
    for row in data["losses"]:
        print(
            f"{row['consent_pct']:7}%  {row['dropout_pct']:6}%  {row['eligible_pct']:9}%"
            f"{row['usable']:15.2%}{row['invites']:14}"
        )
    print(
        f"Учебная проверка процедуры с {small['invites']} приглашениями. "
        f"Ожидаемое число людей с данными {small['expected_usable']:.2f}."
    )
    print(
        f"Для одного только порога {MIN_PEOPLE} человек с данными на группу нужно "
        f"{data['invites_for_count_floor']} приглашений при целевой вероятности {ASSURANCE:.0%}."
    )
    print("Для публикации интервала доли внутри каждой группы должны иметь ненулевой разброс.")
    print(
        "Это прогноз в нормальной модели. Ширина фактического бутстрэп-интервала заранее неизвестна."
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Сколько приглашений подготовить для сравнения групп."
    )
    for key, default, description in (
        ("sigma", 20, "Стандартное отклонение долей по людям, п. п."),
        ("delta", 10, "Минимально значимая разница, п. п."),
        ("half-width", 5, "Целевая полуширина интервала, п. п."),
        ("consent", 90, "Доля присоединившихся среди приглашённых, %"),
        ("dropout", 20, "Выбытие среди присоединившихся, %"),
        ("eligible", 75, "Доля с подходящими входами среди оставшихся, %"),
    ):
        parser.add_argument(
            "--" + key, type=int, default=default, help=description.replace("%", "%%")
        )
    parser.add_argument("--json", action="store_true", help="Показать расчёт в JSON")
    args = parser.parse_args(argv)
    try:
        profile = Recruitment(args.consent, args.dropout, args.eligible)
        data = plan(args.sigma, args.delta, args.half_width, profile)
    except ValueError as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2))
    else:
        render(data)


if __name__ == "__main__":
    main()
