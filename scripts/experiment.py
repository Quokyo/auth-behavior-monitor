"""Run the registered synthetic experiment. Does not read the site's database."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sentinel.lab import run, run_v2  # noqa: E402
from sentinel.revision import revision as git_revision  # noqa: E402


def brief(result):
    """Format the verified report, keeping groups and denominators separate."""
    test = result["splits"]["test"]
    selected = result["selected"]
    events = f"{test['events']:,}".replace(",", " ")
    lines = [
        f"Протокол {result['protocol']} · зерно {result['seed']} · синтетические данные",
        f"Контрольная выборка · {events} событий · {test['accounts']} аккаунтов",
        "A · новый IP при входе. У A и B разные группы аккаунтов.",
    ]
    if result["protocol"] == 1:
        names = {
            "rf": "Random Forest",
            "rf_dbscan": "Random Forest с DBSCAN",
            "if": "Isolation Forest",
            "if_dbscan": "Isolation Forest с DBSCAN",
        }
        passed = "критерии выполнены" if selected["eligible"] else "критерии не выполнены"
        lines += [
            f"B · {names[selected['engine']]} · порог {selected['threshold']}",
            f"Подбор на валидации · {passed}. Отдельной группы допуска нет.",
        ]
    else:
        thresholds = selected["thresholds"]
        passed = "пройден" if result["admission"]["passed"] else "не пройден"
        lines += [
            f"B · два Random Forest · вход {thresholds['login']} · чтение {thresholds['read']}",
            f"Допуск на отдельной группе {passed}.",
        ]

    def cell(group, operation, field):
        item = result["ab"][group][operation]
        if field == "median_s":
            seconds = item[field]
            return "—" if seconds is None else f"{seconds:g} с".replace(".", ",")
        if not item["total"]:
            return "—"
        rate = f"{item['rate'] * 100:.2f}".replace(".", ",")
        return f"{item[field]}/{item['total']} ({rate}%)"

    lines.append(f"{'Результат на контроле':<34}{'A':>22}{'B':>22}")
    for title, operation, field in (
        ("Ложные тревоги при входе", "login", "false"),
        ("Ложные тревоги при чтении", "read", "false"),
        ("Чужие учётные данные · обнаружено", "credentials", "detected"),
        ("Смена пользователя · обнаружено", "session", "detected"),
        ("Задержка при чужом входе", "credentials", "median_s"),
        ("Задержка при смене пользователя", "session", "median_s"),
    ):
        a, b = (cell(group, operation, field) for group in ("A", "B"))
        lines.append(f"{title:<34}{a:>22}{b:>22}")
    lines += [
        "Тревога могла возникнуть позже входа. Модель не блокирует доступ.",
        "Задержка — медиана среди обнаруженных эпизодов. Прочерк означает отсутствие данных.",
        "Пересчёт показателей по журналу совпал."
        if result["recounted"]
        else "Совпадение показателей с журналом не подтверждено.",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Провести зарегистрированный синтетический опыт")
    parser.add_argument("--protocol", type=int, choices=(1, 2), default=1)
    parser.add_argument(
        "--seed", type=int, help="По умолчанию 224 для первого, 8601 для второго опыта"
    )
    parser.add_argument("--revision", help="Идентификатор сборки при запуске вне рабочей копии Git")
    parser.add_argument("--output", type=Path, help="Новый файл JSON с отчётом и журналом")
    parser.add_argument("--model", type=Path, help="Отдельный новый файл JSON с моделью")
    parser.add_argument(
        "--brief", action="store_true", help="Краткая таблица вместо JSON в консоли"
    )
    args = parser.parse_args()
    outputs = [p for p in (args.output, args.model) if p]
    if len({p.resolve() for p in outputs}) != len(outputs) or any(p.exists() for p in outputs):
        parser.error("Нужны разные имена новых файлов")
    if args.seed is None:
        args.seed = 8601 if args.protocol == 2 else 224
    if not 0 <= args.seed <= 2**31 - 1:
        parser.error("Зерно должно быть от 0 до 2147483647")
    if args.revision and len(args.revision) > 128:
        parser.error("Идентификатор версии кода длиннее 128 символов")
    experiment = run_v2 if args.protocol == 2 else run
    result, artifact, rows = experiment(args.seed, args.revision or git_revision())
    for path, contents in ((args.output, {"result": result, "rows": rows}), (args.model, artifact)):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as file:
                json.dump(
                    contents, file, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                )
    print(
        brief(result)
        if args.brief
        else json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
    )


if __name__ == "__main__":
    main()
