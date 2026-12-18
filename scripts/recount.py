"""Recompute an exported journal using only the Python standard library."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sentinel.lab.audit import verify  # noqa: E402
from sentinel.lab.v2.audit import verify as verify_v2  # noqa: E402


def strict_file(path):
    def unique(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("Повторное поле в объекте")
        return values

    def reject(_):
        raise ValueError("В JSON допустимы только конечные числа")

    with path.open("r", encoding="utf-8") as f:
        return json.load(f, object_pairs_hook=unique, parse_constant=reject)


def main():
    parser = argparse.ArgumentParser(description="Независимо проверить журнал синтетического опыта")
    parser.add_argument("journal", type=Path)
    parser.add_argument("--model", type=Path, help="Проверить также SHA-256 файла с деревьями")
    args = parser.parse_args()
    try:
        data = strict_file(args.journal)
        result = data["result"]
        rows = data["rows"]
        artifact = strict_file(args.model) if args.model else data.get("artifact")
        check = verify_v2 if result["protocol"] == 2 else verify
        check(result, rows, artifact)
    except (
        KeyError,
        AttributeError,
        IndexError,
        TypeError,
        ValueError,
        OSError,
        OverflowError,
        RecursionError,
    ) as exc:
        parser.exit(1, f"Сверка не пройдена. {str(exc)[:160]}\n")
    print(f"Проверено {len(rows)} событий. Счётчики, медианы и границы интервала совпали.")
    print("SHA-256", result["rows_sha256"])


if __name__ == "__main__":
    main()
