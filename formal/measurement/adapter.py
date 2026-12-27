"""Drives the REAL workers/common/measure_plan.plan through the model's actions (formal/measurement/.cc/spec).

JSON lines on stdin/stdout (common/conformance.py): reset, step, state. The adapter keeps the world the model keeps
(trees, which checks pass, commands, another clone's passes) and, for Measure, builds exactly the inputs swarm_measure
builds (checks with commands, previous and last measurements as results, shared results, the moved paths) and applies
plan's decisions as swarm_measure does. Nothing of the rules is re-implemented here."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "workers"))
import tempfile  # noqa: E402

from common import measure_plan  # noqa: E402  (the real planner and the real checkpoint)

CHECKS = ["a", "s"]


class World:
    def __init__(self):
        self.tree, self.truth, self.cmd = 0, {c: False for c in CHECKS}, {c: 1 for c in CHECKS}
        self.results, self.last_tree, self.last_inc, self.measured = {}, 0, False, False
        self.file_tree = ""  # the "tree" of the clone's last-measurement file (a checkpoint may write it first)
        self.since, self.touched, self.shared, self.delivered = "none", set(), set(), False
        self.decided = {c: "none" for c in CHECKS}
        self.env_changed = False  # a permission granted since the last measurement (swarm_measure reads the board)

    def command(self, c):
        return f"check {c} v{self.cmd[c]}"

    def measure(self, inc, rev=False):
        # The clone's last measurement is its file, whatever wrote it (a measurement or a checkpoint); the step's
        # ``previous`` input is a completed measurement, or nothing before the first.
        rows = [self.results[c] for c in CHECKS if c in self.results]
        last = {"tree": self.file_tree or f"t{self.last_tree}", "results": rows} if rows else {}
        previous = {"tree": f"t{self.last_tree}", "results": rows} if self.measured else {}
        # What git reports as changed: the touched checks' own files, and a document or a product file.
        moved = ([] if self.since == "none" else
                 [f".cc/checks/{c}" for c in sorted(self.touched)]
                 + ([".cc/design.md"] if self.since == "docs" else ["src/main.go"]))
        shared = [{"id": c, "command": self.command(c), "exitCode": 0, "ranOn": f"t{self.tree}"} for c in sorted(self.shared)]
        p = measure_plan.plan([{"id": c, "command": self.command(c)} for c in CHECKS], tree=f"t{self.tree}",
                              incremental=inc, previous=previous, last=last, shared=shared, moved=moved,
                              env_changed=self.env_changed, after_review=rev)
        if self.touched and self.since != "none":
            # A changed immutable input must invalidate exactly the same checks as touched scripts.
            by_input = measure_plan.plan([{"id": c, "command": self.command(c)} for c in CHECKS],
                                         tree=f"t{self.tree}", incremental=inc, previous=previous, last=last,
                                         shared=shared, moved=moved[-1:], changed_inputs=self.touched,
                                         env_changed=self.env_changed, after_review=rev)
            if by_input != p:
                raise AssertionError("input dependency and script invalidation differ")
        if p["reuse"]:
            self.decided = {c: "reuse" for c in CHECKS}
        else:
            decisions = p["decisions"]

            def run(c):
                return {"id": c, "command": self.command(c), "exitCode": 0 if self.truth[c] else 1, "ranOn": f"t{self.tree}"}
            # As swarm_measure does: the kept and carried results, the first checks, then the later ones if all passed.
            out = {c: {k: v for k, v in d["result"].items() if k != "note"} for c, d in decisions.items()
                   if d["action"] != measure_plan.RUN}
            out.update({c: run(c) for c in measure_plan.first(decisions)})
            settled = measure_plan.settle(decisions, all(r["exitCode"] == 0 for r in out.values()))
            for c in measure_plan.later(decisions):
                out[c] = run(c) if settled[c]["action"] == measure_plan.RUN else \
                    {k: v for k, v in settled[c]["result"].items() if k != "note"}
            self.decided = {c: settled[c]["action"] for c in CHECKS}
            self.results.update(out)
        self.measured, self.last_tree, self.last_inc, self.since, self.touched = True, self.tree, inc, "none", set()
        self.env_changed = False
        self.file_tree = f"t{self.tree}"

    def step(self, action, args):
        if action == "Measure":
            self.measure(bool(args[1]), bool(args[2]))
            return
        if action != "Finished":
            self.decided = {c: "none" for c in CHECKS}
        if action == "EditProduct":
            self.tree += 1; self.truth = dict(args[0]); self.since = "product"; self.shared = set()
        elif action == "EditDocs":
            t, nt, bump = set(_set(args[0])), dict(args[1]), set(_set(args[2]))
            self.tree += 1
            self.truth = {c: (nt[c] if c in t else self.truth[c]) for c in CHECKS}
            self.cmd = {c: self.cmd[c] + 1 if c in bump and self.cmd[c] < 2 else self.cmd[c] for c in CHECKS}
            self.since = "product" if self.since == "product" else "docs"
            self.touched |= t; self.shared = set()
        elif action == "OtherClone":
            self.shared = {c for c in CHECKS if self.truth[c]}
        elif action == "Checkpoint":
            # The real _checkpoint, on a real last-measurement file holding this clone's last measurement.
            c = args[0]
            with tempfile.TemporaryDirectory() as work:
                os.makedirs(os.path.join(work, ".cc-cache"))
                with open(os.path.join(work, measure_plan.LAST_MEASUREMENT), "w") as fh:
                    json.dump({"tree": self.file_tree, "results": [self.results[x] for x in CHECKS if x in self.results]}, fh)
                measure_plan.checkpoint(work, f"t{self.tree}", {"id": c, "command": self.command(c),
                                                                "exitCode": 0 if self.truth[c] else 1})
                after = measure_plan.last_measurement(work)
            self.results = {r["id"]: r for r in after["results"]}
            self.file_tree = after.get("tree") or ""
        elif action == "Grant":
            self.truth[args[0]] = True
            self.env_changed = True
        elif action == "Finished":
            pass
        elif action == "Deliver":
            # swarm_round: delivered when the last measurement is all green (the real rule reads allGreen).
            green = all(self.results.get(c, {}).get("exitCode") == 0 for c in CHECKS)
            if not (self.measured and green):
                raise ValueError("Deliver is not possible here")
            self.delivered = True
        else:
            raise ValueError(f"unknown action {action}")

    def state(self):
        def res(c):
            r = self.results.get(c)
            if not r:
                return {"ran": False, "pass": False, "on": 0, "cmd": 0, "carried": False}
            return {"ran": True, "pass": r.get("exitCode") == 0, "on": int(str(r.get("ranOn"))[1:]),
                    "cmd": int(r["command"].rsplit("v", 1)[1]), "carried": bool(r.get("carried"))}
        return {"last": {c: res(c) for c in CHECKS}, "delivered": self.delivered}


def _set(v):
    return v["$set"] if isinstance(v, dict) and "$set" in v else (v or [])


world = None
for line in sys.stdin:
    msg = json.loads(line)
    try:
        if msg["op"] == "reset":
            world = World(); out = {"ok": True}
        elif msg["op"] == "step":
            world.step(msg["action"], msg["args"]); out = {"ok": True, "result": world.decided}
        else:
            out = {"ok": True, "state": world.state()}
    except Exception as e:  # noqa: BLE001
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(out), flush=True)
