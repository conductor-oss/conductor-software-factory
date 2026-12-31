"""Replay this host's recorded measurements through the measurement planner (docs/MEASUREMENT.md).

Reads every measurement from Conductor: the ``measure`` workflow's executions (docs/MEASUREMENT.md), and the
``swarm_measure`` steps of the runs before it (one task did the whole measurement until 2026-12-02). It rebuilds what
the planner is given from each execution (its checks and commands, its ``previous`` input, whether it was incremental
and followed a review, the paths that moved, and the step before it in the same run as the clone's last measurement)
and compares the planner's decision for every check with what the step did: ran it, kept it, or carried it. A
different decision is listed by kind with examples, and the spec's checks by the minutes they cost.

A ``measure`` execution records what its planner was given (``prepare``'s output: ``incremental``, ``afterReview``,
``moved``). One from before that was recorded is rebuilt from the run's board (``swarm/measure.py`` ``round_built``)
and, while the run's clone is still on this host, from git (the paths between the two trees).

What the execution does not record cannot be rebuilt: for a ``swarm_measure`` step the paths a review moved (a step's
own "passed before the review" keep is taken as it was), the clone's last measurement brought by a follow-up, and what
other clones had measured at the time. Differences of those kinds are inputs, not decisions; the report names them.

    python scripts/replay_measurements.py [--since 2026-11-24] [--run <run id>]

With ``--run``, each measurement of that run is listed: what it ran as recorded, and what the planner decides now.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import sys
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "workers"))

from common import conductor_config, measure_plan  # noqa: E402

# Results the harness computes in-process: recomputed by every measurement, never planned.
COMPUTED = {"merge-conflicts-resolved", "design-matches-product", "design-matches-theme", "template-conforms", "app-launch",
            "spec-coverage"}
SPEC = {"spec-proof", "spec-conformance"}


def _ms(v) -> int:
    """A start time as task search gives it (an ISO string) or as an execution does (milliseconds)."""
    if isinstance(v, (int, float)) or str(v).isdigit():
        return int(v)
    try:
        return int(datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


def _workflows(since_ms: int, task_type: str = "swarm_measure") -> list[dict]:
    ids, start = [], 0
    while True:
        q = urllib.parse.quote(f"taskType='{task_type}'")
        page = conductor_config.api("GET", f"/tasks/search?query={q}&size=200&start={start}&sort=startTime:DESC") or {}
        rows = page.get("results") or []
        for r in rows:
            if _ms(r.get("startTime")) >= since_ms and r["workflowId"] not in ids:
                ids.append(r["workflowId"])
        start += 200
        if start >= int(page.get("totalHits") or 0) or not rows:
            break
    def fetch(wid: str):
        # A run the server has since removed (archived or deleted) is not replayed; the rest are.
        try:
            return conductor_config.api("GET", f"/workflow/{wid}?includeTasks=true")
        except OSError as e:
            print(f"skipped {wid}: {e}", file=sys.stderr)
            return None
    return [w for w in (fetch(i) for i in ids) if isinstance(w, dict)]


def observed(r: dict) -> str:
    if r.get("carried"):
        return measure_plan.CARRY
    note = str(r.get("note") or "")
    if note.startswith(("passed on this same tree", "passed before the review", "failed on this same tree")):
        return measure_plan.KEEP
    return measure_plan.RUN


def _moved(workdir: str, a: str, b: str) -> list[str]:
    """The paths that differ between two trees of a run's clone, while the clone is still on this host."""
    if not (workdir and a and b and a != b and os.path.isdir(workdir)):
        return []
    from common import git
    return [p for p in git.git(workdir, "diff", "--name-only", a, b, check=False).stdout.split() if p]


def steps(since_ms: int, only: str = "") -> list[list[dict]]:
    """Every run's measurements in the order they ran, each ``{"ref", "input", "output"}`` with the planner's inputs
    in ``input``: ``previous``, ``incremental``, ``afterReview``, ``moved``."""
    runs: dict[str, list[dict]] = {}
    for w in _workflows(since_ms):                       # the runs before the `measure` workflow
        for t in w.get("tasks") or []:
            if t.get("taskType") == "swarm_measure" and t.get("status") == "COMPLETED":
                i = t.get("inputData") or {}
                runs.setdefault(w["workflowId"], []).append({
                    "ref": t["referenceTaskName"], "at": _ms(t.get("startTime")), "output": t.get("outputData") or {},
                    "input": {"previous": i.get("previous"), "incremental": str(i.get("incremental")).lower() == "true",
                              "afterReview": False, "moved": []}})
    from swarm import measure as measure_steps
    for w in _workflows(since_ms, "measure_prepare"):    # the `measure` workflow: one execution per measurement
        if w.get("workflowName") != "measure" and w.get("workflowType") != "measure" or w.get("status") != "COMPLETED":
            continue
        i, o = w.get("input") or {}, w.get("output") or {}
        run, stage = str(i.get("run") or ""), str(i.get("stage") or "measure")
        said = next((t.get("outputData") or {} for t in w.get("tasks") or [] if t.get("referenceTaskName") == "prepare"), {})
        try:
            rnd = int(i.get("round"))
        except (TypeError, ValueError):
            rnd = -1
        runs.setdefault(run, []).append({
            "ref": f"{stage}__{rnd}" if stage != "baseline" else "baseline", "at": _ms(w.get("startTime")), "output": o,
            "workdir": str(i.get("workdir") or ""),
            "input": {"previous": i.get("previous"),
                      # As recorded; before it was recorded, as the board says now (swarm/measure.py round_built).
                      "incremental": bool(said["incremental"]) if "incremental" in said
                      else (stage != "baseline" and not measure_steps.round_built(run, rnd)),
                      "afterReview": stage == "remeasure",
                      "changedInputs": said.get("changedInputs") or [], "moved": said.get("moved")}})
    for w in _workflows(since_ms, "swarm_patch"):
        plans = {}
        for t in w.get("tasks") or []:
            if t.get("status") != "COMPLETED" or t.get("retried"):
                continue
            i, o = t.get("inputData") or {}, t.get("outputData") or {}
            key = i.get("patch")
            if key and t.get("taskType") == "swarm_patch":
                plans[key] = o
            elif key in plans and t.get("taskType") == "measure_finish" and not o.get("skipped"):
                said = plans[key]
                runs.setdefault(w["workflowId"], []).append({
                    "ref": key, "at": _ms(t.get("startTime")), "output": o, "workdir": i.get("workdir"),
                    "input": {"incremental": True, "afterReview": False,
                              "changedInputs": said.get("changedInputs") or [], "moved": said.get("moved")}})
    return [sorted(v, key=lambda x: x["at"]) for k, v in runs.items() if not only or k.startswith(only)]


def replay(runs: list[list[dict]], *, listing: bool = False) -> dict:
    same, kinds, examples = 0, collections.Counter(), {}
    spec = {"ran": 0, "ranMinutes": 0.0, "spared": 0, "sparedMinutes": 0.0}
    lines = []
    for run_steps in runs:
        before = None
        for t in run_steps:
            o, i = t["output"], t["input"]
            if o.get("skipped") or o.get("results") is None:
                continue
            if o.get("reused"):
                before = o  # a reused measurement is the clone's last one (the measurement records it)
                continue
            results = [r for r in o["results"] if isinstance(r, dict) and r.get("id") not in COMPUTED]
            prev = i.get("previous") if isinstance(i.get("previous"), dict) else {}
            if before and before.get("tree") and before.get("tree") != o.get("tree"):
                prev = before   # as the measurement does: it follows the clone's last measurement
            moved = i.get("moved")
            if moved is None:
                moved = _moved(t.get("workdir") or "", str(prev.get("tree") or ""), str(o.get("tree") or ""))
            plan = measure_plan.plan([{"id": r["id"], "command": r.get("command")} for r in results], tree=o.get("tree"),
                                     incremental=bool(i.get("incremental")), after_review=bool(i.get("afterReview")),
                                     previous={"tree": prev.get("tree"), "results": prev.get("results")},
                                     last={"tree": before.get("tree"), "results": before.get("results") or []} if before else {},
                                     shared=[], moved=moved, changed_inputs=i.get("changedInputs", []))
            if not plan["reuse"]:
                # Compare the settled decisions in both reports. In R121 the totals counted
                # 114 held checks as runs even though the per-round listing showed carries.
                first = set(measure_plan.first(plan["decisions"]))
                if SPEC.intersection(measure_plan.later(plan["decisions"])):
                    first -= SPEC  # proof and replay share the second fork
                first_green = all(r.get("exitCode") == 0 for r in results if r["id"] in first)
                settled = measure_plan.settle(plan["decisions"], first_green)
            if listing and not plan["reuse"]:
                was = collections.Counter(observed(r) for r in results)
                now = collections.Counter(settled[r["id"]]["action"] for r in results)
                seconds = sum(float(r.get("seconds") or 0) for r in results
                              if observed(r) == measure_plan.RUN and settled[r["id"]]["action"] != measure_plan.RUN)
                lines.append(f"  {t['ref']:<13} {len(results):3d} checks | recorded: ran {was[measure_plan.RUN]}, kept "
                             f"{was[measure_plan.KEEP]}, carried {was[measure_plan.CARRY]} | the planner now: runs "
                             f"{now[measure_plan.RUN]}, keeps {now[measure_plan.KEEP]}, carries {now[measure_plan.CARRY]}"
                             f" ({'incremental' if i.get('incremental') else 'whole'}"
                             f"{', after the review' if i.get('afterReview') else ''}; {len(moved)} path(s) moved)"
                             f" | check time not spent again: {seconds:.0f} s")
            if not plan["reuse"]:
                for r in results:
                    old = observed(r)
                    new = (measure_plan.KEEP if str(r.get("note") or "").startswith("passed before the review")
                           else settled[r["id"]]["action"])
                    if r["id"] in SPEC:
                        spec["ran"] += old == measure_plan.RUN
                        spec["ranMinutes"] += float(r.get("seconds") or 0) / 60 if old == measure_plan.RUN else 0
                        if old == measure_plan.RUN and new != measure_plan.RUN:
                            spec["spared"] += 1
                            spec["sparedMinutes"] += float(r.get("seconds") or 0) / 60
                        continue
                    if old == new:
                        same += 1
                        continue
                    k = (old, new, t["ref"].split("__")[0])
                    kinds[k] += 1
                    examples.setdefault(k, f"{t['ref']} {r['id']}")
            before = o
    return {"same": same, "different": dict(kinds), "examples": examples, "spec": spec, "lines": lines}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-11-24", help="replay measurements of runs started on or after this day")
    ap.add_argument("--run", default="", help="list each measurement of this run (an id, or its first characters)")
    args = ap.parse_args()
    since = int(datetime.datetime.fromisoformat(args.since).timestamp() * 1000)
    r = replay(steps(since, args.run), listing=bool(args.run))
    for line in r["lines"]:
        print(line)
    print(f"the architect's checks: {r['same']} decisions as recorded, {sum(r['different'].values())} different")
    for (old, new, step), n in sorted(r["different"].items(), key=lambda kv: -kv[1]):
        why = (" (the clone's last measurement came with a follow-up: not in the execution)" if step == "baseline" and old == "keep"
               else "")
        print(f"  {n:5d} recorded {old}, planner {new}, in {step}{why}; e.g. {r['examples'][(old, new, step)]}")
    s = r["spec"]
    print(f"the spec's checks: {s['ran']} runs ({s['ranMinutes']:.1f} min) recorded; the planner keeps or carries "
          f"{s['spared']} of them ({s['sparedMinutes']:.1f} min)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
