"""Model-check the production decisions and require a counterexample for each fault."""
import itertools
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "workers"))
from common import formal, check_outcomes as policy

NAMES = ["NoRepairWithoutEvidence", "NoFalseGreen", "CorrectFailureOwnership",
         "NoUnchangedRetry", "PreserveCompletedWork"]
CASES = [(0, "ok"), (1, "AssertionError"),
         (1, "FAIL: test_total (Totals.test_total)\nRan 1 test in 0.001s\n\nFAILED (failures=1)"),
         (1, '  File "case.py", line 4, in setUp\nAssertionError: fixture'),
         (0, "Ran 0 tests in 0.001s"), (0, "ok 1 - example # SKIP"), (2, "Test target unresolved"), (1, "ModuleNotFoundError: lib"),
         (1, "No module named 'shared'"), (2, "sources: pkg: git ref mismatch: pinned 1234, got checkout-failed"),
         (2, 'cannot find install-sh, install.sh, or shtool in "/sources/package"'),
         (126, "Permission denied"), (127, "command not found"), (3, "unknown"), (None, "")]


def observations():
    required = [{"id": "main", "command": "bash .cc/checks/test.sh"}, {"id": "other", "command": "true"}]
    item = {"id": "repair", "owns": ["src/application"], "fixes": ["main"]}
    for (code, text), sibling, change, granted in itertools.product(
            CASES, [False, True], ["same", "tree", "selector", "scope"], [False, True]):
        row = policy.annotate(dict(required[0], exitCode=code, output=text, ranOn="old"))
        rows = [dict(required[1], exitCode=0)] if sibling else []
        rows += [row] if code is not None else policy.missing(required[:1], rows)
        scope = dict(required[0], fixTarget=change == "scope")
        if change == "selector":
            scope.update(command="another")
        tree = "new" if change == "tree" else "old"
        recovery = policy.recovery_item(item, [row] if policy.blocked(row) else [], required[:1])
        yield [row["outcome"], sibling, change, granted, policy.repairable(row),
               policy.green(required, rows), row["owner"], policy.reuse_blocker(row, scope, tree, granted),
               bool(recovery.get("verificationOnly") and "src/application" not in recovery["owns"]
                    and recovery["fixes"] == item["fixes"])]


def prove(work):
    rows = list(observations())
    assert len(rows) == len(CASES) * 16 and {r[0] for r in rows} == set(policy.ROUTES)
    def literal(v):
        return str(v).upper() if isinstance(v, bool) else json.dumps(v)
    body = ",\n".join("<<" + ", ".join(map(literal, row)) + ">>" for row in rows)
    (work / "Observations.tla").write_text("---- MODULE Observations ----\nRows == {" + body + "}\n====\n")
    shutil.copy(HERE / "Verification.tla", work)
    for mutant, name in enumerate([None, *NAMES]):
        config = f"INIT Init\nNEXT Next\nCONSTANT Mutant = {mutant}\nINVARIANT " + " ".join(NAMES)
        result = formal._tlc(str(work), "Verification", config)
        if name:
            assert result["violated"] == name, result["output"]
            print("Caught", name)
        else:
            assert result["exitCode"] == 0 and result["distinct"] == 113, result["output"]
            print(len(rows), "observations,", result["distinct"], "states")


def prove_pruning(work):
    """Compare all forward DAGs on three producers with independent reachability from every consumer."""
    from swarm import measure_graph
    nodes = ("a", "b", "c")
    consumers = ("check", "spec-conformance")

    def subsets(names):
        return [set(subset) for size in range(len(names) + 1)
                for subset in itertools.combinations(names, size)]

    cases = 0
    caught = set()
    for failed in subsets((*nodes, ".no-replay")):
        root = work / ("fail-" + "-".join(sorted(failed)))
        for name in failed:
            (root / name).mkdir(parents=True)
            (root / name / "result.json").write_text(json.dumps(dict(ok=False, failedProducer=name, output=name)))
        for edges in subsets(list(itertools.combinations(nodes, 2))):
            graph = dict(order=nodes, nodes={n: {"needs": [a for a,b in edges if b == n]} for n in nodes})
            for targets in itertools.product(subsets(nodes), repeat=2):
                graph["users"] = dict(zip(consumers, targets))
                # Oracle follows forward edges from each source. The scheduler walks backwards.
                reachable = {n: {n} for n in nodes}
                for a in reversed(nodes):
                    for b in nodes:
                        if (a, b) in edges:
                            reachable[a].update(reachable[b])
                for n in set(nodes) - failed:
                    uses = [i for i,target in enumerate(targets) if target & reachable[n]]
                    if not uses:
                        continue
                    lost = [(i == 1 and ".no-replay" in failed) or any(
                        targets[i] & reachable[f] for f in failed if f in nodes) for i in uses]
                    decision = measure_graph.obsolete(root, measure_graph.demand(graph, consumers, n))
                    assert bool(decision) == all(lost), (edges, targets, failed, n, decision)
                    if decision:
                        assert decision["failedProducer"] in failed
                        caught.add("never prune")
                    if any(lost) and not all(lost):
                        caught.add("prune on first failure")
                    cases += 1
    assert len(caught) == 2
    print(cases, "pruning decisions, both faulty policies rejected")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory() as folder:
        prove(Path(folder))
        prove_pruning(Path(folder))
