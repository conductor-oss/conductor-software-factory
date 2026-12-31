"""Worker domains: which machine runs a run.

One Conductor server can serve several worker machines. Each run's tasks work in the run's own checkout (setup clones
the repository into a folder on the machine that ran it, and every later task works there), so a run is pinned to one
machine: started with ``taskToDomain {"*": <domain>}``, its tasks wait in that domain's queues, and only the workers
polling that domain take them. Sub-workflows, START_WORKFLOW, failure workflows and retries inherit the run's domain on
the server; only a new top-level start has to name it.

- ``WORKER_DOMAIN``: this machine's worker name, chosen by its owner; unset, the machine's own name.
- ``WORKER_DOMAINS=on|off`` (default on): ``off`` is the system offered as a service, where any worker takes any task
  and no run is pinned.
- ``WORKER_DRAIN_SHARED=on|off`` (default off): an explicitly mixed fleet also polls the shared (no-domain) queue while
  it has work, so runs started before the machines were given domains still finish. Only while: polling it doubles a
  fleet's pollers (one process and one long-poll connection per task type and queue), and four fleets on one host
  held 286 connections to the server, whose /health then took 1.5 s (2026-12-02).

"Domain" here is a Conductor task domain; it has nothing to do with the product domains in ``common/product.py``.
"""
from __future__ import annotations

import os
import re
import time

# Keep old executions addressable, including retries on their original ID.
# Every new build (also one started from a historical run) has one destination.
BUILD = "swarm_coder_v3"
BUILD_TYPES = (BUILD, "swarm_coder", "swarm")


def launch_name(name: str) -> str:
    return BUILD if name in BUILD_TYPES else name


POLL_TYPE = "console_op"   # the task every worker polls, whose poll data says which domains are online
ONLINE_WITHIN_S = 30       # a domain that polled within this many seconds is online (a display window, not a deadline)



def _on(name: str, default: str = "on") -> bool:
    return str(os.environ.get(name, default)).strip().lower() not in ("0", "off", "false", "no", "")


def enabled() -> bool:
    """Whether runs are pinned to worker domains (``WORKER_DOMAINS``, on unless switched off)."""
    return _on("WORKER_DOMAINS")


def drain_shared() -> bool:
    return _on("WORKER_DRAIN_SHARED", "off")


def normalise(text) -> str:
    """A domain name Conductor and people can both read: lower case letters, digits and ``-``."""
    return re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9-]+", "-", str(text or "").strip().lower())).strip("-")


def name() -> str:
    """This machine's domain: ``WORKER_DOMAIN`` as its owner chose it, else the machine's own stable name."""
    from common.retrospective import host
    from common.worker_policy import policy
    return policy.domain(normalise(os.getenv("WORKER_DOMAIN")), normalise(host()))


def local() -> str:
    """This process's domain when domains are on, else "" (the console uses it to know which runs are on its disk)."""
    return name() if enabled() else ""


def task_to_domain(domain: str) -> dict | None:
    """The ``taskToDomain`` a run is started with: every task in ``domain``; none in shared mode or for no domain."""
    domain = normalise(domain)
    return {"*": domain} if enabled() and domain else None


def of_run(run) -> str:
    """The domain a run (a workflow or a search row) was started in, "" for none."""
    t2d = (run or {}).get("taskToDomain") if isinstance(run, dict) else None
    return str(t2d.get("*") or "") if isinstance(t2d, dict) else ""


def start_body(body: dict, domain: str) -> dict:
    """A ``POST /workflow`` body pinned to ``domain`` (unchanged when domains are off or there is none)."""
    if body.get("name") in BUILD_TYPES:
        body = {**body, "name": BUILD}
    t2d = task_to_domain(domain)
    return {**body, "taskToDomain": t2d} if t2d else body


def online(poll_data: list, now_ms: float | None = None) -> list[str]:
    """The domains that polled within ``ONLINE_WITHIN_S``, from Conductor's poll data for ``POLL_TYPE``
    (``GET /tasks/queue/polldata?taskType=…``: one row per domain, ``domain`` absent for the shared queue)."""
    now = time.time() * 1000 if now_ms is None else now_ms
    out = []
    for row in poll_data or []:
        d = normalise((row or {}).get("domain") or "")
        last = (row or {}).get("lastPollTime") or 0
        if d and now - float(last) <= ONLINE_WITHIN_S * 1000 and d not in out:
            out.append(d)
    return sorted(out)


SDK_DOMAIN_ENV = ("CONDUCTOR_WORKER_DOMAIN", "CONDUCTOR_WORKER_ALL_DOMAIN", "conductor_worker_domain",
                  "conductor.worker.all.domain")


def domain_records(records: dict, domain: str, drain: bool) -> dict:
    """The SDK's registered workers (``{(task, domain): record}``) for domain mode: each task polled in ``domain``, and
    in the shared queue too while ``drain``. Shared mode (no ``domain``): unchanged."""
    if not domain:
        return dict(records)
    out: dict = {}
    for (task, dom), record in records.items():
        if dom:                                   # a worker pinned in code keeps its own domain
            out[(task, dom)] = record
            continue
        out[(task, domain)] = {**record, "domain": domain}
        if drain:
            out[(task, None)] = record
    return out


def owns(run, *, here: str | None = None) -> bool:
    """Whether this worker is the one to act on a run (recover it, start its retrospective): its own domain's runs, and
    runs with no domain only while it drains the shared queue."""
    here = local() if here is None else here
    d = of_run(run)
    if not here:
        return not d
    return d == here if d else drain_shared()


def workflow_types(root: str | None = None) -> list[str]:
    """The workflows this repository defines (``workers/workflows/*.json``): the runs a fleet may have to drain."""
    import glob
    import json
    here = root or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workflows")
    names = []
    for path in sorted(glob.glob(os.path.join(here, "*.json"))):
        try:
            with open(path, encoding="utf-8") as fh:
                names.append(str(json.load(fh).get("name") or ""))
        except (OSError, ValueError):
            continue
    return [n for n in names if n]


def shared_work(runs: list, queue_sizes: dict) -> bool:
    """Whether the shared queue has work for this fleet: a run of ours started with no domain is running or paused
    (its next task goes to the shared queue), or one of our task types has tasks waiting there."""
    return any(not of_run(r) for r in runs or []) or any(int(n or 0) > 0 for n in (queue_sizes or {}).values())


def shared_work_now(task_types, *, api=None) -> bool | None:
    """``shared_work`` from Conductor now; ``None`` when Conductor cannot say (the caller keeps what it has)."""
    from urllib.parse import quote
    if api is None:
        from common import conductor_config
        api = conductor_config.api
    kinds = workflow_types()
    try:
        query = f"workflowType IN ({','.join(kinds)}) AND status IN (RUNNING,PAUSED)"
        found = api("GET", f"/workflow/search?size=1000&query={quote(query)}") or {}
        sizes = api("GET", "/tasks/queue/sizes?" + "&".join(f"taskType={quote(t)}" for t in sorted(set(task_types))))
    except Exception:  # noqa: BLE001 - asked again at the next look
        return None
    if not isinstance(found, dict) or not isinstance(sizes, dict):
        return None
    return shared_work(found.get("results") or [], sizes)
