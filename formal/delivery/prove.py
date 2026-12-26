"""Bounded exhaustive conformance for evidence, publication and one recursive repair.

Enumerate two named contexts, one required. The handoff graph has one edge per
independent fact that can be lost or become stale. Replay both terminal and repair
transitions against the worker's pure reducer. A completed child is the same
contract as its parent, so this boundary is reused at each recursion depth.
"""
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workers"))
from common import delivery, links

SHA, PUSH, FIX, STALE = (digit * 40 for digit in "abcd")
REF = links.parse("https://github.com/example/project/pull/1")
PR = {"number": 1, "url": REF.url, "head": PUSH}
CONTRACT = delivery.contract({"requiredChecks": ["local"], "requiredCi": ["build"]},
                             {"target": REF.as_dict(), "publish": "pr"})


def main():
    count, caught = 0, set()
    states = [None, "skipping", "pending", "fail", "cancel", "unknown", "pass"]
    for first, second, required in product(states, states, (False, True)):
        rows = [{"name": name, "bucket": state} for name, state in (("build", first), ("extra", second)) if state]
        allowable = {None, "pass", "skipping"}
        green = first in allowable and second in allowable and (first == "pass" or (not required and second == "pass"))
        assert (delivery.classify_ci(rows, ["build"] if required else []) == "green") == green, rows
        count += 1

    gates = ("verified", "measured", "published", "bound", "sameRequest", "current", "observed", "passed", "covered")
    for values in product((False, True), repeat=len(gates)):
        verified, measured, published, bound, same, current, observed, passed, covered = values
        local = {"delivered": verified, "head": SHA, "passedChecks": ["local"] if measured else []}
        pr = {**PR, "url": REF.url if same else "https://github.com/other/project/pull/1",
              "head": PUSH if current else STALE}
        publication = {"published": published, "sourceHead": SHA if bound else STALE, "pushed": {"head": PUSH},
                       "pullRequest": pr}
        for repair in (False, True):
            ci = {"head": PUSH if observed else STALE, "state": "green" if passed else "red",
                  "checks": [{"bucket": "pass", "name": "build" if covered else "extra"}]}
            child = {}
            if repair:
                ci.update(state="red", next="followup", failing=["security"])
                child = {"delivery": {"contract": CONTRACT, "delivered": passed, "verdict": "DELIVERED",
                                     "ci": "green", "checks": ["local"], "localHead": FIX,
                                     "passedCi": ["build", "security"] if covered else ["build"],
                                     "pullRequest": {**PR, "head": FIX}, "publishedHead": FIX}}
            actual = delivery.settle(CONTRACT, local, publication, ci, child)
            assert actual["delivered"] == all(values), (values, repair, actual)
            if actual["delivered"]:
                assert actual["publishedHead"] == (FIX if repair else PUSH)
            for index, gate in enumerate(gates):
                # Mutate the model by removing one obligation at a time.
                if all(values[:index] + values[index+1:]) != actual["delivered"]:
                    caught.add((repair, gate))
            count += 1
        for mode, expected in (("none", verified and measured), ("branch", all(values[:4]))):
            contract = delivery.contract({"requiredChecks": ["local"]}, {"publish": mode})
            assert delivery.settle(contract, local, publication, {})["delivered"] == expected
            count += 1
    assert len(caught) == 2 * len(gates)
    print(f"{count} observations conform. All {len(caught)} weakened contracts distinguished.")


if __name__ == "__main__":
    main()
