"""Bounded TLC proofs and a read-only check of historical QA passes against the proposed contract."""
import argparse
from pathlib import Path
import sys
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "workers"))
from common import formal

FAULTS = {
    "QAExecution": {
        "exitOnly": "TypedEvidence",
        "ignoreBinding": "TypedEvidence",
        "loseAssertion": "TypedEvidence",
        "rebuild": "OnePreparation",
        "race": "OneOwner",
        "overwrite": "OneOwner",
        "repeat": "OnlyAuthorizedRepeat",
        "stale": "ExactVersion",
        "barrier": "IndependentReady",
    },
    "QAReport": {
        "reviewAll": "OnlyAmbiguityInvestigated",
        "hypothesis": "NoInventedRequirement",
        "dropFailure": "ExactEvidence",
        "wrongID": "RulingBoundToID",
        "lostID": "RulingBoundToID",
        "anyPass": "NoFalsePass",
        "hide": "NoSilentLoss",
        "empty": "NoEmptyPass",
        "keepOnlyPass": "KeepReproducible",
        "learnGap": "NoUnverifiedLearning",
        "split": "ConsistentPublication",
        "premature": "CompleteCoverage",
    },
}


def prove():
    for module, faults in FAULTS.items():
        cfg = (HERE / f"{module}.cfg").read_text()
        proof = formal._tlc(str(HERE), module, cfg)
        if proof["exitCode"] or proof["distinct"] < 2:
            raise SystemExit(proof["output"])
        print(f"{module} explored {proof['distinct']} distinct states, including the progress check")
        for fault, expected in faults.items():
            mutant = cfg.replace('Fault = "none"', f'Fault = "{fault}"')
            result = formal._tlc(str(HERE), module, mutant)
            if result["violated"] != expected:
                raise SystemExit(f"Expected {fault} to violate {expected}\n{result['output']}")
            print(f"  rejected {fault} via {expected}")


def audit(execution):
    """Check a necessary condition for a pass. Old workflows lack sealed obligations and attempt IDs."""
    from common.conductor_config import api

    wf = api("GET", f"/workflow/{execution}?includeTasks=true")
    if (wf["workflowName"], wf["status"], wf["output"].get("verdict")) != ("qa", "COMPLETED", "QA_PASSED"):
        raise SystemExit("Expected a completed QA execution reporting QA_PASSED")

    def single(kind):
        rows = [t["outputData"] for t in wf["tasks"] if t["taskType"] == kind and t["status"] == "COMPLETED"]
        if len(rows) != 1:
            raise SystemExit(f"Expected exactly one completed {kind} for this single-round audit")
        return rows[0]

    results = single("qa_measure")["results"]
    report = single("qa_round")["qa"]
    keys = [r.get("id") for r in results]
    if not all(keys) or len(set(keys)) != len(keys):
        raise SystemExit("Missing or duplicate measured IDs")
    # This gives the legacy system the benefit of the doubt on recovery. Even
    # allowing earlier setup errors, each reported pass needs a passing receipt.
    decisions = []
    for row in results:
        runs = row.get("runs", [])
        passed = any(r.get("outcome") == "PASS" and r.get("exitCode") == 0 and not r.get("stalled")
                     for r in runs)
        failed = any(r.get("outcome") == "ASSERTION_FAILED" for r in runs)
        decisions.append("passed" if row.get("status") == "passed" and passed and not failed else "gap")
    print(f"Measured {len(keys)} IDs, {decisions.count('passed')} with passing evidence, "
          f"{decisions.count('gap')} without it")
    if (report.get("verdict") != "QA_PASSED" or report.get("complete") is not True
            or report.get("tests") != len(keys) or report.get("findings") or report.get("defects")):
        raise SystemExit("Published pass conflicts with the round report")

    # Only project the number of IDs and indices with gaps. No repository text,
    # identifiers, commands or output are passed to the model checker.
    missing = ", ".join(str(i) for i, d in enumerate(decisions, 1) if d == "gap")
    cfg = (f"INIT Init\nNEXT Next\nCONSTANTS Count = {len(keys)} Missing = {{{missing}}}\n"
           "INVARIANT ObservedPass\n")
    result = formal._tlc(str(HERE), "QAObserved", cfg)
    if result["violated"] == "ObservedPass":
        print("REJECTED by ObservedPass. A sibling pass cannot cover a missing result.")
        return 1
    if result["exitCode"] or result["distinct"] != 1:
        raise SystemExit(result["output"])
    print("No contradiction in measured IDs. Plan coverage and execution uniqueness remain unverified.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execution", type=UUID, help="audit one completed, single-round QA pass on Conductor")
    args = parser.parse_args()
    if args.execution:
        sys.exit(audit(args.execution))
    prove()
