"""Drives the REAL workers/common/round_rules.decide through the model's actions (formal/rounds/.cc/spec).

JSON lines on stdin/stdout (common/conformance.py): reset, step, state. The adapter keeps the world the model keeps
(the reds after each round's work, the spend, the limits, the approvals) and, for Decide, calls round_rules.decide with
the inputs swarm_round gives it and applies its decision as swarm_round does. Nothing of the rules is re-implemented."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "workers"))

from common import round_rules  # noqa: E402  (the real rules)

REDS = ["a", "b"]
MAX_ROUNDS, CEILING = 2, 3


class World:
    def __init__(self):
        self.batches = 0
        self.phase, self.round, self.max_rounds, self.ceiling, self.spent = "work", 0, MAX_ROUNDS, CEILING, 0
        self.reds, self.green, self.items, self.handed = set(), False, {"plan"}, {r: 0 for r in REDS}
        self.delivered, self.ask, self.carried = False, "", False

    def step(self, action, args):
        if action == "Work":
            self.reds, self.spent, self.round, self.phase = set(_set(args[0])), self.spent + 1, self.round + 1, "decide"
            self.green = not self.reds and bool(args[1])  # an incomplete measurement is not green either
            self.carried = bool(args[2])                  # planned items the round left open
        elif action == "Decide":
            lead, named = bool(args[1]), sorted(_set(args[2]))
            d = round_rules.decide(all_green=self.green, reds=[{"id": r} for r in sorted(self.reds)],
                                   lead_items=[{"id": "lead", "fixes": named}] if lead else [], lead_retired=[],
                                   round_no=self.round, max_rounds=self.max_rounds, spent=self.spent,
                                   ceiling=self.ceiling, width=10, handed=dict(self.handed),
                                   carried=1 if self.carried else 0)
            shared = round_rules.hand_out(
                [{"id": r, "outcome": "DEPENDENCY_BLOCKED", "output": "No module named 'shared'"}
                 for r in sorted(self.reds - set(named))], handed={}, slots=10)
            assert sorted(r["id"] for g in shared for r in g["reds"]) == sorted(self.reds - set(named))
            self.batches = len(shared)
            self.delivered, self.ask = d["delivered"], d["ask"]
            groups = [g["group"] for g in d["groups"]]
            for g in groups:
                self.handed[g] = self.handed.get(g, 0) + 1
            self.items = set() if d["delivered"] else (({"lead"} if lead else set()) | set(groups)
                                                       | ({"carried"} if self.carried else set()))
            self.phase = "done" if d["delivered"] else "asked" if d["ask"] else "work"
        elif action == "Approve":
            if self.ask == "budget":
                self.ceiling += 1
            elif self.ask == "rounds":
                self.max_rounds += 1
            self.ask, self.phase = "", ("decide" if not self.items else "work")
        elif action == "Deny":
            self.ask, self.phase = "", "done"
        elif action != "Rest":
            raise ValueError(f"unknown action {action}")
        return self.ask

    def state(self):
        return {"delivered": self.delivered, "items": sorted(self.items), "handed": dict(self.handed), "phase": self.phase, "batches": self.batches}


def _set(v):
    return v["$set"] if isinstance(v, dict) and "$set" in v else (v or [])


world = None
for line in sys.stdin:
    msg = json.loads(line)
    try:
        if msg["op"] == "reset":
            world = World(); out = {"ok": True}
        elif msg["op"] == "step":
            out = {"ok": True, "result": world.step(msg["action"], msg["args"])}
        else:
            out = {"ok": True, "state": world.state()}
    except Exception as e:  # noqa: BLE001
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(out), flush=True)
