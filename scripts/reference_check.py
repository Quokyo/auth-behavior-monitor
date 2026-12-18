"""Distinguish integrity of the reference from re-training on a different host."""

import hashlib
import platform
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sentinel.lab.audit import encode  # noqa: E402
from sentinel.lab.v2.reference import REFERENCE, frozen, rebuild  # noqa: E402


def main():
    frozen()
    current = hashlib.sha256(encode(rebuild())).hexdigest()
    match = current == REFERENCE
    # CI annotations show which platforms produced identical fitted bytes.
    print(
        f"::notice title=Reference RF on {platform.system()}::"
        f"stored SHA-256 verified, new fit {current}, exact={match}"
    )
    print("The control always uses the verified, stored trees.")


if __name__ == "__main__":
    main()
