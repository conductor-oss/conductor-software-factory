"""Live checks for incorrect Conductor dispatches. Uses one online domain and local, disposable repositories."""
from pathlib import Path
import sys
import tempfile
import time

from prove_workstream_recovery import api, coder, fixture, git, observe, start, worker_domain


def watch(wid, expected, *, seconds=100):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        wf = observe(wid)
        if expected(wf):
            return wf
        if wf["status"] != "RUNNING":
            break
        time.sleep(.4)
    raise AssertionError([(t["referenceTaskName"], t["status"], t["outputData"].get("reason")) for t in wf["tasks"]])


def cleanup(wid, name):
    wf = api("GET", "/workflow/" + wid)
    if wf["status"] == "RUNNING" and wf["workflowName"] == name:
        api("DELETE", "/workflow/" + wid + "?reason=Disposable+dispatch+observation+complete")


def action(wf, name):
    return [t for t in wf["tasks"] if t["taskType"] == name]


def has_hold(wf):
    return any(t["outputData"].get("action") == "held" for t in wf["tasks"])


def branch(root, domain, script):
    graph, values = fixture(root, domain)
    (root / "producer.py").write_text(script)
    (root / "prerequisite.py").write_text("# unused input\n")
    git.git(str(root), "add", ".")
    git.git(str(root), "commit", "-qm", "Bind the evaluation scenario")
    loop = next(loop for stream in graph["tasks"][0]["forkTasks"] for loop in stream
                if "producer" in loop["taskReferenceName"])
    prep, source, report, check, release = loop["loopOver"]
    report["inputParameters"].pop("live")
    report["inputParameters"]["expression"] = ("(function(){return {status:'success',claim:$.claim,"
                                               "structured:{done:true,summary:'Committed fixture',files:[]}};})();")
    loop["loopOver"] = [prep, report, check, release]
    return loop, values


def run(root, domain, case, program, expected):
    loop, values = branch(root, domain, program)
    prep, report, check, release = loop["loopOver"]
    name = "csf_dispatch_" + case
    tasks = [loop]
    if case == "drift":
        check["startDelay"] = 3
    if case == "conflict":
        # Submit a different exit status from the one independently retained outside the checkout.
        ref = check["taskReferenceName"]
        altered = dict(type="INLINE", name="change", taskReferenceName="change", inputParameters={
            "input": coder._out(ref), "evaluatorType": "graaljs",
            "expression": "(function(){var r=$.input;r.results[0].exitCode=0;r.results[0].outcome='PASS';return r;})();"})
        loop["loopOver"].insert(-1, altered)
        release["inputParameters"]["ownChecks"][ref] = coder._out("change", "result")
    if case == "expired":
        # Even a real ticket cannot launch another session after its release.
        loop["loopOver"].append(coder._simple("coding_agent", "unexpected", dict(
            templateKey="swarm_coder_work", worktreePath=str(root), spendRunId=values["runId"],
            feedbackItem="producer", claim=coder._out(prep["taskReferenceName"], "claim"),
            prompt="Read only. Report the word test.")))
    if case == "wrong_worker":
        # Simulate a bad compiler which bypasses preparation entirely. A delivery
        # has no ticket and must never reach a provider, even without item metadata.
        tasks = [coder._simple("coding_agent", "unexpected", dict(templateKey="swarm_coder_work",
                 worktreePath=str(root), spendRunId=values["runId"], prompt="Read only. Report the word test."))]
    wid = start(dict(name=name, version=1, schemaVersion=2, tasks=tasks), values, domain)
    try:
        if case == "restore":
            first = watch(wid, has_hold)
            assert action(first, "swarm_item_release")[0]["outputData"]["owners"] == ["harness"]
            tree = git.working_tree(str(root))
            (root.parent / "outside" / "fixture_package.py").write_text("ready = True\n")
            wf = watch(wid, lambda w: w["status"] == "COMPLETED")
            assert tree == git.working_tree(str(root))
            assert len(action(wf, "check_run")) == 2
        else:
            if case == "drift":
                watch(wid, lambda w: len(action(w, "swarm_item_prep")) > 1 and
                      action(w, "swarm_item_prep")[1]["status"] == "COMPLETED")
                (root / "prerequisite.py").write_text("# changed comment, same failing case\n")
            wf = watch(wid, has_hold)
        releases = [t["outputData"] for t in action(wf, "swarm_item_release")]
        actions = [o["action"] for o in releases]
        print(case, actions, flush=True)
        assert actions == expected, actions
        if case == "drift":
            assert len({t["outputData"]["results"][0]["ranOn"] for t in action(wf, "check_run")}) == 2
        if case in ("wrong_worker", "expired"):
            result, = action(wf, "coding_agent")
            assert result["outputData"]["action"] == "held" and "session_id" not in result["outputData"]
        if case == "conflict":
            assert "receipt" in releases[0]["reason"]
    finally:
        cleanup(wid, name)


def exercise(root, domain):
    outside = root / "outside"
    outside.mkdir()
    real = """import unittest
class TestOne(unittest.TestCase):
    def test_product(self):
        self.assertEqual(1, 2)
unittest.main()
"""
    setup = real.replace("    def test_product", "    def setUp(self):\n        self.fail('fixture')\n    def test_product")
    tap = "import os\nos.execvp('node',['node','--test-reporter=tap','--input-type=module','-e',%r])\n"
    node = "import {test,before} from 'node:test'\nimport assert from 'node:assert/strict'\n"
    for case, program, expected in [
        ("wrong_worker", "", []),
        ("expired", real.replace("1, 2", "1, 1"), ["accepted"]),
        ("conflict", real, ["held"]),
        ("restore", f"import sys\nsys.path.insert(0,{str(outside)!r})\nfrom fixture_package import ready\nassert ready\n",
         ["recheck", "accepted"]),
        ("setup", setup, ["architect", "held"]),
        ("mention", "raise SystemExit('Previous error: AssertionError')", ["architect", "held"]),
        ("tap_setup", tap % (node + "before(()=>{throw Error('setup')}); test('case',()=>{})"), ["architect", "held"]),
        ("tap_skip", tap % (node + "test.skip('case',()=>{})"), ["architect", "held"]),
        ("tap_assertion", tap % (node + "test('case',()=>assert.equal(1,2))"), ["repair", "architect", "held"]),
        ("drift", real, ["repair", "architect", "held"]),
    ]:
        if not sys.argv[1:] or case in sys.argv[1:]:
            run(root / case, domain, case, program, expected)


if __name__ == "__main__":
    domain = worker_domain.local()
    if not domain or domain not in worker_domain.online(api("GET", "/tasks/queue/polldata?taskType=check_run")):
        raise SystemExit("Select the existing local worker domain")
    with tempfile.TemporaryDirectory(prefix="csf-admission-") as tmp:
        exercise(Path(tmp), domain)
