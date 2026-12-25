"""Tear down the Docker Compose stacks a run's agents and checks left running in its tree.

A check or an agent session can start a compose stack (`docker compose -p cci-server-smoke-$$ up -d`) and end without
taking it down. Nothing did: on 2026-12-03 runs face0016 and face0176 had left 26 stacks and about 110 containers
running, up to 20 hours old, each stack holding a Docker network, until Docker's address pools ran out and
repair-docker-network-preflight could not start a network at all. A stack belongs to the run whose tree it was started
from (compose's `com.docker.compose.project.working_dir` label). The harness takes those stacks down whenever nothing in
the tree may be running: when a round's work ends, when a measurement ends, and when the run is not running. Containers
and networks go; volumes are kept.
"""
from __future__ import annotations

import logging
import os
import re
import shutil

log = logging.getLogger("coding-harness.compose-sweep")
WORKDIR_LABEL = "com.docker.compose.project.working_dir"
PROJECT_LABEL = "com.docker.compose.project"


def _docker(args: list[str]) -> tuple[int, str]:
    from common import exec as ex
    res = ex.run(["docker", *args], check=False)
    return res.code, (res.stdout or "") + (res.stderr or "")


def stacks(runner=None) -> dict[str, str]:
    """Every compose project with a container (running or stopped): project -> its working directory."""
    runner = runner or _docker
    if not shutil.which("docker") and runner is _docker:
        return {}
    code, out = runner(["ps", "-a", "--format", "{{.Label \"%s\"}}\t{{.Label \"%s\"}}" % (PROJECT_LABEL, WORKDIR_LABEL)])
    if code != 0:
        return {}
    found = {}
    for line in out.splitlines():
        project, _, workdir = line.partition("\t")
        if project.strip() and workdir.strip():
            found[project.strip()] = workdir.strip()
    return found


def owned(found: dict[str, str], tree: str) -> list[str]:
    """The projects started from inside ``tree`` (pure)."""
    root = os.path.realpath(tree).rstrip("/") + "/"
    return sorted(p for p, wd in found.items()
                  if (os.path.realpath(wd).rstrip("/") + "/").startswith(root))


LOGS_REL = os.path.join(".cc-cache", "compose-logs")
LOG_TAIL = 200          # lines kept per container
LOGS_KEPT = 40          # stacks whose logs are kept in a tree (the oldest go first)


def keep_logs(tree: str, project: str, ids: list[str], runner) -> str:
    """Write the last lines of each container of a stack into the tree before the stack goes
    (``.cc-cache/compose-logs/<project>.log``), so whoever repairs what the stack was started for can read why it
    failed. Run face0176's round 9 told its agents to "diagnose from the server logs produced by the two existing
    checks": the checks had deleted them, and the stacks were gone (2026-12-03). Never raises."""
    try:
        folder = os.path.join(tree, LOGS_REL)
        os.makedirs(folder, exist_ok=True)
        parts = []
        for cid in ids:
            _c, name = runner(["inspect", "--format", "{{.Name}} ({{.State.Status}}, exit {{.State.ExitCode}})", cid])
            _c, out = runner(["logs", "--tail", str(LOG_TAIL), cid])
            parts.append(f"===== {name.strip() or cid} =====\n{out.strip()}\n")
        path = os.path.join(folder, re.sub(r"[^A-Za-z0-9_.-]", "_", project) + ".log")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(parts))
        kept = sorted((os.path.join(folder, n) for n in os.listdir(folder)), key=os.path.getmtime)
        for old in kept[:-LOGS_KEPT]:
            os.remove(old)
        return path
    except Exception as e:  # noqa: BLE001 - keeping logs must never stop the clean-up
        log.warning("could not keep the logs of %s: %s", project, e)
        return ""


def sweep(tree: str, *, runner=None) -> list[str]:
    """Take down every compose stack started from ``tree``: its containers and networks (volumes are kept). Returns
    the projects taken down. Never raises: a host without Docker, or a stack that will not go, is logged."""
    if not tree or not os.path.isdir(tree):
        return []
    runner = runner or _docker
    gone = []
    try:
        for project in owned(stacks(runner), tree):
            ids_code, ids = runner(["ps", "-aq", "--filter", f"label={PROJECT_LABEL}={project}"])
            ids = ids.split() if ids_code == 0 else []
            if ids:
                keep_logs(tree, project, ids, runner)
                runner(["rm", "-f", *ids])
            nets_code, nets = runner(["network", "ls", "-q", "--filter", f"label={PROJECT_LABEL}={project}"])
            for net in (nets.split() if nets_code == 0 else []):
                runner(["network", "rm", net])
            gone.append(project)
        if gone:
            log.warning("took down %d compose stack(s) left in %s: %s", len(gone), tree, ", ".join(gone))
    except Exception as e:  # noqa: BLE001 - cleaning up must never stop a round
        log.warning("compose sweep of %s: %s", tree, e)
    return gone


RUN_TREE = __import__("re").compile(r"^(.*?/\.cc-worktrees/swarm-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}))(/|$)")


def stale(status_of=None, *, runner=None) -> dict[str, list[str]]:
    """Take down the stacks of every run that is not running (its tree is in the stack's working directory; the run's
    status from Conductor). A stopped run's stacks were never taken down: run face0016's were still up 20 hours later.
    A run whose status cannot be read keeps its stacks. Returns run tree -> projects taken down."""
    runner = runner or _docker
    if status_of is None:
        from common import conductor_config

        def status_of(run: str) -> str:
            wf = conductor_config.api("GET", f"/workflow/{run}?includeTasks=false")
            return str(wf.get("status") or "") if isinstance(wf, dict) else ""
    trees: dict[str, str] = {}
    for wd in stacks(runner).values():
        m = RUN_TREE.match(wd)
        if m:
            trees[m.group(1)] = m.group(2)
    out = {}
    for tree, run in trees.items():
        try:
            status = status_of(run)
        except Exception:  # noqa: BLE001 - unknown is not stopped
            continue
        if status and status not in ("RUNNING", "PAUSED"):
            gone = sweep(tree, runner=runner)
            if gone:
                out[tree] = gone
    return out
