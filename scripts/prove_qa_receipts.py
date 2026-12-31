"""Exercise the actual QA worker with a forged checkout ledger, an empty test and real comparisons."""
import json
import shlex
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from common import qa_run, qa_tools
from prove_workstream_recovery import api, coder, finish, start, worker_domain
from swarm import qa as qa_tasks


def exercise(root, domain):
    checks = root / ".cc/qa/tests/receipt"
    checks.mkdir(parents=True)
    (root / qa_run.BASE_REL).mkdir(parents=True)
    (root / ".cc/qa/app.json").write_text('{"kind":"cli"}')
    qa_tasks.install_runner(str(root))
    assert qa_tools.install_kit()
    steps = []
    targets = {"forged": "ASSERTION_FAILED", "empty": "UNRESOLVED", "green": "PASS", "failure": "ASSERTION_FAILED",
               "exception": "UNRESOLVED", "replay": "PASS"}
    for case, body in [
        ("forged", "qa.assert(false, 'must actually run')"), ("empty", ""),
        ("green", "qa.assert(1+1 === 2, 'sum')"), ("failure", "qa.assert(false, 'defect')"),
        ("exception", "throw Error('test setup')"), ("replay", None),
    ]:
        script = checks / (("green" if case == "replay" else case) + ".mjs")
        if body is not None:
            script.write_text("const qa=await import(process.env.QA_KIT);\nawait qa.main(async()=>{" + body + "});\n")
        cmd = "node " + str(script.relative_to(root))
        steps.append(coder._simple("qa_test_run", case, dict(workdir=str(root), measurement="evidence",
                     job=dict(id=case, key="green" if case == "replay" else case, label=case, command=cmd))))
    argv = shlex.split(steps[0]["inputParameters"]["job"]["command"])
    key, sha = qa_run.execution_key(str(root), argv, False)
    fake = dict(sha=sha, attempt=key, exitCode=0, kind="pass", purpose="primary", out=str(root),
                charter="receipt", command=shlex.join(argv), by="harness")
    trial = root / ".cc-cache/qa-attempts" / key
    trial.parent.mkdir(parents=True)
    trial.write_text(json.dumps(fake))
    (root / qa_run.LEDGER_REL).write_text(json.dumps(fake) + "\n")
    wid = start(dict(name="csf_qa_receipt_evaluation", version=1, schemaVersion=2, tasks=steps), {}, domain)
    tasks = finish(wid)["tasks"]
    actual = {t["referenceTaskName"]: t["outputData"].get("outcome") for t in tasks}
    print(actual, flush=True)
    for task in tasks:
        if actual[task["referenceTaskName"]] != targets[task["referenceTaskName"]]:
            print(task["referenceTaskName"], str(task["outputData"].get("output"))[:350])
    assert actual == targets and tasks[-1]["outputData"]["answeredFromKept"]
    print("Worker proof prevailed. Replayed green from the original receipt.")


if __name__ == "__main__":
    domain = worker_domain.local()
    assert domain and domain in worker_domain.online(api("GET", "/tasks/queue/polldata?taskType=qa_test_run"))
    with tempfile.TemporaryDirectory(prefix="csf-qa-proof-") as tmp:
        exercise(Path(tmp), domain)
