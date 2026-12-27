"""Model-check provisioning and replay the worker decisions."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "workers"))

from common import conformance, formal  # noqa: E402

WORK = os.path.join(ROOT, "formal", "tools")


def main() -> int:
    proof = formal.prove(WORK)
    print("model check:", proof.get("summary"))
    for m in proof.get("mutants") or []:
        print(f"  mutant {m['next']} against {m['invariant']}: {'caught' if m['caught'] else 'NOT CAUGHT'}")
    if not proof.get("ok"):
        print(proof.get("feedback") or "")
        return 1
    replay = conformance.run(WORK)
    print("replay against the worker policies:", conformance.report(replay))
    return 0 if replay.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
