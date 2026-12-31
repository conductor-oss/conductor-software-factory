"""Check the compiler's ordering and execute the generated control flow on Conductor.

The live probe replaces only paid item bodies with deterministic Conductor tasks.
All forks, readiness decisions, join targets and their scheduling are the worker's.
"""
from __future__ import annotations

import argparse
from graphlib import TopologicalSorter
from itertools import combinations
from pathlib import Path
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from swarm import tasks


def items(deps, flow):
    return [dict(id=x, title=x, kind="feature", flow=flow, dependsOn=deps[x]) for x in reversed(deps)]


def verify(output, deps):
    """Read dependency edges from the emitted graph independently of the layout algorithm."""
    assert not output["loosened"], output["loosened"]
    assert output["waiting"] == {k: v for k, v in deps.items() if v}
    definition = output["dynamicTasks"][0]["subWorkflowParam"]["workflowDefinition"]
    starts, signals, refs, targets = {}, set(), set(), set()
    producers = {x for parents in deps.values() for x in parents}

    def walk(seq, before, depth=0):
        assert depth <= 3
        before = set(before)
        for task in seq:
            ref = task["taskReferenceName"]
            assert ref not in refs, ref
            refs.add(ref)
            kind = task["type"]
            if kind == "FORK_JOIN":
                for branch in task["forkTasks"]:
                    walk(branch, before, depth + 1)
            elif kind == "SWITCH":
                for branch in [*task["decisionCases"].values(), task["defaultCase"]]:
                    walk(branch, before, depth + 1)
            elif kind == "JOIN" and ref.startswith("needs_"):
                targets.update(task["joinOn"])
                before.update(p.removeprefix("ready_").removesuffix("_r1") for p in task["joinOn"])
            elif kind == "SUB_WORKFLOW":
                _, name = ref.removesuffix("_r1").split("_", 1)
                if ref.startswith("build_") or name not in producers:
                    assert name not in starts
                    starts[name] = set(before)
                    before.add(name)
            elif ref.startswith("ready_"):
                signals.add(ref)
    walk(definition["tasks"], set())
    def closure(edges):
        ancestors = {}
        for x in TopologicalSorter(edges).static_order():
            ancestors[x] = set(edges[x]).union(*(ancestors[y] for y in edges[x]))
        return ancestors
    assert starts.keys() == deps.keys() and closure(starts) == closure(deps), (starts, deps)
    assert signals == targets
    return definition


def enumerate_graphs():
    names = "abcdef"
    pairs = list(combinations(names, 2))
    for mask in range(1 << len(pairs)):
        deps = {name: [] for name in names}
        for bit, (parent, child) in enumerate(pairs):
            if mask & (1 << bit):
                deps[child].append(parent)
        out, _ = tasks._dispatch({}, items(deps, "product"), 1, protect=False)
        verify(out, deps)
    print(1 << len(pairs), "DAGs checked")


def live(flow):
    from prove_workstream_recovery import coder, finish, start, worker_domain
    domain = worker_domain.local()
    assert domain
    deps = {"a": [], "b": ["a"], "c": ["a", "b"], "d": ["c"], "e": ["b", "d"],
            "f": [], "g": ["f"], "h": ["e", "g"], "i": ["h"]}
    with tempfile.TemporaryDirectory() as tmp:
        args = dict(runId=str(uuid.uuid4()), round=1, repoPath=tmp, workdir=tmp,
                    items=items(deps, flow), flow=flow)
        dispatch = coder._simple("swarm_dispatch", "dispatch", args)
        flowdef = dict(name="csf_round_graph_compile", version=1, schemaVersion=2, tasks=[dispatch])
        record = finish(start(flowdef, {}, domain))
        out = record["tasks"][0]["outputData"]
        print(flow, record["tasks"][0].get("workerId"), out["waiting"], flush=True)
        definition = verify(out, deps)
        definition["name"] = "csf_round_graph_order"

        def instrument(seq):
            for task in seq:
                if task["type"] == "SUB_WORKFLOW":
                    # One producer needs its own loop before handing off. Keep the same output paths.
                    done = task["taskReferenceName"] != "build_c_r1"
                    leaf = dict(name="observe", taskReferenceName="observe", type="INLINE",
                                inputParameters=dict(expression="true" if done else "false", evaluatorType="graaljs"))
                    body = dict(name="csf_graph_observation", version=1, schemaVersion=2, tasks=[leaf],
                                outputParameters={"work": {"structured": {"done": "${observe.output.result}"}}})
                    task.update(name=body["name"], optional=False, inputParameters={},
                                subWorkflowParam=dict(name=body["name"], workflowDefinition=body))
                for branch in task.get("forkTasks", []):
                    instrument(branch)
        instrument(definition["tasks"])
        result = finish(start(definition, {}, domain))
        rows = {t["referenceTaskName"]: t for t in result["tasks"]}
        for child, parents in deps.items():
            first = rows.get(f"build_{child}_r1") or rows[f"item_{child}_r1"]
            for parent in parents:
                end = rows[f"item_{parent}_r1" if parent == "c" else f"build_{parent}_r1"]
                assert 0 < end["endTime"] <= first["startTime"], (parent, child)
        assert "wait_parent_c_r1" in rows
        print(flow, "all dependencies satisfied", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", choices=("product", "qa", "swarm"), help="Run on the local worker domain")
    args = parser.parse_args()
    live(args.live) if args.live else enumerate_graphs()
