"""Live QA adapter and delivery evaluation. Uses real Node processes, the installed runner and Git."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workers"))
from common import qa, qa_live, qa_tools
from swarm import qa as runner


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(folder):
    work = str(folder)
    base = folder / qa.BASE
    tests = folder / qa.TESTS / "consumer"
    tests.mkdir(parents=True)
    base.mkdir(parents=True)
    (folder / qa.APP_FILE).write_text('{"kind":"cli"}')
    (base / "counter.mjs").write_text("console.log(Number(process.argv[2])+1)")
    (base / "README.md").write_text("Input 3 must print 4.")
    require(qa_tools.install_kit(), "QA kit unavailable")
    runner.install_runner(work)
    env = runner._env(work)
    env.pop("QA_RUN_BY", None)
    marker = folder / "starts"
    test = tests / "counter.mjs"
    command = ["node", test.relative_to(folder).as_posix()]
    argv = [*qa_live.runner(), "--", *command]
    harness = {**env, "QA_RUN_BY": "harness", "QA_ROOT": work,
               "CSF_QA_RECEIPTS": str(qa_live.evidence_dir(work) / "attempts")}

    def script(body):
        test.write_text("""
import fs from "node:fs";
import {execFileSync} from "node:child_process";
const qa = await import(process.env.QA_KIT);
fs.appendFileSync(process.env.QA_ROOT + "/starts", process.env.QA_ATTEMPT + "\\n");
await qa.main(async () => {
  const actual = execFileSync(process.execPath, ["counter.mjs", "3"], {encoding:"utf8"}).trim();
""" + body + "\n});\n")

    def start(environment):
        return subprocess.Popen(argv, cwd=folder, env=environment, start_new_session=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def finish(proc, code):
        output = proc.communicate()[0]
        require(proc.returncode == code, (proc.returncode, output))

    def starts():
        return marker.read_text().splitlines() if marker.exists() else []

    def wait_for_start(n):
        deadline = time.monotonic() + 20
        while len(starts()) < n:
            require(time.monotonic() < deadline, "Fixture did not start")
            time.sleep(0.02)

    def observation(expected):
        rows = qa_live.earlier_runs(qa_live.read_ledger(work), work, "consumer", " ".join(command), False)
        require(len(rows) == 1 and rows[0]["outcome"] == expected, (expected, rows))
        return rows[0]

    script('qa.assert(actual === "4", "expected 4 observed " + actual);')
    first, other = start(harness), start(harness)
    finish(first, 0)
    finish(other, 0)
    finish(start(harness), 0)
    passed = observation("PASS")
    require(len(starts()) == 1, "Duplicate launches")
    print("PASS concurrent harness requests and task retry had one launch")

    helper = tests / "_fixture.json"
    helper.write_text("1")
    script('await new Promise(resolve => setTimeout(resolve, 1250)); qa.assert(false,"expected 5 observed " + actual);')
    slow = start(harness)
    wait_for_start(2)
    script('qa.assert(actual === "4","expected 4 observed " + actual);')
    finish(start(harness), 0)
    finish(slow, 1)
    later = observation("PASS")
    failed = next(row for row in qa_live.read_ledger(work) if row["kind"] == "assertion")
    require("expected 5 observed 4" in (Path(failed["out"]) / "output.txt").read_text(), failed)
    require(len({passed["out"], later["out"], failed["out"]}) == 3, "Artifacts overwritten")
    helper.write_text("2")
    finish(start(harness), 0)
    require(observation("PASS")["attempt"] != later["attempt"], "Changed fixture was ignored")
    print("PASS late assertion preserved separately, new script and changed helper have fresh receipts")

    for body, expected in [('qa.assert(false, "expected 5 observed " + actual);', "ASSERTION_FAILED"),
                           ('throw new Error("FAILED: expected 5 observed 4");', "UNRESOLVED")]:
        script(body)
        finish(start(harness), 1)
        observation(expected)
    test.write_text('console.log("passed");')
    finish(start(harness), 0)
    observation("UNRESOLVED")
    test.write_text("import './missing-dependency.mjs';")
    finish(start(harness), 1)
    require(qa.classify({}, qa_live.earlier_runs(qa_live.read_ledger(work), work, "consumer",
                                               " ".join(command), False)) == "unrunnable", "Broken script counted")
    print("PASS typed assertion, arbitrary exception, untyped exit zero and broken script distinguished")

    script("await new Promise(resolve => setTimeout(resolve, 10000));")
    n = len(starts())
    stopped = start(harness)
    wait_for_start(n + 1)
    os.killpg(stopped.pid, signal.SIGKILL)
    stopped.communicate()
    finish(start(harness), 69)
    require(len(starts()) == n + 1, "A lost owner triggered another launch")
    print("PASS interrupted attempt stays unresolved on redelivery without a second launch")

    script('qa.assert(false, "expected 5 observed " + actual);')
    from swarm import qa_runs
    job = {"key": "confirm", "label": "confirmation", "command": " ".join(command), "again": True}
    primary = observation("ASSERTION_FAILED")
    n = len(starts())
    confirm = qa_runs.run_job(work, "evidence", job)
    replay = qa_runs.run_job(work, "evidence", job)
    require(confirm["attempt"] != primary["attempt"] and replay.get("answeredFromKept") and len(starts()) == n + 1,
            "A required confirmation must be distinct and idempotent")
    print("PASS explicitly requested confirmation ran once and had its own receipt")


def delivery(folder, scenario='omissions'):
    """Drive a real CLI to a committed report, including lost work and a redelivered decision."""
    from conductor.client.http.models.task import Task
    from common import git

    folder.mkdir()
    work = str(folder)
    for args in (["init", "-q"], ["config", "user.name", "QA Evaluation"],
                 ["config", "user.email", "qa@example.invalid"]):
        subprocess.run(["git", *args], cwd=work, check=True)
    (folder / "app.mjs").write_text("console.log('ready')")
    (folder / ".gitignore").write_text(".cc-cache/\n")
    specs = [f"Input {n} must print {n}." for n in range(5)]
    (folder / "README.md").write_text("\n".join(["The CLI prints ready.", *specs]))
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "CLI for QA delivery")
    base = git.head(work)
    require(not runner.build_base(work, base, [], runner._env(work)), "Preparation failed")
    runner.install_runner(work)
    charter = "consumer"
    directory = folder / qa.TESTS / charter
    directory.mkdir(parents=True, exist_ok=True)
    (folder / qa.APP_FILE).write_text('{"kind":"cli"}')
    test = directory / "success.mjs"
    test.write_text("""
import {execFileSync} from "node:child_process";
const qa = await import(process.env.QA_KIT);
await qa.main(async () => {
    const output = execFileSync(process.execPath, ["app.mjs"], {encoding:"utf8"}).trim();
    qa.assert(output === "ready", "expected ready, observed " + output);
});
""")
    command = ["node", test.relative_to(folder).as_posix()]
    success = runner.run_test(work, " ".join(command), label="success", env=runner._env(work))
    require(success["outcome"] == "PASS", success)
    row = {"id": "success", "suite": "functional", "file": "app.mjs", "command": " ".join(command),
           "technique": "scenario", "source": "spec", "contract": "README.md", "quote": "The CLI prints ready.",
           "result": "pass", "shared": False}
    if scenario == "omissions":
        # Some testers supply the application invocation under test. The
        # harness must bind to the submitted script before looking up evidence.
        row.update(file=command[1], command="node app.mjs", result="pending")
    names = ["success", "other", "second", "third", "fourth", "fifth"]
    assigned = {"id": charter, "requiredChecks": names, "suites": ["functional"], "brief": "Six checks"}
    (folder / ".cc-cache" / "qa-charters.json").write_text(json.dumps([assigned]))
    payload = {"workdir": work, "round": 1, "base": base, "maxRounds": 2,
               "plan": {"charters": [assigned], "suitesRun": ["functional"]},
               "reports": [{"item": charter, "tests": [row]}], "evaluation": {"done": True}}
    if scenario != "omissions":
        tests = payload["reports"][0]["tests"]
        rulings, ids = [], []
        for n, name in enumerate(names[1:]):
            script = directory / (name + ".mjs")
            script.write_text(test.read_text().replace('["app.mjs"]', f'["app.mjs", "{n}"]')
                              .replace('=== "ready"', f'=== "{n}"').replace("expected ready", f"expected {n}"))
            cmd = ["node", script.relative_to(folder).as_posix()]
            attempt = runner.run_test(work, " ".join(cmd), label=name, env=runner._env(work))
            require(attempt["outcome"] == "ASSERTION_FAILED", attempt)
            tests.append({**row, "id": name, "result": "fail", "file": cmd[1], "command": " ".join(cmd),
                          "quote": specs[n], "observed": "ready", "expected": str(n),
                          "rootCause": {"file": "app.mjs", "line": 1, "why": "Constant output"}})
            ids.append(f"{charter}/{name}")
            rulings.append({"test": ids[-1], "ruling": "stands", "why": specs[n]})
        if scenario == "disputed":
            rulings[-1]["test"] += " (fifth.mjs)"
            tests[-2]["quote"] = "An unsupported assumption."
        payload["evaluation"].update(done=scenario != "investigate", rulings=rulings,
                                     defects=[{"title": "Constant output", "tests": ids}])
    key = runner.measure_key("", str(folder), 1)
    graph = runner.plan_measure(payload, measurement=key)
    require(graph["runs"] == 0, "Already executed test was scheduled again")
    payload["measure"] = runner.fold_measure(payload, measurement=key)
    expected = {"passed": 1}
    if scenario != "omissions":
        expected["confirmed"] = 5
    require(payload["measure"]["counts"] == expected, payload["measure"])
    task = Task(task_def_name="qa_round", input_data=payload, task_id="qa-evaluation")
    result = runner.qa_round(task)
    require(result.output_data.get("qa"), result.reason_for_incompletion)
    output = result.output_data
    report = output["qa"]
    require(json.loads(git.git(work, "show", "HEAD:" + qa.REPORT_JSON).stdout) == report, "Commit differs")
    require(runner.qa_round(task).output_data == output, "Redelivery changed the decision")
    if scenario != "omissions":
        require(report["verdict"] == "QA_FINDINGS" and len(report["findings"]) == 5, report)
        require(len(report["defects"]) == 1 and set(report["defects"][0]["tests"]) == set(ids), report)
        require(len(output["items"]) == (1 if scenario == "investigate" else 0), output["items"])
        if scenario == "disputed":
            require(not report["complete"] and not report["learningAllowed"], report)
            require(report["counts"]["disputed"] == 2 and set(ids[-2:]) <= set(report["gaps"]), report)
            require(len(qa.fixable(report)[0]) == 3, "Disputed results entered a fix request")
            print("PASS decorated ruling ID and unsupported assumption preserved two disputes and three confirmed failures")
        else:
            require(report["complete"] and report["counts"] == expected, report)
            print("PASS five real failures, one defect,", len(output["items"]), "follow-up(s) for", scenario)
        return
    require(report["verdict"] == "QA_INCOMPLETE" and not report["complete"] and
            not report["learningAllowed"] and len(report["gaps"]) == 5, report)
    require(output["items"][0]["requiredChecks"] == names[1:], output["items"])
    print("PASS one CLI pass plus five omissions committed QA_INCOMPLETE, only missing IDs reassigned, retry identical")

def browser(folder):
    """Use the same script for an isolated app and a read-only target on a fresh loopback port."""
    import http.server
    import threading
    import uuid
    from common import browser_service, csf_port

    work = str(folder)
    tests = folder / qa.TESTS / "web"
    tests.mkdir(parents=True)
    base = folder / qa.BASE
    base.mkdir(parents=True)
    (base / "server.mjs").write_text("""
import http from "node:http";
http.createServer((req,res) => {
  res.setHeader("Content-Type","text/html");
  res.end("<h1>Ready</h1>");
}).listen(Number(process.env.PORT), "127.0.0.1")
""")
    (tests / "read.mjs").write_text("""
const qa = await import(process.env.QA_KIT);
await qa.main(async () => qa.withApp(async app => qa.withPage(app, async ({page}) => {
    const title = await page.locator("h1").innerText();
    qa.assert(title === "Ready", "expected Ready observed " + title);
})));
""")
    env = {**runner._env(work), **browser_service.ensure()}
    require(env.get("PLAYWRIGHT_WS_ENDPOINT"), "Chromium service unavailable")
    runner.install_runner(work)
    app = {"kind": "web", "start": "node server.mjs", "url": "http://127.0.0.1:{PORT}/", "ports": ["PORT"]}

    def check(config, label):
        (folder / qa.APP_FILE).write_text(json.dumps(config))
        result = runner.run_test(work, "node .cc/qa/tests/web/read.mjs", env=env, label=label)
        require(result.get("outcome") == "PASS", result.get("output"))
        return result["attempt"]

    isolated = check(app, "isolated")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h1>Ready</h1>")

        def log_message(self, *_args):
            pass

    token = uuid.uuid4().hex
    for _ in range(csf_port.ATTEMPTS):
        port = int(csf_port.allocate(["PORT"], token)["PORT"])
        try:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    else:
        raise RuntimeError("No available port")
    with server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            remote = check({"targetUrl": f"http://127.0.0.1:{port}"}, "deployed")
            require(remote != isolated, "Different targets shared evidence")
        finally:
            server.shutdown()
            thread.join()
    print("PASS Chromium exercised both isolated app and deployed-target paths with separate receipts")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="qa-evidence-") as tmp:
        run(Path(tmp).resolve())
        for scenario in ("omissions", "settled", "investigate", "disputed"):
            delivery(Path(tmp).resolve() / scenario, scenario)
        browser(Path(tmp).resolve() / "web")
