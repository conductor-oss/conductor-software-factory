"""Run one real task on the selected worker without invoking an agent or editing a project."""
import time
from urllib.error import URLError

from common import conductor_config, worker_domain


def check():
    session = conductor_config.session()

    def api(method, path, body=None):
        return conductor_config.api(method, path, body, session_=session)

    domain = worker_domain.local()
    task = "model_profile_resolve"
    polls = api("GET", f"/tasks/queue/polldata?taskType={task}")
    if domain and domain not in worker_domain.online(polls):
        raise SystemExit(f"No recent poll from {domain}. Wait for ./run.sh to print Worker, "
                         "then retry with WORKER_DOMAIN set to the printed name.")
    since_ms = (time.time() - worker_domain.ONLINE_WITHIN_S) * 1000
    if not domain and not any(not p.get("domain") and float(p.get("lastPollTime") or 0) >= since_ms for p in polls):
        raise SystemExit("No shared worker is polling. Check WORKER_DOMAINS on the worker and in this shell.")

    # Inline so the check neither registers a permanent workflow nor changes factory definitions.
    name = "factory_smoke"
    definition = {"name": name, "version": 1, "schemaVersion": 2, "ownerEmail": "factory@example.org",
                  "tasks": [{"name": task, "type": "SIMPLE", "taskReferenceName": "profile",
                             "inputParameters": {}}]}
    body = worker_domain.start_body({"name": name, "input": {}, "workflowDef": definition}, domain)
    wid = api("POST", "/workflow", body)
    print(f"Conductor execution {wid} on {domain or 'shared queue'}", flush=True)
    while True:
        run = api("GET", f"/workflow/{wid}?includeTasks=true")
        status = run["status"]
        if status != "RUNNING":
            break
        time.sleep(1)
    if status != "COMPLETED":
        raise SystemExit(f"{status}. Inspect this execution in Conductor and check the worker log.")
    print(f"COMPLETED. Worker resolved the {run['tasks'][0]['outputData']['profile']} profile. No model call.")


if __name__ == "__main__":
    try:
        check()
    except URLError as exc:
        raise SystemExit(f"Cannot reach the Conductor API ({exc.reason}). Check ./run.sh and CONDUCTOR_SERVER_URL.")
