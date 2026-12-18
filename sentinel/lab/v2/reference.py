"""Fixed synthetic RF used as the control for protocol 2, independent of the training host."""

import argparse
import hashlib
import json
from pathlib import Path

from ..audit import encode

REFERENCE = "ba1c594224d5f8e188364c51d1942368dbbaf506cdd4d9be07b6fbba436e002e"
REFERENCE_FILE = Path(__file__).with_name("reference.json")


def unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Повтор поля в эталонной модели")
    return values


def frozen(path=REFERENCE_FILE):
    """Check all serialized model data, including columns, cluster cores and threshold."""
    model = json.loads(path.read_bytes(), object_pairs_hook=unique)
    if hashlib.sha256(encode(model)).hexdigest() != REFERENCE:
        raise ValueError("Неверный отпечаток эталонной модели первого опыта")
    return model


def rebuild():
    """Optional exact reproduction on the original platform, never part of holding a v2 trial."""
    from ..experiment import materialize
    from ..generator import accounts
    from ..training import fit, fit_groups, portable

    users = list(accounts(224, "train"))
    clusters, _ = fit_groups(users)
    rows = list(materialize(users, clusters))
    estimator, columns = fit("rf", rows, clusters, 224)
    winner = {"engine": "rf", "threshold": 65, "eligible": True}
    trees = portable(estimator, columns, clusters, winner)
    trees["seed"] = 224
    return trees


def main():
    parser = argparse.ArgumentParser(description="Сверить эталон первого опыта")
    parser.add_argument(
        "--rebuild", action="store_true", help="Также повторить обучение и сверить SHA-256"
    )
    args = parser.parse_args()
    frozen()
    print("Эталон проверен. SHA-256", REFERENCE)
    if args.rebuild:
        actual = hashlib.sha256(encode(rebuild())).hexdigest()
        if actual != REFERENCE:
            parser.exit(1, f"Новый лес отличается от эталона. SHA-256 {actual}\n")
        print("Повторное обучение воспроизвело эталон")


if __name__ == "__main__":
    main()
