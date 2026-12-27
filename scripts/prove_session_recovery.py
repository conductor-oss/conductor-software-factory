"""Live model evaluation of a Conductor redelivery. Two billable calls per chosen model.

A loopback receiver retains only worker heartbeats. Discard the first task result,
requeue the orphan, then use a fresh Python process with no access to the label
except the original provider session. No pollers or extra worker domains.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))


def invoke():
    from coding_agent.tasks import coding_agent
    from conductor.client.http.models.task import Task
    call = json.load(sys.stdin)
    task = Task(task_type="coding_agent", task_id=call["taskId"], workflow_instance_id=call["run"],
                input_data=call["inputs"], output_data=call["output"])
    result = coding_agent(task)
    answer = result.output_data or {}
    assert answer.get("agentCompleted"), (result.reason_for_incompletion, str(answer.get("error"))[:200])
    assert answer["model"].startswith(call["inputs"]["model"]), answer["model"]
    print(json.dumps([answer.get("resumed"), answer.get("result"), answer.get("sessionId")]))


def exercise(home, model):
    from common import orphans
    run, tid, label = str(uuid.uuid4()), str(uuid.uuid4()), uuid.uuid4().hex[:12]
    task = dict(taskId=tid, taskDefName="coding_agent", workerId="eval/1/99999999", status="SCHEDULED")
    snapshots = []

    class Receive(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, value):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(value).encode())

        def do_POST(self):
            assert self.path.rstrip("/") == "/api/tasks", self.path
            msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            snapshots.append(msg["outputData"])
            self.answer(tid)

        def do_GET(self):
            if self.path.startswith("/api/workflow/search"):
                self.answer(dict(results=[dict(workflowId=run)]))
            elif self.path.startswith("/api/workflow/" + run):
                self.answer(dict(tasks=[dict(task, outputData=snapshots[-1])]))
            else:
                self.answer(task)

    with HTTPServer(("127.0.0.1", 0), Receive) as service:
        os.environ.pop("CONDUCTOR_AUTH_KEY", None)
        os.environ.pop("CONDUCTOR_AUTH_SECRET", None)
        os.environ.update(CSF_HOME=home, FACTORY_STORAGE="sqlite", STATE_DIR=home + "/state",
                          CONDUCTOR_SERVER_URL=f"http://127.0.0.1:{service.server_port}/api")
        threading.Thread(target=service.serve_forever, daemon=True).start()
        work = Path(home) / "project"
        subprocess.run(["git", "init", "-qb", "main", str(work)], check=True)

        def request(prompt, prior):
            inputs = dict(worktreePath=str(work), model=model, modelRole="code", maxBudgetUsd=0.5,
                          skills="none", includeFileTree=False, includeRepoGuide=False,
                          tools=[], allowedTools=[], promptTemplate=prompt, prompt=prompt)
            data = json.dumps(dict(taskId=tid, run=run, inputs=inputs, output=prior))
            raw = subprocess.check_output([sys.executable, __file__, "--invoke"], text=True, input=data)
            return json.loads(raw.splitlines()[-1])

        first = request(f"Remember the temporary label {label}. Reply only OK. Do not use tools.", {})
        assert snapshots and snapshots[-1]["agentCheckpoint"]["sessionId"] == first[2]
        assert orphans.reclaim(["coding_agent"], identity="eval/2/1", before_ms=2) == [tid]
        checkpoint = snapshots[-1]["agentCheckpoint"]
        resumed, answer, sid = request("Give only the temporary label in my previous message. Do not use tools.",
                                       dict(running=True, agentCheckpoint=checkpoint))
        assert resumed and label in str(answer) and first[2] == sid
        print(run, model, "same session recovered the original label")
        service.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--invoke", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("model", nargs="?")
    args = parser.parse_args()
    if args.invoke:
        invoke()
    elif args.model:
        with tempfile.TemporaryDirectory() as folder:
            exercise(folder, args.model)
    else:
        parser.error("Choose the model to evaluate")
