"""Run the registered synthetic experiment. Does not read the site's database."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sentinel.lab import run  # noqa: E402


def git_revision():
    try:
        version = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
            timeout=5,
        ).stdout.strip()
        source = subprocess.run(
            ["git", "status", "--porcelain", "--", "sentinel/lab"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
            timeout=5,
        ).stdout
        return version + ("+local" if source else "")
    except OSError, subprocess.SubprocessError:
        return "unknown"


def main():
    parser = argparse.ArgumentParser(description="Сравнить правило нового IP с четырьмя моделями")
    parser.add_argument("--seed", type=int, default=224)
    parser.add_argument("--revision", help="Идентификатор сборки при запуске вне рабочей копии Git")
    parser.add_argument("--output", type=Path, help="Новый файл JSON с отчётом и журналом")
    parser.add_argument("--model", type=Path, help="Отдельный новый файл JSON с моделью")
    args = parser.parse_args()
    outputs = [p for p in (args.output, args.model) if p]
    if len({p.resolve() for p in outputs}) != len(outputs) or any(p.exists() for p in outputs):
        parser.error("Нужны разные имена новых файлов")
    if not 0 <= args.seed <= 2**31 - 1:
        parser.error("Зерно должно быть от 0 до 2147483647")
    result, artifact, rows = run(args.seed, args.revision or git_revision())
    for path, contents in ((args.output, {"result": result, "rows": rows}), (args.model, artifact)):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as file:
                json.dump(
                    contents, file, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                )
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
