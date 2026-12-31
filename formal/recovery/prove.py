"""Check the proposed factory contract and swarm_coder recovery. No workers or tasks start."""
import argparse
from collections import Counter
from pathlib import Path
import re
import shutil
import sys
import tempfile
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "workers"))
from common import check_outcomes, formal, round_graph

# A mutant must violate the named property, not just fail to parse or run.
PROPOSED = {
    "FactoryDecision": {
        "overlap": "OneDecision",
        "missingTool": "OnlyObservedDefects",
        "editAll": "Authority",
        "reset": "NoRepeat",
        "skipPass": "EvidenceRequired",
        "lostReply": "UnknownIsNotRetry",
        "freeRetry": "Gated",
    },
    "ReceiptFold": {
        "old": "Canonical",
        "untrusted": "Canonical",
        "lastWins": "NoLostFailure",
        "anyPass": "AllRequired",
        "conflictPass": "Quarantine",
    },
    "EffectProtocol": {
        "resend": "UniqueSend",
        "oldWorker": "CurrentOwner",
        "staleSend": "AuthorityAtSend",
        "overspend": "WithinBudget",
        "refundUnknown": "RetainExposure",
        "invent": "Truthful",
        "publishStale": "CurrentPublication",
    },
    # Proposed evidence contract. These models do not certify the live adapters.
    "CheckEvidence": {
        "log": "OnlyExecutedFailures",
        "hook": "OnlyExecutedFailures",
        "skip": "OnlyExecutedPasses",
        "stale": "OnlyExecutedPasses",
    },
    "CheckLoop": {
        "tree": "NoRepeatSpend",
        "ignoreGap": "RepairHasWitness",
        "park": "FirstRepairRequired",
        "drop": "Accounted",
        "trustReport": "HandoffHasProof",
        "publishStale": "HandoffHasProof",
        "missWake": "WakeEnabled",
    },
    "ReviewLoop": {
        "repeat": "UniqueActions",
        "lastOnly": "UniqueActions",
        "takeWord": "NoUnprovenRepair",
        "emptyRound": "ReviewNeedsProgress",
        "waive": "NoSilentWaiver",
        "forget": "UniqueActions",
    },
}

FAULTS = {
    **PROPOSED,
    "Routing": {
        "legacy": "NoUnauthorizedWork",
        "exitMeansPass": "NoFalseRelease",
        "ignoreSeen": "OneDecision",
        "dropOwner": "ExactRecovery",
        "noRepair": "GenuineRepair",
        "noAccept": "HealthyRelease",
        "noAction": "HasDestination",
        "treatBlockerAsBug": "NoUnauthorizedWork",
    },
    "Scheduler": {
        "reset": "AttemptAccounting",
        "redeliver": "AttemptAccounting",
        "leak": "DependencySafety",
        "releaseOnExit": "GreenOnly",
        "barrier": "NoGlobalBarrier",
        "retest": "ChangedBeforeRerun",
        "ignoreRecovery": "CanResume",
    },
    "Claims": {
        "staleRead": "Unique",
        "invalidated": "Current",
        "forget": "Durable",
    },
}


def require(ok, problem):
    if not ok:
        raise ValueError(problem)


def check(module, cfg, violation=None, folder=HERE):
    result = formal._tlc(str(folder), module, cfg, dump="bounded")
    if violation:
        ok = result["violated"] == violation and result["exitCode"] != 0
    else:
        ok = result["exitCode"] == 0 and result["distinct"] > 0 and not result.get("tooLarge")
    if not ok:
        raise RuntimeError(f"{module} expected {violation or 'success'}\n{result['output']}")
    return result


def compare_execution():
    """Feed the production decisions back into TLC, including all simultaneous gates."""
    from itertools import product
    from common import execution, runner_evidence
    domains = ("build", "qa", "product", "review", "exact", "chore")
    observations = ("proved", "mismatch", "prerequisite", "gap", "conflict", "stale")
    gates = ("unknownEffect", "cancel", "access", "budget")
    samples = []
    for flow, obs, history, flags in product(domains, observations, ("fresh", "attempted", "diagnosed"),
                                               product((False, True), repeat=4)):
        denied = {k for k, present in zip(gates, flags) if present}
        action = execution.decide(flow, obs, history, denied)
        case = f'[flow |-> "{flow}", observation |-> "{obs}", history |-> "{history}", gates |-> {literal(denied)}]'
        samples.append(f'<<{case}, {literal([action])}>>')
    check_projection("FactoryDecision", samples, "Choices(pair[1]) = pair[2]", 1728)
    readings = []
    for binding, phase, ran, comparison, code, mention in product(
            ("current", "missing", "conflict", "stale", "wrongTarget"),
            ("discovery", "setup", "body", "teardown"), (True, False),
            ("equal", "different", "skip", "unknown"), (0, 1, 137), (True, False)):
        verdict = runner_evidence.judge(binding, phase, ran, comparison, code)
        row = (f'[binding |-> "{binding}", phase |-> "{phase}", ran |-> {str(ran).upper()}, '
               f'comparison |-> "{comparison}", exit |-> {code}, mention |-> {str(mention).upper()}]')
        readings.append(f'<<{row}, "{verdict}">>')
    check_projection("CheckEvidence", readings, "Judge(pair[1]) = pair[2]", 960)


def check_projection(module, samples, invariant, count):
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(HERE / (module + ".tla"), tmp)
        # Bind the parent model's state variables as well as the sample.
        variable = "x" if module == "FactoryDecision" else "obs"
        variables = "<<" + variable + ", pair>>"
        Path(tmp, "Projection.tla").write_text(
            f"---- MODULE Projection ----\nEXTENDS {module}\nVARIABLE pair\n"
            "Cases == {\n" + ",\n".join(samples) + "\n}\n"
            f"Start == pair \\in Cases /\\ {variable} = pair[1]\n"
            f"Stutter == UNCHANGED {variables}\nMatches == {invariant}\n====\n")
        result = check("Projection", 'INIT Start\nNEXT Stutter\nCONSTANT Fault = "none"\nINVARIANT Matches\n',
                       folder=Path(tmp))
        require(result["distinct"] == count, "Missing production " + module + " decisions")
        print(f"  {count} production decisions matched {module}")


def prove():
    compare_execution()
    for module, faults in FAULTS.items():
        cfg = (HERE / (module + ".cfg")).read_text()
        proof = check(module, cfg)
        label = "Proposed " if module in PROPOSED else ""
        print(f"{label}{module} explored {proof['distinct']} states")
        if module == "FactoryDecision":
            require(proof["distinct"] == 6 * 6 * 3 * 2**4, "Missing workflow decision combinations")
        if module == "ReceiptFold":
            require(proof["distinct"] == 2**8, "Missing receipt arrival subsets")
        if module == "Routing":
            require(proof["distinct"] == 2 * (2 ** len(check_outcomes.ROUTES)) * 16,
                    "Outcome matrix changed. Reconcile with check_outcomes.ROUTES.")
        for fault, name in faults.items():
            # Check the intended failure in isolation. Concurrent TLC workers
            # can otherwise find a different violated invariant first.
            prefix = cfg.split("INVARIANT", 1)[0].replace('Fault = "none"', f'Fault = "{fault}"')
            check(module, prefix + f"INVARIANT {name}\n", name)
            print(f"  rejected {fault} via {name}")
    # Compare all simultaneous combinations with the real classifier's owner table.
    from itertools import combinations, product
    names = sorted(check_outcomes.ROUTES)
    cases = []
    for n in range(len(names) + 1):
        for rows in combinations(names, n):
            for accepted, again, done in product((False, True), repeat=3):
                for claimed in (False, True):
                    target = {"hold"} if claimed else expected(set(rows), accepted, again, done)
                    require(check_outcomes.destinations(rows, accepted, again, done, claimed=claimed) == target,
                            f"Worker disagrees on {rows} {accepted} {again} {done} {claimed}")
                cases.append((set(rows), accepted, again, done, not accepted))
    print(f"  {len(cases)*2} production decisions agree with the contract")
    compare(cases, "proposed")
    print(f"  {len(cases)} release combinations agree with the routing contract")
    # Retain minimal witnesses without retaining any private history. The
    # observed successor is checked independently against the original guard.
    for outcomes in ({"UNRESOLVED"}, {"DEPENDENCY_BLOCKED"}, {"PASS", "UNRESOLVED"}):
        witness = [(outcomes, False, False, True, True)]
        compare(witness, "observed", "AuthorizedWork")
        compare(witness, "proposed")
        print("  rejected current dispatch and verified proposed route for", "+".join(sorted(outcomes)))
    controls = [({"ASSERTION_FAILED"}, False, True, True, True), ({"PASS"}, True, False, True, False)]
    for mode in ("observed", "proposed"):
        compare(controls, mode)
    print("  preserved assertion repair and clean acceptance")


def expected(rows, accepted, again, done):
    """Independent reference using the production owner table for each blocker."""
    owners = {check_outcomes.ROUTES[r][0] for r in rows if check_outcomes.blocked({"outcome": r})}
    if owners:
        return owners
    if done and accepted and not again and rows == {"PASS"}:
        return {"accepted"}
    if done and not accepted and again and "ASSERTION_FAILED" in rows:
        return {"implementer"}
    return {"architect"}


def literal(values):
    # Never interpolate task names, scripts or diagnostic text into a TLC config.
    require(all(re.fullmatch(r"[A-Za-z_ ]+", v) for v in values), "Unexpected TLC label")
    return "{" + ",".join(f'"{x}"' for x in sorted(values)) + "}"


def compare(samples, mode, violation=None):
    lines = []
    for index, (rows, accepted, again, done, dispatched, *actual) in enumerate(samples, 1):
        dest = expected(rows, accepted, again, done)
        flags = ",".join(str(b).upper() for b in [accepted, again, done, dispatched])
        seen = actual[0] if actual else set()
        lines.append(f"<<{index},{literal(rows)},{flags},{literal(dest)},{literal(seen)}>>")
    cfg = f'INIT Init\nNEXT Next\nCONSTANT Mode = "{mode}"\n'
    if violation:
        cfg += "INVARIANT MatchesHistory AuthorizedWork\n"
    else:
        cfg += "INVARIANT MatchesHistory AuthorizedWork NoFalseRelease FollowsOwner\n"
    with tempfile.TemporaryDirectory() as tmp:
        for source in ("RecoveryPolicy.tla", "Observed.tla"):
            shutil.copy(HERE / source, tmp)
        Path(tmp, "Observations.tla").write_text(
            "---- MODULE Observations ----\nSamples == {\n" + ",\n".join(lines) + "\n}\n====\n")
        result = check("Observed", cfg, violation, Path(tmp))
    if not violation:
        require(result["distinct"] == len(samples), "Incomplete sample projection")


def observe(wf):
    """Project only direct, unambiguous workstream edges from a historical revision."""
    require(wf["workflowName"] in round_graph.WORK_GRAPH_NAMES, "Supply the child work graph execution ID")
    by_ref = {}
    for task in wf["tasks"]:
        if task.get("retried"):
            continue
        ref = task["referenceTaskName"]
        require(ref not in by_ref, "Ambiguous task reference")
        by_ref[ref] = task

    samples, transitions, resets = [], [], []
    for t in by_ref.values():
        if t["taskType"] != "swarm_item_release" or t["status"] != "COMPLETED":
            continue
        ref = t["referenceTaskName"]
        loop, sep, iteration = ref.rpartition("_release__")
        require(sep and iteration.isdecimal() and int(iteration) == t["iteration"], "Unknown release shape")
        n = int(iteration)
        control = by_ref[loop]
        definition = control["workflowTask"]
        # Match the actual stored guard and body. Never execute JavaScript from a workflow.
        guard = re.sub(r"\s+", "", definition["loopCondition"])
        require(guard == "(function(){return$." + loop + "_release.accepted!==true;})();",
                "Not the legacy acceptance-only guard")
        body = definition["loopOver"]
        require([x["taskReferenceName"] for x in (body[0], body[1], body[-1])] ==
                [loop + "_prep", loop + "_work", loop + "_release"]
                and body[1]["name"] == "coding_agent"
                and body[1]["inputParameters"].get("templateKey") == "swarm_coder_work",
                "Not a direct return to this implementer")
        following = by_ref.get(f"{loop}_work__{n + 1}")
        if following is None and control["status"] != "COMPLETED":
            print(f"  excluded open or interrupted tail after {ref}")
            continue
        if following:
            require(following["taskType"] == "coding_agent" and following["iteration"] == n + 1
                    and following["seq"] > t["seq"] and following["scheduledTime"] >= t["endTime"],
                    "Ambiguous ordering of work after release")
        data, output = t["inputData"], t["outputData"]
        accepted, again = output.get("accepted"), output.get("again")
        require(type(accepted) is bool and type(again) is bool, "Incomplete release decision")
        require(bool(following) == (not accepted), "Observed successor disagrees with stored guard")
        item = data["item"]
        required = set(item.get("checks") or []) | set(item.get("fixes") or [])
        work = by_ref[f"{loop}_work__{n}"]["outputData"]
        require(data["work"].get("structured") == work.get("structured"), "Wrong work report")
        done = work.get("status") == "success" and (work.get("structured") or {}).get("done") is True
        outcomes, ids, trees = set(), set(), set()
        for name, report in data["ownChecks"].items():
            source = by_ref[f"{name}__{n}"]
            require(source["taskType"] == "check_run" and source["status"] == "COMPLETED"
                    and report["results"] == source["outputData"]["results"], "Unbound evidence")
            for row in report["results"]:
                kind = row["outcome"]
                require(kind in check_outcomes.ROUTES and row["owner"] == check_outcomes.ROUTES[kind][0],
                        "Unrecognized outcome or mismatched owner")
                require(row["id"] not in ids and row.get("ranOn"), "Duplicate or unbound check")
                ids.add(row["id"])
                outcomes.add(kind)
                trees.add(row["ranOn"])
        require(ids == required and ids, "This projection requires the complete named result set")
        if following and expected(outcomes, accepted, again, done) == {"implementer"}:
            # Check the data carried to the next attempt independently of the
            # control edge. A later green result can mask a reset to item 1.
            prep = by_ref[f"{loop}_prep__{n + 1}"]
            require(prep["taskType"] == "swarm_item_prep" and t["seq"] < prep["seq"] < following["seq"],
                    "Cannot establish next attempt")
            prior = int(item.get("attempt") or 1)
            offered = int(output["next"].get("attempt") or 1)
            received = int(prep["inputData"]["item"].get("attempt") or 1)
            if prior + 1 != offered or offered != received:
                resets.append((t["taskId"], prep["taskId"], prior, offered, received))
        samples.append((outcomes, accepted, again, done, bool(following)))
        transitions.append((t, following, len(ids), trees))
    require(samples, "No settled release transitions found")
    return samples, transitions, resets


def audit(execution):
    from common.conductor_config import api
    wf = api("GET", f"/workflow/{execution}?includeTasks=true")
    samples, edges, resets = observe(wf)
    bad = [i for i, (rows, accepted, again, done, dispatched) in enumerate(samples)
           if dispatched and expected(rows, accepted, again, done) != {"implementer"}]
    decisions = Counter("+".join(sorted(expected(*s[:4]))) for s in samples)
    print(execution, wf["status"], len(samples), "settled releases,", sum(t[2] for t in edges), "checks,",
          len(set.union(*(t[3] for t in edges))), "tested trees")
    print("Destinations for individual inputs", dict(decisions))
    compare(samples, "observed", "AuthorizedWork" if bad else None)
    if bad:
        t, successor, _, _ = edges[bad[0]]
        print(f"REJECTED {len(bad)} unauthorized dispatches. First release {t['taskId']} "
              f"followed by {successor['taskId']}")
    else:
        print("Compatible observed routing decisions")
    if resets:
        release, prep, prior, offered, received = resets[0]
        print(f"REJECTED {len(resets)} attempt handoffs. First release {release} at {prior} "
              f"offered {offered}, prep {prep} received {received}")
    # Replay one decision at a time, not a fictitious history after divergence.
    compare(samples, "proposed")
    print("Proposed decisions conform on every sampled input")
    return bool(bad or resets)


def candidate(execution):
    """Bind the new contract to Conductor tasks, including the actual next preparation."""
    from common.conductor_config import api
    wf = api("GET", f"/workflow/{execution}?includeTasks=true")
    tasks = {t["referenceTaskName"]: t for t in wf["tasks"] if not t.get("retried")}
    samples, actions, accepted_at = [], Counter(), {}
    for ref, t in tasks.items():
        if t["taskType"] != "swarm_item_release":
            continue
        data, output = t["inputData"], t["outputData"]
        loop, sep, n = ref.rpartition("_release__")
        require(sep and n.isdecimal(), "Unrecognized candidate release")
        prep = tasks[f"{loop}_prep__{n}"]
        issued = prep["outputData"]
        item = data["item"]
        require(item["id"] == issued["itemId"], "Mismatched workstream")
        require(issued["claim"] == data["work"]["claim"], "Unbound work receipt")
        require(output["attempt"] == issued["issuedItem"]["attempt"], "Release lost its issued attempt")
        for parent in prep["inputData"].get("predecessors", []):
            require(parent in accepted_at and accepted_at[parent] <= prep["scheduledTime"],
                    "A consumer started without accepted evidence")
        results = []
        for name, part in data["ownChecks"].items():
            check = tasks[f"{name}__{n}"]
            require(check["status"] == "COMPLETED" and part["results"] == check["outputData"]["results"],
                    "Unbound check evidence")
            results.extend(part["results"])
        required = set(item.get("checks", [])) | set(item.get("fixes", []))
        require(required and len(results) == len(required) and {r["id"] for r in results} == required,
                "Incomplete result set")
        require(all(r["ranOn"] and r["item"] == item["id"] for r in results), "Unbound tree or item")
        work = data["work"]
        done = work.get("status") == "success" and (work.get("structured") or {}).get("done") is True
        action = output["action"]
        actions[action] += 1
        successor = tasks.get(f"{loop}_prep__{int(n)+1}")
        dispatched = False
        if action == "accepted":
            require(t["status"] == "COMPLETED" and output["accepted"] and not successor, "Invalid exit")
            accepted_at[item["id"]] = t["endTime"]
        elif action == "held":
            require(not successor and t["status"] in ("IN_PROGRESS", "SCHEDULED"), "Leaking hold")
        else:
            require(successor and successor["scheduledTime"] >= t["endTime"], "Missing or early successor")
            received = successor["outputData"]
            require(received["workstreamAction"] == action, "Action changed in transit")
            dispatched = action == "repair"
            require(received["issuedItem"]["attempt"] == output["attempt"] + int(dispatched),
                    "Unjustified attempt increment or reset")
            if dispatched:
                require(output["next"] == received["issuedItem"], "Authorized repair was replaced")
            agent = tasks.get(f"{loop}_work__{int(n)+1}")
            if agent and agent["taskType"] == "coding_agent" and received["worker"] == "swarm_coder_resume":
                # Precompiled graphs had a static worker name. The compatibility
                # dispatch must return the saved report without a provider call.
                resume = agent["outputData"]
                require(action == "recheck" and "claim" not in agent["inputData"]
                        and resume.get("claim") == received["claim"] and resume.get("costUsd") == 0
                        and resume.get("reused") == "workstream implementation", "Unverified legacy resume")
            elif agent:
                require(agent["taskType"] == received["worker"], "Unexpected worker")
                require((agent["inputData"].get("templateKey") == "swarm_coder_work"
                         and agent["taskType"] == "coding_agent") == dispatched, "Unauthorized coding session")
        samples.append(({r["outcome"] for r in results}, output["accepted"], output["again"],
                        done, dispatched, set(output["owners"])))
    require(samples, "No candidate decisions")
    compare(samples, "candidate")
    print(execution, "verified live transitions", dict(actions))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execution", type=UUID, action="append",
                        help="read a recorded work graph from Conductor (repeatable)")
    parser.add_argument("--candidate", type=UUID, action="append",
                        help="verify a replacement revision's actual dispatches and handoffs")
    args = parser.parse_args()
    for uid in args.candidate or []:
        candidate(uid)
    if args.execution:
        try:
            violations = [audit(uid) for uid in args.execution]
        except Exception as exc:
            parser.exit(2, f"Audit could not complete. {exc}\n")
        sys.exit(int(any(violations)))
    if not args.candidate:
        prove()
