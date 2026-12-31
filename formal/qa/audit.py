"""Compare QA decisions with Conductor, the board, the committed report and actual launches.

Run locally on the machine holding the QA checkouts. No agents or servers are started.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics
import subprocess
import sys
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workers"))
from common import blackboard, conductor_config, qa, qa_live


def require(value, why):
    if not value:
        raise ValueError(why)


def verify(run):
    workflow = conductor_config.api("GET", f"/workflow/{run}?includeTasks=true")
    require(workflow["workflowName"] == "qa" and workflow["status"] == "COMPLETED", "Unfinished QA execution")
    tasks = [t for t in workflow["tasks"] if t["status"] == "COMPLETED"]
    setup = next(t["outputData"] for t in tasks if t["referenceTaskName"] == "setup")
    decisions = [t["outputData"] for t in tasks if t["taskType"] == "qa_round"]
    report, output = decisions[-1]["qa"], workflow["output"]
    require("required" in report and "decisions" in report, "Legacy report lacks a sealed denominator")
    for key in ("verdict", "complete", "counts", "gaps", "suitesNotRun", "assessment"):
        require(output.get(key) == report[key], f"Workflow mismatch for {key}")
    require(str(output["delivered"]).lower() == str(report["complete"]).lower(), "Delivery mismatch")
    records = blackboard.read_facts(str(run), kind="qa_round")
    require(records and records[-1]["data"]["report"] == report, "Board mismatch")
    work = Path(setup["workdir"])
    require(work.is_dir(), "QA checkout missing")
    def committed(file):
        raw = subprocess.check_output(["git", "-C", str(work), "show", decisions[-1]["commit"] + ":" + file])
        return json.loads(raw)
    require(committed(qa.REPORT_JSON) == report, "Committed report mismatch")
    registry = {r["id"] for r in committed(qa.REGISTRY)}
    current = report["decisions"]
    planned = {f"{c['id']}/{name}" for t in tasks if t["taskType"] in ("qa_prepare", "qa_round")
               for c in t["outputData"].get("items", []) for name in c.get("requiredChecks", [])}
    require(planned <= set(report["required"]), "Missing planned ID")
    require(set(current) <= set(report["required"]), "Unaccounted measurement")
    require(len(current) == report["tests"] and Counter(r["status"] for r in current.values()) == report["counts"],
            "Count mismatch")
    seen = set()
    sealed = qa_live.evidence_dir(str(work)) / "attempts"
    ledger = qa_live.read_ledger(str(work))
    for entry in ledger:
        if entry.get("by") != "harness":
            continue
        key = entry["attempt"]
        require(len(key) == 64 and all(c in "0123456789abcdef" for c in key), "Invalid attempt ID")
        require(key not in seen, "Repeated launch of an attempt")
        seen.add(key)
        receipt = json.loads((sealed / key).read_text())
        require(all(entry[k] == receipt[k] for k in ("attempt", "kind", "sha", "exitCode", "purpose")), "Receipt mismatch")
    gaps = set(report["required"]) - set(current)
    findings = set()
    for key, row in current.items():
        status = row["status"]
        runs = row["runs"]
        observations = qa._ran(runs)
        for r in observations:
            require(r.get("reused") or r["attempt"] in seen, "Missing launch or reuse reference for " + key)
        if status in ("confirmed", "partial", "intermittent", "disputed"):
            require(any(r["outcome"] == "ASSERTION_FAILED" for r in observations), "Unproven failure " + key)
            findings.add(key)
        if status == "passed":
            require(observations and observations == runs and all(r["outcome"] == "PASS" for r in runs),
                    "Unproven pass " + key)
        if status in ("passed", "confirmed", "intermittent"):
            require(key in registry, "Lost regression test " + key)
        else:
            require(key not in registry, "Unsettled regression test " + key)
            gaps.add(key)
    require(gaps <= set(report["gaps"]), "Lost coverage gap")
    require(findings == {f["id"] for f in report["findings"]}, "Lost finding")
    require(findings == {k for d in report["defects"] for k in d["tests"]}, "Lost grouped finding")
    complete = not report["gaps"] and not any(s.get("blocked") for s in report["suitesNotRun"])
    require(report["complete"] == complete, "Completeness mismatch")
    require(not report.get("learningAllowed") or (complete and current), "Unverified learning")
    empty = report["scope"].get("mode") == "changes" and not report["required"] and complete
    expected = ("NO_CHANGES" if empty else "QA_FINDINGS" if findings else
                "QA_PASSED" if current and complete else "QA_INCOMPLETE")
    require(report["verdict"] == expected, "Contradictory verdict")
    seconds = (workflow["endTime"] - workflow["startTime"]) / 1000
    cost = float(output["spendUsd"])
    print(run, expected, report["counts"], len(report["gaps"]), "gaps,", len(seen), "launches,",
          f"{seconds:.1f}s, ${cost:.2f}")
    inputs = workflow["input"]
    identity = (report["testedCommit"], report["scope"], report["target"], report["suitesRun"],
                report["host"], setup["qaPlanReuse"], workflow.get("taskToDomain"),
                {k: inputs.get(k) for k in ("modelProfile", "modelPolicySha256", "modelOverrides", "maxWidth",
                                           "maxRounds", "ceilingUsd", "description", "baselines", "restoreHarnessFrom")},
                {k: r["status"] for k, r in current.items()})
    return identity, seconds, cost, complete and bool(current)


def compare(pairs):
    require(len(pairs) >= 3, "Supply at least three matched pairs")
    require(len({run for pair in pairs for run in pair}) == 2 * len(pairs), "Execution reused")
    ratios = []
    for left, right in pairs:
        a, b = verify(left), verify(right)
        require(a[3] and b[3] and a[0] == b[0], "Incomplete or unmatched comparison")
        require(a[1] > 0 and a[2] > 0 and b[1] > 0 and b[2] > 0, "Missing duration or spend")
        ratios.append((b[1] / a[1], b[2] / a[2]))
    for name, samples in zip(("elapsed", "spend"), zip(*ratios)):
        median = statistics.median(samples)
        print(name, "ratios", samples, "median", median, "worst", max(samples))
        require(median < 1, f"No improvement in {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=UUID, nargs="*")
    parser.add_argument("--pair", nargs=2, action="append", type=UUID, metavar=("BEFORE", "AFTER"))
    args = parser.parse_args()
    if not args.runs and not args.pair:
        parser.error("Supply QA execution IDs or matched pairs")
    for run in args.runs:
        verify(run)
    if args.pair:
        compare(args.pair)
