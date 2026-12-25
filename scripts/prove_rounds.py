"""Prove the round rules and replay the model against the real module (workers/common/round_rules.py).

1. TLC checks formal/measurement/.cc/spec/MeasurePlan.tla: every invariant in every state of the bounded model, and
   every mutant (a fault in the rules) must break its invariant.
2. Every trace of the model is replayed through formal/measurement/adapter.py against workers/common/round_rules.py.

Exits 0 only when both hold. Run it after any change to the planner or the model: `make prove-measurement`."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "workers"))

from common import conformance, formal  # noqa: E402

WORK = os.path.join(ROOT, "formal", "rounds")


# The bound that keeps a run's model replayable (formal.MAX_TRANSITIONS) is for the architects' models inside runs. This
# model is the harness's own, proven on demand: with permission grants in its world (rule 3b), whole and incremental
# measurements, and reuse that respects a grant, it has ~60,000 transitions, every one of them still replayed below.
MAX_TRANSITIONS = 80000


def main() -> int:
    formal.MAX_TRANSITIONS = MAX_TRANSITIONS
    proof = formal.prove(WORK)
    print("model check:", proof.get("summary"))
    for m in proof.get("mutants") or []:
        print(f"  mutant {m['next']} against {m['invariant']}: {'caught' if m['caught'] else 'NOT CAUGHT'}")
    if not proof.get("ok"):
        print(proof.get("feedback") or "")
        return 1
    replay = conformance.run(WORK)
    print("replay against the real planner:", conformance.report(replay))
    return 0 if replay.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
