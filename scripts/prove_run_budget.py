"""Exercise provider accounting across processes with isolated SQLite and local workflow metadata."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import uuid

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "workers"))


def charge(child, identity):
    from common.run_budget import Meter
    meter = Meter(child, "agent:" + identity, "synthetic", invocation=identity)
    meter.update(0.03, 30)
    meter.update(0.03, 30)
    meter.update(0.02, 20, final=True)
    meter.update(0.03, 30)


def exercise():
    from common import budget_gate, permissions, run_budget, model_policy
    run, child = str(uuid.uuid4()), str(uuid.uuid4())
    workflows = {run: dict(workflowName="chore", input=dict(ceilingUsd=1)),
                 child: dict(workflowName="swarm_coder", parentWorkflowId=run, input=dict(ceilingUsd=0.01))}
    for name in ("qa", "product", "swarm_coder", "swarm", "pr_review", "deploy", "supervisor", "run_retrospective"):
        data = json.loads((root / "workers/workflows" / (name + ".json")).read_text())
        assert "maxBudgetUsd" not in json.dumps(data["tasks"])
        workflows[name] = dict(workflowName=name, input=data.get("inputTemplate", {}))

    class Workflow(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            key = self.path.split("?")[0].split("/")[-1]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(workflows[key]).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Workflow) as server:
        os.environ["CONDUCTOR_SERVER_URL"] = f"http://127.0.0.1:{server.server_port}/api"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        assert run_budget.account(child) == (run, 1)
        for key, wf in workflows.items():
            if key == child:
                continue
            values = wf["input"]
            assert run_budget.account(key) == (key, values.get("ceilingUsd", values.get("maxBudgetUsd", 0)))
        tier, resolution = model_policy.select_role_tier({"maxBudgetUsd": 0.01}, role="code")
        tier["maxBudgetUsd"] = 0.01
        selected, _ = model_policy.select_role_tier(dict(modelResolution=resolution, maxBudgetUsd=0.01), role="code")
        assert "maxBudgetUsd" not in selected
        owner = run_budget.Meter(run, "lead", "synthetic")
        assert owner.update(.83, 830)
        children = [subprocess.Popen([sys.executable, __file__, child, str(i)]) for i in range(8)]
        assert all(c.wait() == 0 for c in children)
        assert budget_gate.read_spend(run)["usd"] == 0.99
        assert run_budget.check(run, 1)["state"] == "go"
        assert not owner.update(.84, 840)
        assert budget_gate.read_spend(run)["tokens"] == 1000
        requests = [run_budget.check(run, 1)["request"] for _ in range(8)]
        assert len(set(requests)) == 1 and len(permissions.pending(run)) == 1
        print(run, "8 concurrent sessions, 0.99 admitted, 1.00 paused, one request")
        permissions.decide(run, requests[0], "grant", by="evaluation", add_usd=.01)
        owner.require()
        assert not owner.update(.85, 850)
        denied = run_budget.check(run, 1)
        assert denied["limit"] == 1.01 and denied["request"] != requests[0]
        permissions.decide(run, denied["request"], "deny", by="evaluation")
        assert run_budget.check(run, 1)["state"] == "no"
        local = run_budget.Meter(child, "local", "synthetic", local=True)
        local.require()
        local.finish(dict(tokens=7, cost_usd=4))
        assert budget_gate.read_spend(run)["usd"] == 1.01
        assert run_budget.check(run, 0)["state"] == "go"
        print(child, "resumed after grant, denied at next ceiling, free and unlimited paths passed")
        server.shutdown()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        charge(*sys.argv[1:])
    else:
        with tempfile.TemporaryDirectory() as temp:
            for name in ("CONDUCTOR_AUTH_KEY", "CONDUCTOR_AUTH_SECRET", "FACTORY_DATABASE_URL"):
                os.environ.pop(name, None)
            os.environ.update(CSF_HOME=temp, STATE_DIR=temp + "/state", FACTORY_STORAGE="sqlite")
            exercise()
