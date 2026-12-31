"""Conductor Software Factory web console (roadmap Phase 3, §4.8) — the always-on, shareable surface for a long run.

A days-long, many-agents run needs a visual surface a terminal can't give: the **rollup + exception
queue** (the default landing surface, H7), a kanban, a cost-burn bar, and agent drill-down. Per §4.8
the console holds **no state of its own** — it is a *view + editor over the boards*: every GET reads
the blackboard (the same fold the Lead/monitor use) and every POST steer is the same authored board
write an agent makes, so there is no second source of truth.

Stdlib only (``http.server``) — no framework, consistent with a view-over-boards that must not become
a second system. The request logic (``handle_get`` / ``handle_post``) is separated from the HTTP
transport so it is unit-testable without a socket.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from functools import cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import board as board_mod  # noqa: E402
from board import _WORKERS  # noqa: E402

from common.worker_policy import policy
from common import actors, retrospective, team_board, worker_domain  # noqa: E402

try:
    from .api import coerce_map as _coerce_map
except Exception:  # noqa: BLE001 - allow running as a plain script
    from console.api import coerce_map as _coerce_map  # type: ignore


def _bb_dir(blackboard_dir: str | None) -> str:
    return blackboard_dir or board_mod._default_blackboard_dir()


# ─────────────────────────────── data (read) ──────────────────────────────────
def list_runs(blackboard_dir: str | None = None) -> list[str]:
    """List runs using the same factory store as workers."""
    from common import blackboard as bb
    from common import factory_db
    if factory_db.backend() != "files" or os.environ.get("SWARM_BLACKBOARD_PG_DSN"):
        return bb.list_runs()
    return bb.list_runs(backend=bb._LocalBackend(_bb_dir(blackboard_dir)))


def _team_runs(blackboard_dir: str | None = None) -> list[str]:
    """Run ids on the board that are runs. An id starting with ``_`` is a board the harness keeps for
    itself (the learnings, the WhatsApp channel's messages), never a team's."""
    return [r for r in list_runs(blackboard_dir) if not r.startswith("_")]


def board_json(run: str, *, ceiling_usd: float | None = None, blackboard_dir: str | None = None,
               workflow=None, fetch=None) -> dict:
    """The full console projection for one run: the fold + the open exception queue + a cost-burn."""
    view = board_mod.project_board(run, blackboard_dir=blackboard_dir)
    board = team_board.fold_board(run)
    # Each item's place on the model ladder (common/rung_policy): the rung and the reason its latest
    # dispatch was sent there, so a human sees the swarm climb and step down.
    from common import blackboard as bb
    latest = {}
    for f in bb.read_facts(run, kind="dispatch"):
        d = f.get("data") or {}
        if d.get("rung") is not None:
            latest[str(d.get("item"))] = d
    for it in view.get("items") or []:
        d = latest.get(str(it.get("id")))
        if d:
            it["round"] = d.get("round")
            if it.get("waitingFor") not in ("assignment", "budget"):
                it["attempt"] = d.get("attempt") or it.get("attempt")
            it["rung"], it["rungReason"], it["workKind"] = d.get("rung"), d.get("rungReason") or "", d.get("kind") or ""
    view["exceptions"] = team_board.open_exceptions(board.get("exceptions") or [])
    # Each round as its dependency graph, with how well it used its width (common/round_graph.py).
    try:
        from common import round_graph
        facts = bb.read_facts(run)
        view["rounds"] = round_graph.rounds(facts, board["items"], now=time.time())
        if (workflow or {}).get("workflowName") == worker_domain.BUILD:
            board_mod.show_components(view, workflow, fetch)
        elif view["rounds"] or (workflow or {}).get("workflowName") == "swarm_coder":
            board_mod.show_workstream_tests(view, facts, workflow or {}, fetch)
    except Exception as e:  # noqa: BLE001 - the board shows without the graph
        view["rounds"], view["roundsError"] = [], str(e)
    if run == retrospective.LEARNINGS_RUN:
        # The cross-run learning board: every retrospective's durable learnings (kind ``learning``,
        # not a team's ``lesson``), so selecting this run shows what the swarm has learned.
        learned = retrospective.everything()
        view["lessons"] = [{"text": retrospective.label(x), "confidence": x.get("confidence") or "medium",
                            "ts": x.get("ts"), "run": x.get("run"), "evidence": x.get("evidence") or ""}
                           for x in learned]
        view["rollup"]["lessons"] = len(learned)
    spend = float(view["spend"].get("usd", 0) or 0)
    view["burn"] = {"spentUsd": spend, "ceilingUsd": ceiling_usd,
                    "percent": (spend / ceiling_usd * 100) if ceiling_usd else None}
    from common import blackboard as bb
    # Constraints in force, with their id and authority derived from the author (H16) — what a human
    # lifts or replaces.
    waves = [f.get("ts") for f in bb.read_facts(run, kind="wave")]
    view["constraints"] = team_board.with_authority(
        team_board.active_directives(team_board.fold_board(run).get("directives") or [], wave_ts=waves))
    label = cache(actors.sender_label)
    for directive in view["constraints"]:
        directive["byLabel"] = label(directive.get("by") or "")
    for lesson in view.get("lessons", []):
        lesson["sourceLabel"] = label(lesson.get("provenance") or lesson.get("by") or "")
    return view


# ─────────────────────────────── Conductor (runs, launch) ─────────────────────
# The console lists, launches and drills into swarm runs. Their lifecycle (status, start/end, input,
# verdict) lives in Conductor; their working state lives on the boards. Both are read live — the
# console still keeps no state of its own.
SWARM_TYPES = worker_domain.BUILD_TYPES
# QA runs (docs/QA.md) are their own area of the console: their own list, form and run page. A QA run is
# never listed with the builds, nor a build with the QA runs.
QA_TYPES = ("qa",)
# Product runs (docs/PRODUCT.md) are the third area: a team that decides what to build. It starts no build or QA run
# itself; a person starts a build from its hand-over, and each run's page shows the chain (run_chain).
PRODUCT_TYPES = ("product",)
# Deploy runs (docs/DEPLOY.md) put a finished build on Cloud Run, independent of QA. They are started from a finished
# build (or QA) run and shown in its chain; a deploy that did not go out offers the build run that fixes it.
DEPLOY_TYPES = ("deploy",)
# The workflows whose setup brings a published run's harness files back (``restoreHarnessFrom``).
_HARNESS_RESTORING = SWARM_TYPES + QA_TYPES + PRODUCT_TYPES + DEPLOY_TYPES
# Pull request reviews (docs/REVIEW.md) are the fifth area: the pr_review workflow, always with its review gate on, so
# the reviewer's draft waits on the run's page and nothing is posted on GitHub until a person decides there.
REVIEW_TYPES = ("pr_review",)
LAUNCH_TYPES = (worker_domain.BUILD, "qa", "product", "deploy", "pr_review", "chore")
# Existing bookmarks can still read retired runs. Never offer them as launch or list filters.
LIST_TYPES = LAUNCH_TYPES + worker_domain.BUILD_TYPES[1:]
READ_TYPES = LIST_TYPES + ("architecture",)
# A QA run started on a finished build run carries that run's id, so each page links to the other.
QA_PREFIX = "qa:"
DEPLOY_PREFIX = "deploy:"
CHAIN_TYPES = SWARM_TYPES + QA_TYPES + PRODUCT_TYPES + DEPLOY_TYPES + ("chore",)
# Who started a run, as a fact on the run's own board: Conductor's run record does not say, and the
# people a run's notices go to (docs/WHATSAPP.md) begin with whoever started it.
LAUNCHED_KIND = "launched"


# ─────────────────────────────── worker domains: which machine runs a run ───────
# docs/workers.md. A run is pinned to one worker domain (its checkout lives on that machine); a person's runs default to
# their own worker. Preferences live on the board, so every console sees the same ones.
PEOPLE_RUN, PREFERENCE_KIND = "_console_people", "preference"


def workers_online(*, opener=None, server_url: str | None = None) -> list[str]:
    """The worker domains polling right now (Conductor's poll data for the task every worker polls)."""
    from common import worker_domain
    status, rows = _conductor("GET", f"/tasks/queue/polldata?taskType={worker_domain.POLL_TYPE}",
                              opener=opener, server_url=server_url)
    return worker_domain.online(rows if status == 200 and isinstance(rows, list) else [])


def my_worker(author: str) -> str:
    """The worker a person chose as theirs ("My worker" in Settings), "" for none."""
    from common import blackboard as bb, worker_domain
    if not author:
        return ""
    mine = [f for f in bb.read_facts(PEOPLE_RUN, kind=PREFERENCE_KIND) if f.get("author") == author
            and "worker" in (f.get("data") or {})]
    return worker_domain.normalise((mine[-1].get("data") or {}).get("worker")) if mine else ""


def set_my_worker(author: str, worker: str) -> dict:
    from common import blackboard as bb, worker_domain
    if not author:
        return {"ok": False, "error": "sign in first: a worker is chosen per person"}
    bb.post_fact(PEOPLE_RUN, author, PREFERENCE_KIND, {"worker": worker_domain.normalise(worker)})
    return {"ok": True, "worker": worker_domain.normalise(worker)}


def run_domain(run: str, *, opener=None, server_url: str | None = None) -> str:
    from common import worker_domain
    return worker_domain.of_run(_get_run(run, tasks=False, opener=opener, server_url=server_url) or {}) if run else ""


def launch_domain(payload: dict, author: str, *, prior: str = "", chain: str = "", opener=None,
                  server_url: str | None = None) -> tuple[str, str]:
    """``(domain, error)`` for a new run: a run that continues another stays on its domain; otherwise the worker picked
    in the form, else the person's own worker while it is online, else the only worker online. Shared mode: no domain."""
    from common import worker_domain
    if not worker_domain.enabled():
        return "", ""
    source = prior or chain
    if source:
        d = run_domain(source, opener=opener, server_url=server_url)
        if d:
            return d, ""
    picked = worker_domain.normalise(payload.get("worker") or "")
    if picked:
        if not policy.selectable(picked):
            return "", "Pick an available worker for this run."
        return picked, ""
    if getattr(_ON_WORKER, "local", False) and worker_domain.local():
        # A console's request running on a worker (an integration of a branch no run made): what it starts works on
        # this machine's repository, so it runs here.
        return worker_domain.local(), ""
    online = [name for name in workers_online(opener=opener, server_url=server_url)
              if policy.selectable(name)]
    mine = my_worker(author)
    if mine and mine in online:
        return mine, ""
    if len(online) == 1:
        return online[0], ""
    if not online:
        return "", "No worker is online to run it: start one (make workers) or pick its name."
    # WhatsApp has no picker: "My worker" in Settings is how a person there gets a default.
    return "", "Pick the worker to run it on, or set My worker in Settings: " + ", ".join(online) + "."


# ─────────────────────────────── the run's worker does what needs its disk ───────
# A run's repository and worktrees are on its worker's machine; a console elsewhere cannot read them. Each function that
# needs them runs where they are: here when the run is in this machine's domain (or there are no domains), otherwise on
# the run's worker, which runs the same function from this same file (a `console_op` task in the run's domain,
# workers/swarm/console_ops.py). One implementation; no copy of the logic on either side.
import threading as _threading

NOT_REMOTE = object()
_ON_WORKER = _threading.local()      # set while a worker runs an op for a console: the function then runs locally
READ_OPS = {"run_result", "carried_on", "files", "repo_branches", "compare_lines", "product_view",
            "roadmap_steps", "repo_state", "installed_skills"}
OP_CACHE_S = 5                  # a read reused this long (a display cache: the run page refreshes every few seconds)
OP_POLL_S = 0.1                 # how often the console asks whether its op has finished (a polling interval)
_OP_CACHE: dict = {}
_ONLINE: list = [0.0, []]
_RUN_DOMAIN: dict = {}


def _online_now() -> list[str]:
    import time as _time
    if _time.time() - _ONLINE[0] > OP_CACHE_S:
        _ONLINE[:] = [_time.time(), workers_online()]
    return _ONLINE[1]


def _domain_of(run: str) -> str:
    """A run's worker domain (it never changes, so it is remembered)."""
    if run not in _RUN_DOMAIN:
        _RUN_DOMAIN[run] = run_domain(run)
    return _RUN_DOMAIN[run]


def worker_call(op: str, domain: str, **args):
    """``NOT_REMOTE`` when the function should run here: no domains, no domain for the run, this machine's own domain,
    or already on the run's worker. Otherwise the function's answer from the run's worker; at once an answer naming the
    worker when it is offline, so nothing waits on a machine that is not there."""
    import time as _time
    from common import worker_domain
    if getattr(_ON_WORKER, "local", False) or not worker_domain.enabled() or not domain or domain == worker_domain.name():
        return NOT_REMOTE
    key = (op, domain, json.dumps(args, sort_keys=True, default=str))
    seen = _OP_CACHE.get(key)
    if op in READ_OPS and seen and _time.time() - seen[0] < OP_CACHE_S:
        return seen[1]
    if domain not in _online_now():
        return {"ok": False, "offline": True, "worker": domain,
                "error": f"The worker {domain} is offline: this run's files and branches are on its machine. "
                         f"Start its workers (make workers) to see them."}
    status, wid = _conductor("POST", "/workflow", {"name": "console_op", "input": {"op": op, "args": args},
                                                  "taskToDomain": {"*": domain}})
    if status != 200 or not isinstance(wid, str) or not wid:
        return {"ok": False, "error": f"Conductor refused the request to {domain}: {wid}"}
    while True:
        status, wf = _conductor("GET", f"/workflow/{wid}?includeTasks=false")
        state = str((wf or {}).get("status") or "") if isinstance(wf, dict) else ""
        if state in ("COMPLETED", "FAILED", "TERMINATED", "TIMED_OUT"):
            break
        _time.sleep(OP_POLL_S)
    if state != "COMPLETED":
        return {"ok": False, "error": f"{domain} could not do it: {(wf or {}).get('reasonForIncompletion') or state}"}
    got = (wf.get("output") or {}).get("result")
    if op in READ_OPS:
        _OP_CACHE[key] = (_time.time(), got)
    else:  # a change: what was read before it is stale
        for k in [k for k in _OP_CACHE if k[1] == domain]:
            _OP_CACHE.pop(k, None)
    return got


# ─────────────────────────────── the supervisor (docs/SUPERVISOR.md) ───────────────────────────────
def supervisor_domain(cfg: dict, author: str) -> str:
    """Factory-wide, independent of which person saves settings or requests a check."""
    if not worker_domain.enabled():
        return ""
    return worker_domain.normalise(cfg.get("worker") or "") or worker_domain.local()


def sync_supervisor_schedule(cfg: dict, author: str, *, opener=None, server_url: str | None = None) -> dict:
    """Create or update the Conductor schedule that starts the check (paused while the supervisor is off)."""
    from common import supervisor as sv
    domain = supervisor_domain(cfg, author)
    status, body = _conductor("POST", "/scheduler/schedules", sv.schedule_body(cfg, domain), opener=opener,
                              server_url=server_url)
    if status not in (200, 204):
        return {"ok": False, "error": f"Conductor refused the supervisor's schedule: {body}"}
    return {"ok": True, "worker": domain, "cron": sv.cron(cfg["everyMinutes"])}


def supervisor_view(author: str = "", *, opener=None, server_url: str | None = None) -> dict:
    from common import supervisor as sv
    cfg = sv.config()
    status, sched = _conductor("GET", f"/scheduler/schedules/{sv.SCHEDULE}", opener=opener, server_url=server_url)
    return {"config": cfg, "worker": supervisor_domain(cfg, author),
            "schedule": ({"cron": sched.get("cronExpression"), "paused": bool(sched.get("paused")),
                          "worker": ((sched.get("startWorkflowRequest") or {}).get("taskToDomain") or {}).get("*", "")}
                         if status == 200 and isinstance(sched, dict) else None),
            "checks": sv.recent(sv.CHECK_KIND, 20)}


def save_supervisor(patch: dict, author: str, *, opener=None, server_url: str | None = None) -> dict:
    from common import supervisor as sv
    saved = sv.save(patch, by=author)
    if not saved.get("ok"):
        return saved
    synced = sync_supervisor_schedule(saved["config"], author, opener=opener, server_url=server_url)
    return {**synced, "config": saved["config"]} if synced.get("ok") else synced


def run_supervisor_now(author: str, *, opener=None, server_url: str | None = None) -> dict:
    """One check now, whatever the schedule (and even while the supervisor is off)."""
    from common import supervisor as sv
    body = worker_domain.start_body({"name": sv.WORKFLOW, "input": {"force": "true"}, "correlationId": sv.SCHEDULE},
                                    supervisor_domain(sv.config(), author))
    status, wid = _conductor("POST", "/workflow", body, opener=opener, server_url=server_url)
    if status != 200 or not isinstance(wid, str) or not wid:
        return {"ok": False, "error": f"Conductor refused the check: {wid}"}
    return {"ok": True, "run": wid}


def supervisor_test(author: str) -> dict:
    """A test message to every recipient, sent from the supervisor's worker (iMessage goes out from that Mac)."""
    from common import supervisor as sv
    if not author.startswith("human:"):
        return {"ok": False, "error": "Personal notifications require a human account."}
    cfg = sv.preferences(author)
    remote = worker_call("supervisor_test", supervisor_domain(sv.config(), author), author=author)
    if remote is not NOT_REMOTE:
        return remote
    if not (cfg.get("imessage") or cfg.get("slack")):
        return {"ok": False, "error": "Add an iMessage recipient or a Slack webhook first."}
    sent = sv.deliver(cfg, "Software Factory supervisor: this is a test message.", why="test", by=author)
    failed = [f"{m['channel']} {m['to']}: {m.get('error')}" for m in sent if not m["ok"]]
    return {"ok": not failed, "sent": len(sent) - len(failed), **({"error": "; ".join(failed)} if failed else {})}


def run_op(op: str, args: dict):
    """What a worker runs for a console (workers/swarm/console_ops.py): one of OPS, locally."""
    _ON_WORKER.local = True
    try:
        return policy.operation(op, args, OPS.get(op))
    finally:
        _ON_WORKER.local = False


# ─────────────────────────────── run titles (console/titles.py) ───────────────────────────────
_TITLES: dict[str, str] = {}        # run → its generated title (they never change once made)
_TITLE_REPO: dict[str, str] = {}    # run → its repository's name, so a title differs from its repository's others
_TITLE_WANTED: dict[str, str] = {}  # run → its kind, waiting for the titler
_TITLE_FAILED: dict[str, float] = {}
_TITLE_LOCK = _threading.Lock()
_TITLER: list = []
TITLE_RETRY_S = 600                 # a title the model could not make is tried again after this (a polling interval)


def run_title(run: str, *, kind: str, repo: str, child: bool, fallback: str) -> str:
    """The run's generated title, or ``fallback`` while it is being made (the titler makes it in the background)."""
    if kind == "chore" or not run or child or str(os.environ.get("SWARM_TITLES") or "on").strip().lower() == "off":
        return fallback
    have = _TITLES.get(run)
    if have:
        return have
    with _TITLE_LOCK:
        _TITLE_REPO[run] = repo
        if run not in _TITLE_WANTED:
            _TITLE_WANTED[run] = kind
        if not _TITLER:
            t = _threading.Thread(target=_titler, name="run-titles", daemon=True)
            _TITLER.append(t)
            t.start()
    return fallback


def _title_line(run: str) -> list[tuple[str, str, str]]:
    """The runs ``run`` continues, nearest first, to the one nothing started: ``(id, its workflow type, the workflow
    type of ``run`` itself)``. Empty for a run started fresh. Every link counts (a follow-up, a QA run of a build, a
    deploy), unlike the merge's lineage."""
    out, seen = [], {run}
    cur = _get_run(run, tasks=False)
    own = str(cur.get("workflowName") or cur.get("workflowType") or "")
    while cur and len(out) < CHAIN_LIMIT:
        _link, pid = _came_from(cur)
        if not pid or pid in seen:
            break
        seen.add(pid)
        cur = _get_run(pid, tasks=False)
        if not cur:
            break
        out.append((pid, str(cur.get("workflowName") or cur.get("workflowType") or ""), own))
    return out


def _title_one(run: str, kind: str) -> str:
    import time as _time
    import titles
    from common import blackboard as bb  # noqa: F401 - the board the title is kept on
    # A run that continues another carries its line's title (its first run's), with its kind and number.
    line = _title_line(run)
    if line:
        root, root_kind, _own = line[-1]
        line_title = _TITLES.get(root) or _title_one(root, root_kind)
        if not line_title:
            return ""
        _TITLES[root] = line_title
        mine = line[0][2]   # this run's own workflow type, read with its line
        return titles.ensure_sequel(run, root=root, line_title=line_title, kind=mine,
                                    earlier=sum(1 for _id, k, _own in line if k == mine))
    have = titles.stored(run)
    if have:
        return have
    if _time.time() - _TITLE_FAILED.get(run, 0) < TITLE_RETRY_S:
        return ""
    if not console_claude()["ok"]:
        # Nothing can make a title: the startup log already said why, and a failed attempt per run every
        # TITLE_RETRY_S only repeated it. Checked per run, so a sign-in added while the console runs is used.
        return ""
    request = brief_of(_input_of(run)).get("text") or ""
    repo = _TITLE_REPO.get(run, "")
    others = [t for r, t in _TITLES.items() if t and _TITLE_REPO.get(r) == repo]
    try:
        return titles.ensure(run, request, kind=kind, repo=repo, others=others)
    except Exception as e:  # noqa: BLE001 - no model reachable: the request's first line stays the title
        _TITLE_FAILED[run] = _time.time()
        print(f"[swarm-console] no title for run {run[:8]}: {type(e).__name__}: {e}", file=sys.stderr)
        return ""


def _titler() -> None:
    """Make the titles the list asked for, one at a time, newest first, for as long as the console runs."""
    import time as _time
    while True:
        with _TITLE_LOCK:
            pending = list(_TITLE_WANTED.items())
            _TITLE_WANTED.clear()
        for run, kind in pending:
            try:
                title = _title_one(run, kind)
            except Exception as e:  # noqa: BLE001 - one run's title must not end the titler for every other run
                print(f"[swarm-console] no title for run {run[:8]}: {type(e).__name__}: {e}", file=sys.stderr)
                continue
            if title:
                _TITLES[run] = title
        _time.sleep(1.0 if pending else 5.0)


def _record_start(run: str, author: str, **data) -> None:
    from common import blackboard as bb
    try:
        bb.post_fact(run, author, LAUNCHED_KIND, {"by": author, "starter": actors.display(author), **data})
    except Exception as e:  # noqa: BLE001 - the run is already started; say what was not recorded
        print(f"[swarm-console] run {run} started, but who started it was not recorded: {e}", file=sys.stderr)
_TERMINAL = {"COMPLETED", "FAILED", "TERMINATED", "TIMED_OUT"}


def _conductor(method: str, path: str, body: dict | None = None, *, opener=None,
               server_url: str | None = None):
    """One Conductor REST call: (status, parsed body). A network failure is (0, {"error": ...})."""
    import urllib.error
    import urllib.request
    base = (server_url or os.environ.get("CONDUCTOR_SERVER_URL") or "http://localhost:8080/api").rstrip("/")
    token = os.environ.get("CONDUCTOR_AUTH_TOKEN", "")
    headers = {"Content-Type": "application/json", **({"X-Authorization": token} if token else {})}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with (opener or urllib.request.urlopen)(req) as resp:  # noqa: S310 - operator-configured URL
            raw = resp.read() if hasattr(resp, "read") else b""
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except Exception as e:  # noqa: BLE001 - the console degrades to the boards alone
        return 0, {"error": f"Conductor unreachable at {base}: {e}"}
    text = (raw or b"").decode("utf-8", "replace").strip()
    try:
        return status, json.loads(text) if text else {}
    except ValueError:
        return status, text.strip('"')


FOLLOW_UP_PREAMBLE = "Follow-up to an earlier swarm run"
BRIEF_KEYS = ("description", "request", "instruction", "focus", "reviewGuidance", "link")


def own_request(text) -> str:
    """The person's own words in a request. A follow-up's request opens with the harness's paragraph about the run it
    builds on, and every follow-up was titled with that same paragraph ("Follow-up to an earlier swarm run (\"A
    Python…"), so no two could be told apart on the run page (run R180)."""
    t = str(text or "").strip()
    if t.startswith(FOLLOW_UP_PREAMBLE):
        rest = t.split("\n\n", 1)
        return rest[1].strip() if len(rest) > 1 and rest[1].strip() else t
    return t


def brief_of(inp: dict) -> dict:
    """What the run was asked to do, for its page: the person's own words, and the whole request as the team got it
    when the harness added to it."""
    for key in BRIEF_KEYS:
        text = str((inp or {}).get(key) or "").strip()
        if text:
            own = own_request(text)
            return {"text": own, **({"full": text} if own != text else {})}
    return {"text": ""}


def _title(wf_name: str, inp: dict) -> str:
    """What a human calls the run: the first line of what was asked for, in the person's own words."""
    for key in ("description", "request", "instruction", "link"):
        text = own_request(inp.get(key))
        if text:
            line = text.splitlines()[0].strip()
            return line if len(line) <= 120 else line[:117].rstrip() + "…"
    sub = str(inp.get("subsystemId") or "").strip()
    return f"{sub} team" if sub else wf_name


# Output of finished runs read back as JSON, by run id. A finished run's output never changes, so
# one read per run per console process is all the list ever needs.
_FINISHED_OUTPUT: dict[str, dict] = {}


def _finished_output(run: str, *, opener=None, server_url: str | None = None) -> dict:
    if run not in _FINISHED_OUTPUT:
        status, wf = _conductor("GET", f"/workflow/{run}?includeTasks=false", opener=opener, server_url=server_url)
        out = (wf.get("output") if status == 200 and isinstance(wf, dict) else None)
        if not isinstance(out, dict):
            return {}
        _FINISHED_OUTPUT[run] = out
    return _FINISHED_OUTPUT[run]


def _set(value) -> str:
    """A value the search index returned, or "": a field a run never set reads back as the string "null" (deploy run
    R054, stopped before it reported, was listed as a second service in "null / null")."""
    text = str(value if value is not None else "").strip()
    return "" if text in ("null", "None") else text


def _readonly_title(wid: str, kind: str) -> str:
    titles = _module("titles")
    return _TITLES.get(wid) or titles.stored(wid) or f"{titles.word(kind).capitalize()} · {wid[:8]}"


def _repository_location(inp: dict) -> str:
    """Group follow-up checkouts with their original path and PRs with their remote."""
    path = _set(inp.get("repoPath"))
    if path:
        return os.path.normpath(path.split("/.cc-worktrees/")[0])
    from common import links
    for field in ("link", "repoUrl", "repo"):
        if remote := _set(inp.get(field)):
            try:
                ref = links.parse(remote)
                return f"{ref.host}/{ref.slug}"
            except links.LinkError:
                continue  # Never echo an unparsed URL with possible credentials.
    return ""


def _run_row(w: dict, *, opener=None, server_url: str | None = None, readonly=False) -> dict:
    # The search index returns input/output as a Java Map toString(); /workflow/{id} returns JSON.
    inp, out = _coerce_map(w.get("input")), _coerce_map(w.get("output"))
    if isinstance(w.get("input"), str) and str(inp.get("description") or "").startswith(FOLLOW_UP_PREAMBLE):
        # The person's ask comes after the follow-up's preamble, which holds commas: the lossy parse below ends inside
        # it, and every follow-up was listed by the preamble (R264). A run's input never changes: read it once.
        inp = {**inp, **_input_of(str(w.get("workflowId") or ""), opener=opener, server_url=server_url)}
    status = str(w.get("status") or "")
    # Map.toString() is lossy: a value holding a brace, a comma or a newline (a check's output tail,
    # a report sentence) ends the parse early, and every key after it is gone. The verdict is what the
    # list colours by, so a finished run whose verdict did not survive the parse is read back as JSON
    # (run R158 was PROGRAM_DELIVERED and listed red).
    if status in _TERMINAL and isinstance(w.get("output"), str) and not out.get("verdict"):
        out = {**out, **_finished_output(str(w.get("workflowId")), opener=opener, server_url=server_url)}
    spend = out.get("spendUsd")
    review_run = str(w.get("workflowType") or w.get("workflowName") or "") in REVIEW_TYPES
    if review_run or spend is None:
        # Historical reviews only reported the final agent cost. Current runs also
        # include all parallel reviewers and follow-up investigations in the ledger.
        from common import budget_gate
        spend = out.get("costUsd") if review_run else spend
        try:
            ledger = budget_gate.read_spend(str(w.get("workflowId")))
            if ledger["fact_count"] or spend is None:
                spend = ledger["usd"]
        except Exception:
            pass
    repo = _set(inp.get("repoPath"))
    location = _repository_location(inp)
    # A run on a finished run's branch works in a checkout under the repository's .cc-worktrees: name the repository.
    repo_name = os.path.basename(location)
    kind = str(w.get("workflowType") or w.get("workflowName") or "run")
    verdict = _set(out.get("verdict"))
    if kind == "chore" and status == "COMPLETED":
        verdict = out.get("outcome") or "Completed"
    if kind in DEPLOY_TYPES and status == "COMPLETED" and not verdict:
        # A deploy whose settle step was completed by hand has no verdict; what it released is on its board.
        try:
            from common import blackboard as bb
            went = _went_live({"verdict": ""}, [f.get("data") or {} for f in bb.read_facts(str(w.get("workflowId")), kind="deploy_step")])
            verdict = went.get("verdict", "")
        except Exception:  # noqa: BLE001 - the list shows the run either way
            pass
    if kind in REVIEW_TYPES:
        # A review is named by its pull request; its verdict is what was posted on GitHub, or that nothing was.
        repo_name = f"{inp.get('repo') or '?'}#{inp.get('prNumber') or '?'}"
        if status == "COMPLETED":
            verdict = ("REVIEW_APPROVED" if _set(out.get("event")) == "APPROVE" else "REVIEW_CHANGES_REQUESTED"
                       if _set(out.get("event")) == "REQUEST_CHANGES" else "REVIEW_NOT_POSTED") \
                if _set(out.get("publicationState")) == "published" else "REVIEW_NOT_POSTED"
    if readonly:
        public_verdicts = {"DELIVERED", "PROGRAM_DELIVERED", "INCOMPLETE", "PROGRAM_INCOMPLETE", "BOOTSTRAPPED",
                           "FIXED", "PROGRAM_NEEDS", "TESTS_FAILED", "DELIVERED_UNTESTED", "REVIEWED", "UPDATED",
                           "NO_CHANGES", "QA_PASSED", "QA_FINDINGS", "QA_INCOMPLETE", "DEPLOYED", "DEPLOYED_UNHEALTHY", "NOT_DEPLOYED", "ROLLED_BACK"}
        return {"status": status, "startTime": w.get("startTime"), "title": _readonly_title(str(w["workflowId"]), kind),
                "verdict": verdict if verdict in public_verdicts else "", "delivered": str(out.get("delivered")).lower()
                if str(out.get("delivered")).lower() in ("true", "false") else "",
                "spendUsd": float(spend) if re.fullmatch(r"\d+(?:\.\d+)?", str(spend)) else None}
    return {
        "id": w.get("workflowId"), "workflow": w.get("workflowType") or w.get("workflowName"),
        "status": status, "startTime": w.get("startTime"), "endTime": w.get("endTime") or None,
        # A QA run is named by what it tests: what it was asked to look at is the same sentence for most of them.
        # Its generated title (console/titles.py), once made; until then, what it was named before.
        "title": run_title(str(w.get("workflowId") or ""), kind=kind, repo=repo_name, child=bool(w.get("parentWorkflowId")),
                           fallback=(str(inp.get("description") or inp.get("tool") or inp.get("command") or "Chore") if kind == "chore" else f"QA of {repo_name or str(inp.get('link') or '').strip() or 'a repository'}" if kind in QA_TYPES
                  else f"Deploy of {repo_name or 'a repository'}" if kind in DEPLOY_TYPES
                  else f"Review of {repo_name}" if kind in REVIEW_TYPES else _title(kind, inp))),
        "focus": _title(kind, inp) if kind in QA_TYPES else "", "target": str(inp.get("targetUrl") or "") if kind in QA_TYPES else "",
        "repo": repo, "repoName": repo_name, "repository": location,
        # The worker machine the run is pinned to ("" when it is not: shared mode, or a run from before domains).
        "worker": worker_domain.of_run(w),
        "verdict": verdict, "spendUsd": spend,
        "ceilingUsd": _raised_ceiling(str(w.get("workflowId") or ""), inp.get("maxBudgetUsd" if review_run else "ceilingUsd")),
        # An integration run (Resolve and merge): the branch it merges in.
        "mergeBranch": _set(inp.get("mergeBranch")),
        # A QA run: whether it tested everything it planned ("true"/"false"; absent on runs before 2026-11-21).
        "delivered": str(out.get("delivered") or ""),
        "parent": inp.get("parentCorrelationId") or w.get("parentWorkflowId") or "",
        "subsystem": inp.get("subsystemId") or "",
        "continues": str(w.get("correlationId") or "").removeprefix(CONTINUE_PREFIX)
                     if str(w.get("correlationId") or "").startswith(CONTINUE_PREFIX) else "",
        # A QA run: the build run it tested (when it was started from one), and its report in a line.
        "tested": str(w.get("correlationId") or "").removeprefix(QA_PREFIX)
                  if str(w.get("correlationId") or "").startswith(QA_PREFIX) else "",
        "report": str(out.get("report") or "") if (w.get("workflowType") or w.get("workflowName")) in QA_TYPES + PRODUCT_TYPES + DEPLOY_TYPES else "",
        # A deploy run: where it went live, as what.
        "url": str(out.get("url") or "") if kind in DEPLOY_TYPES else "",
        **({"service": _set(out.get("service")) or _set(inp.get("service")), "release": _set(out.get("release")),
            "revision": _set(out.get("revision")), "project": _set(out.get("project")) or _set(inp.get("gcpProject")),
            "region": _set(out.get("region")) or _set(inp.get("gcpRegion"))} if kind in DEPLOY_TYPES else {}),
    }


def list_swarm_runs(limit: int = 80, *, types: tuple[str, ...] = SWARM_TYPES, opener=None,
                    server_url: str | None = None, repositories=False, repository="") -> dict:
    """Runs of one area (``types``: the builds, or the QA runs), newest first, with what a list needs: status,
    title, repo, verdict, spend. Child teams of a program carry their parent so the UI nests them; ``error``
    is set when Conductor is unreachable (the list then falls back to the run ids on the board)."""
    from urllib.parse import quote
    if repositories or repository:
        # Index before limiting the display. Only materialize detailed rows for the
        # requested repo, avoiding per-run board reads for the entire history.
        history = project_rows(opener=opener, server_url=server_url)
        if history is None:
            return {"items": [], "error": "Repository history is unavailable. Retrying automatically."}
        locations, rows = set(), []
        for w in history.values():
            if (w.get("workflowType") or w.get("workflowName")) not in types:
                continue
            location = _repository_location(_coerce_map(w.get("input")))
            if location:
                locations.add(location)
            if repository:
                if location != repository:
                    continue
            elif len(rows) >= limit and w.get("status") in _TERMINAL:
                continue
            rows.append(_run_row(w, opener=opener, server_url=server_url))
        return {"items": rows, "repositories": sorted(locations), "error": ""}
    query = "workflowType IN (" + ",".join(types) + ")"
    status, body = _conductor(
        "GET", f"/workflow/search?start=0&size={int(limit)}&sort=startTime:DESC&freeText=*&query={quote(query)}",
        opener=opener, server_url=server_url)
    if status != 200 or not isinstance(body, dict):
        return {"items": [], "error": (body or {}).get("error") if isinstance(body, dict) else str(body)}
    return {"items": [_run_row(w, opener=opener, server_url=server_url) for w in body.get("results") or []],
            "error": ""}


def _raised_ceiling(run: str, given):
    """A run's ceiling with every dollar added since it started (common/permissions.py), as every step reads it."""
    try:
        from common import permissions
        return permissions.ceiling(run, given) or given
    except Exception:  # noqa: BLE001 - an unreadable board shows the ceiling the run started with
        return given


def conductor_ui_url(run: str) -> str:
    """The run's workflow execution in the Conductor UI: CONDUCTOR_UI_URL, else the server's address without `/api`."""
    base = (os.environ.get("CONDUCTOR_UI_URL") or "").strip().rstrip("/")
    if not base:
        base = (os.environ.get("CONDUCTOR_SERVER_URL") or "http://localhost:8080/api").strip().rstrip("/")
        base = base[:-4] if base.endswith("/api") else base
    return f"{base}/execution/{run}"


def run_source_link(wf: dict) -> dict | None:
    """The GitHub target a person can open, including before intake has run."""
    from common import links

    inp = _coerce_map(wf.get("input"))
    workflow = wf.get("workflowName") or wf.get("workflowType")
    target = _coerce_map(_coerce_map(wf.get("output")).get("target"))
    link = target.get("url") or inp.get("link") or inp.get("repoUrl")
    if workflow in REVIEW_TYPES and inp.get("repo") and inp.get("prNumber"):
        link = f"https://github.com/{inp['repo']}/pull/{inp['prNumber']}"
    elif workflow == "ship_run":
        link = _coerce_map(wf.get("output")).get("prUrl")
    if not link:
        return None
    try:
        ref = links.parse(link)
    except ValueError:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", ref.slug) or any(
            part in {".", ".."} for part in ref.slug.split("/")):
        return None
    kind = ref.kind
    if kind == "number":
        for task in reversed(wf.get("tasks") or []):
            if task.get("referenceTaskName") == "intake":
                target = _coerce_map(_coerce_map(task.get("outputData")).get("target"))
                if target.get("kind") in {"pull", "issue"}:
                    kind = target["kind"]
                    break
    label = {"ci_run": "CI", "pull": "PR", "issue": "Issue", "number": "GitHub", "repo": "Repository"}[kind]
    if kind == "repo":
        return {"url": ref.url, "label": f"{label} · {ref.slug}"}
    return {"url": ref.url,
            "label": f"{label} · {ref.slug}#{ref.number}"}


def ci_wait(wf: dict) -> dict:
    """``{"waiting", "progress"}`` while a build waits on its pull request's CI (the `ci` step), else {}."""
    for t in reversed((wf or {}).get("tasks") or []):
        if t.get("referenceTaskName") == "ci" and t.get("status") in ("SCHEDULED", "IN_PROGRESS"):
            return {"waiting": True, "progress": str((t.get("outputData") or {}).get("progress") or "")}
    return {}


def run_view(run: str, *, blackboard_dir: str | None = None, opener=None, server_url: str | None = None) -> dict:
    """Everything the console's run page shows, in one read: lifecycle from Conductor, the board, the
    live snapshot (phase, agents working now, recent events)."""
    import swarm_state
    status, wf = _conductor("GET", f"/workflow/{run}?includeTasks=true", opener=opener, server_url=server_url)
    wf = wf if status == 200 and isinstance(wf, dict) else {}
    inp = wf.get("input") or {}
    view, live, snap = _run_progress(run, wf, blackboard_dir, opener=opener, server_url=server_url)
    row = _run_row({**wf, "workflowId": run}) if wf else {"id": run, "title": run, "status": "unknown"}
    row["startedBy"] = actors.starter_display(run)
    try:
        result = run_result({**wf, "workflowId": run}, opener=opener, server_url=server_url) if wf else None
    except Exception as e:  # noqa: BLE001 - a broken result card must not take the run page down
        result = {"error": str(e), "actions": {}}
    try:
        why = why_not_delivered(wf) if wf else None
    except Exception:  # noqa: BLE001 - the page shows the run either way
        why = None
    # product → build → QA → fix → ...: where this run came from and what was started from it (run_chain), and for a
    # delivered build of a product's roadmap, the step to build next.
    history = project_rows(opener=opener, server_url=server_url) if wf else None
    chain = chain_of(run, opener=opener, server_url=server_url, rows=history) if history and not wf.get("parentWorkflowId") else None
    try:
        next_step = next_roadmap_step(run, chain, opener=opener, server_url=server_url) if chain else None
    except Exception:  # noqa: BLE001 - a roadmap that cannot be read offers no next step; the page shows the run
        next_step = None
    try:
        latest = latest_work(run, chain, result, opener=opener, server_url=server_url)
    except Exception as e:  # noqa: BLE001 - the page shows the run either way, and the log says why it has no latest work
        print(f"[swarm-console] latest work of {run}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        latest = None
    try:
        launched = _launched(run)
        all_steps = {"stopped": _all_steps_stopped(run)} if launched.get("allSteps") else None
    except Exception:  # noqa: BLE001 - the page shows the run either way
        all_steps = None
    chore = None
    if wf and row.get("workflow") == "chore":
        child = next((t.get("subWorkflowId") or (t.get("outputData") or {}).get("subWorkflowId")
                      for t in reversed(wf.get("tasks") or []) if t.get("referenceTaskName") == "team"), None)
        chore = {**(wf.get("output") or {}), "teamId": child}
    from common import request_images
    display_input = dict(inp)
    images = display_input.pop("descriptionImages", None)
    if images:
        key = _TEXT_FIELD.get(row.get("workflow"), "description")
        display_input[key] = str(display_input.get(key) or "").removesuffix(request_images.NOTE).rstrip()
    return {"run": row, "snapshot": snap, "board": view, "result": result, "live": live, "whyNot": why,
            "allSteps": all_steps,
            # Whether the page can answer a question (the console's own Claude call), and what to set when not.
            "ask": console_claude(),
            # What it was asked to do, shown under its title (the title alone did not say which build it was).
            "brief": {**brief_of(display_input), **({"images": images} if images else {})},
            # A QA run's page is built around its report (docs/QA.md); a build run names the QA runs that tested it.
            "qa": qa_view(run, blackboard_dir=blackboard_dir) if row.get("workflow") in QA_TYPES else None,
            "product": product_view(run, wf, blackboard_dir=blackboard_dir) if wf and row.get("workflow") in PRODUCT_TYPES else None,
            "deploy": deploy_view(run, wf, blackboard_dir=blackboard_dir) if wf and row.get("workflow") in DEPLOY_TYPES else None,
            "review": review_view(wf) if wf and row.get("workflow") in REVIEW_TYPES else None,
            "chain": chain, "nextStep": next_step,
            "projectSpend": project_spend(wf, history, opener=opener, server_url=server_url),
            # A run that later runs continued: the newest of them and where its work is (its branch, worktree, commit).
            "latestWork": latest,
            # A build run's newest measurement, check by check (live while it runs): the page's checks strip.
            "checks": swarm_state.measuring(wf) if wf and row.get("workflow") in SWARM_TYPES else {},
            "chore": chore,
            "ci": ci_wait(wf),
            "sourceLink": run_source_link(wf) if wf else None,
            "conductorUrl": conductor_ui_url(run) if wf else "",
            "permissions": permission_view(run, blackboard_dir=blackboard_dir),
            # The required review skill's passes, findings and why its loop stopped (workers/common/skill_review.py).
            "skillReview": skill_review_view(run, blackboard_dir=blackboard_dir),
            "actions": lifecycle_actions(wf) if wf else {"retry": False, "startOver": False, "editAndRun": False},
            # A review's form takes the pull request as a link: Edit and run again shows it as one.
            "workflowInput": ({**display_input, **({"link": f"{inp.get('repo')}#{inp.get('prNumber')}"}
                                         if row.get("workflow") in REVIEW_TYPES else {})}
                              if wf and lifecycle_actions(wf)["editAndRun"] else {}),
            "parent": inp.get("parentCorrelationId") or "", "input": {k: inp.get(k) for k in (
                "link", "repoPath", "description", "request", "ceilingUsd", "maxWidth", "subsystemId", "template", "theme") if k in inp},
            "profile": run_profile(inp),
            "conductor": "" if wf else "Conductor did not return this run; showing the board only."}


def run_profile(inp: dict) -> dict:
    """The model profile a run was started with, and the backends its roles run on (from the policy snapshot the
    launch attached), for the run page. A run started without one resolves the bundled default (model_policy)."""
    name = str((inp or {}).get("modelProfile") or "").strip()
    policy = (inp or {}).get("modelPolicy")
    if isinstance(policy, str):
        try:
            policy = json.loads(policy)
        except ValueError:
            policy = {}
    policy = policy if isinstance(policy, dict) else {}
    name = name or str(policy.get("defaultProfile") or "")
    roles = ((policy.get("profiles") or {}).get(name) or {}).get("roles") or {}
    agents = sorted({str(t.get("agent") or "claude") for cfg in roles.values() if isinstance(cfg, dict)
                     for t in (cfg.get("tiers") or [cfg]) if isinstance(t, dict)})
    return {"name": name or "standard", "agents": agents, "default": not name}


def qa_view(run: str, *, blackboard_dir: str | None = None) -> dict:
    """What a QA run's page shows beyond the board: the lead's plan (suites, risk map, how the app runs) and
    the report as of the last round the run settled. Both are facts its own tasks posted."""
    from common import blackboard as bb
    board_mod._use_board_dir(blackboard_dir)
    plans = [f.get("data") or {} for f in bb.read_facts(run, kind="qa_plan")]
    rounds = [f.get("data") or {} for f in bb.read_facts(run, kind="qa_round")]
    report = (rounds[-1].get("report") if rounds else None) or {}
    if report and "suiteCounts" not in report:
        # A report written before it carried its per-suite counts: the same count, from the same results.
        from common import qa
        latest = {str(r.get("id")): r for rnd in rounds for r in (rnd.get("results") or [])}
        report = {**report, "suiteCounts": qa.suite_counts(list(latest.values()), report.get("defects") or [])}
    plan = plans[-1] if plans else {}
    return {"planned": bool(plans), "plan": {k: plan.get(k) for k in ("summary", "app", "risks", "suitesRun", "suitesNotRun",
                                                                         "target", "charters", "kept", "notes")} | ({"scope": plan["scope"]} if plan.get("scope") else {}),
            "report": report, "rounds": len(rounds)}


def _read_text(path: str, limit: int = 60000) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()[:limit]
    except OSError:
        return ""


def review_fix_request(run: str, *, blackboard_dir: str | None = None) -> str:
    """The build request that fixes what a product review found, from the review its last round posted ("" when it
    was no review). The one source for the Product tab and for a build started on the review: the console's
    "Fix what the review found" relied on the run's `fixRequest` output, which the workflow never carried, and a fix
    started on review R105 asked to build roadmap step 1 instead."""
    from common import blackboard as bb, product
    board_mod._use_board_dir(blackboard_dir)
    rounds = [f.get("data") or {} for f in bb.read_facts(run, kind="product_round")]
    return product.fix_request(next((r.get("review") for r in reversed(rounds) if r.get("review")), {}), run)


def product_view(run: str, wf: dict, *, blackboard_dir: str | None = None) -> dict:
    """What a product run's page shows beyond the board: its domain and first plan, each round's decisions, and what
    it hands over in its `product/` folder (brief, bar, roadmap, decision log, the mocks' screenshots), read from its
    tree. Facts its own tasks posted and its own files: nothing kept by the console."""
    from common import worker_domain as _wd
    remote = worker_call("product_view", _wd.of_run(wf), run=run)
    if remote is not NOT_REMOTE:
        return remote
    from common import blackboard as bb, budget_gate, product
    board_mod._use_board_dir(blackboard_dir)
    facts = lambda kind: [f.get("data") or {} for f in bb.read_facts(run, kind=kind)]  # noqa: E731
    plans, rounds = facts("product_plan"), facts("product_round")
    work = next((str((t.get("outputData") or {}).get("workdir") or "") for t in wf.get("tasks") or []
                 if t.get("referenceTaskName") == "setup"), "")
    doc = lambda rel: _read_text(os.path.join(work, rel)) if work else ""  # noqa: E731
    plan = plans[-1] if plans else {}
    assignments = {a["id"]: dict(a) for a in plan.get("assignments", [])} if plan.get("mode") else {}
    if assignments:
        for report in facts("swarm_report"):
            if report.get("productV2"):
                key = report["item"]
                row = assignments.setdefault(key, {"id": key, "title": report.get("title") or key})
                row.update({field: report.get(field) for field in ("execution", "accepted", "gaps", "round")})
    return {"plan": {**{k: plan.get(k) for k in ("domain", "kind", "existing", "summary", "items", "mode")},
                     "assignments": list(assignments.values())},
            "rounds": [{k: r.get(k) for k in ("round", "stop", "why", "spentUsd", "bar", "roadmap", "decisions", "next",
                                               "summary", "gaps", "evidence")} for r in rounds],
            "backlog": doc("product/TODO.md") if plan.get("mode") and not plan.get("review") else "",
            "brief": doc(product.BRIEF), "bar": doc(product.BAR), "roadmap": doc(product.ROADMAP),
            "decisions": doc(product.DECISIONS), "readme": doc(product.REPORT_MD),
            # A product review (the run's `review` input): its verdict, journeys and findings, and the build request that
            # fixes them.
            "review": next((r.get("review") for r in reversed(rounds) if r.get("review")), None),
            "reviewMd": doc(product.REVIEW_MD),
            "fixRequest": review_fix_request(run, blackboard_dir=blackboard_dir),
            "screens": product.screens(work) if work and os.path.isdir(work) else [],
            "spentUsd": round(float(budget_gate.read_spend(run)["usd"]), 2), "workdir": work,
            "now": run_now(wf)}


def _run_workdir(wf: dict) -> str:
    return next((str((t.get("outputData") or {}).get("workdir") or "") for t in wf.get("tasks") or []
                 if t.get("referenceTaskName") == "setup"), "")


# What a run is doing this moment, for a page that has nothing else to show yet: its newest step, and when that step
# has failed and is being retried, why. Product review R130 failed its setup six times while its page sat empty.
_STEP_WORDS = {"model_policy": "choosing the models", "intake": "reading the request", "memory_read": "reading what earlier "
               "runs learned", "setup": "preparing its copy of the code", "plan": "the lead is planning",
               "prepare": "writing down the plan", "evaluate": "the lead is reviewing the round", "decide": "deciding",
               "finish": "handing over"}


def run_now(wf: dict) -> dict:
    tasks = [t for t in wf.get("tasks") or [] if t.get("taskType") not in ("DO_WHILE", "FORK", "JOIN", "SET_VARIABLE")]
    if not tasks:
        return {}
    last = tasks[-1]
    ref = str(last.get("referenceTaskName") or "").split("__")[0]
    failures = [t for t in tasks if str(t.get("referenceTaskName") or "").split("__")[0] == ref
                and t.get("status") in ("FAILED", "TIMED_OUT")]
    return {"step": ref, "words": _STEP_WORDS.get(ref, ref.replace("_", " ")), "status": last.get("status"),
            "failures": len(failures),
            "reason": str((failures[-1] if failures else {}).get("reasonForIncompletion") or "")[:600]}


def _deploy_task(wf: dict, ref: str) -> dict:
    """The newest output of one of a deploy run's steps (a step in its packaging loop runs up to three times)."""
    for t in reversed(wf.get("tasks") or []):
        if str(t.get("referenceTaskName") or "").split("__")[0] == ref:
            return t.get("outputData") or {}
    return {}


def deploy_view(run: str, wf: dict, *, blackboard_dir: str | None = None) -> dict:
    """What a deploy run's page shows (docs/DEPLOY.md): where it deploys, each step it took (its board), the recipe
    that packaged it, and how it ended. The cloud itself is read only on request (``deploy_releases``): gcloud is slow."""
    from common import blackboard as bb
    board_mod._use_board_dir(blackboard_dir)
    prep, settle = _deploy_task(wf, "prepare"), _deploy_task(wf, "settle")
    released = _deploy_task(wf, "release")
    unsettled = (str(wf.get("status")) == "COMPLETED" and not settle.get("verdict") and bool(released.get("promoted")))
    n = prep.get("names") or {}
    out = _coerce_map(wf.get("output"))
    return {"service": prep.get("service") or "", "project": n.get("project") or "", "region": n.get("region") or "",
            "steps": [{**(f.get("data") or {}), "ts": f.get("ts")} for f in bb.read_facts(run, kind="deploy_step")],
            # A settle step completed by hand in Conductor ends with no verdict: what it released is still live.
            "verdict": settle.get("verdict") or _set(out.get("verdict")) or ("DEPLOYED" if unsettled else ""),
            "unsettled": unsettled, "url": settle.get("url") or "",
            "revision": settle.get("revision") or (released.get("revision") if unsettled else "") or "",
            "release": settle.get("release") or (released.get("release") if unsettled else "") or "",
            "why": settle.get("why") or "", "watch": settle.get("watch") or "", "fixRequest": settle.get("fixRequest") or "",
            "report": settle.get("report") or "", "recipe": prep.get("recipe") or "",
            "database": str((_deploy_task(wf, "build").get("release") or {}).get("database") or ""),
            # Torn down after it went live: the service no longer exists, whatever the run's verdict said.
            "tornDown": next(({"by": str(f.get("author") or ""), "ts": f.get("ts"), "text": str((f.get("data") or {}).get("text") or "")}
                              for f in reversed(bb.read_facts(run, kind="deploy_step"))
                              if (f.get("data") or {}).get("step") == "teardown" and (f.get("data") or {}).get("gone")), None),
            "image": settle.get("image") or _deploy_task(wf, "build").get("image") or ""}


def _went_live(row: dict, steps: list[dict]) -> dict:
    """Whether a finished deploy put a release on its service: by its verdict, or, when its settle step was completed by
    hand in Conductor (deploy run R220: no verdict, no report), by its own record of the revision it released. {}
    when it did not; else what went live."""
    verdict = _set(row.get("verdict"))
    if verdict in ("DEPLOYED", "DEPLOYED_UNHEALTHY", "ROLLED_BACK"):
        return {"verdict": verdict}
    released = [d for d in steps if d.get("step") == "release" and d.get("revision")]
    if not verdict and released and not any(d.get("step") == "rollback" for d in steps):
        return {"verdict": "DEPLOYED", "revision": released[-1]["revision"], "release": released[-1].get("release"),
                "unsettled": True}
    return {}


def deploy_services(*, blackboard_dir: str | None = None, opener=None, server_url: str | None = None) -> dict:
    """Every service the factory has deployed, from its deploy runs (newest first): where it is, what is live on it
    (the newest deploy that put a release there), the newest deploy of any outcome, whether a deploy is running, and
    whether it was torn down after its last release. Cloud Run itself is read per service on request
    (``deploy_releases``)."""
    from common import blackboard as bb, deploy
    board_mod._use_board_dir(blackboard_dir)
    runs = list_swarm_runs(200, types=DEPLOY_TYPES, opener=opener, server_url=server_url)
    services: dict[tuple, dict] = {}
    for r in runs["items"]:  # newest first
        r = {**r, "verdict": _set(r.get("verdict"))}
        service = r.get("service") or deploy.service_name(str(r.get("repo") or ""))
        key = (r.get("project") or "", r.get("region") or "", service)
        s = services.setdefault(key, {"service": service, "project": key[0], "region": key[1], "repoName": r.get("repoName"),
                                      "latest": r, "live": None, "deploys": 0, "running": None, "tornDown": False})
        s["deploys"] += 1
        if str(r.get("status")) == "RUNNING" and not s["running"]:
            s["running"] = r
        if s["live"] is None and str(r.get("status")) != "RUNNING":
            went = _went_live(r, [f.get("data") or {} for f in bb.read_facts(str(r["id"]), kind="deploy_step")])
            if went:
                s["live"] = {**r, **went}
    for s in services.values():
        live = s["live"]
        if live:
            steps = [f.get("data") or {} for f in bb.read_facts(str(live["id"]), kind="deploy_step")]
            s["tornDown"] = any(d.get("step") == "teardown" and d.get("gone") for d in steps)
            rolled = [d for d in steps if d.get("step") == "rollback"]
            s["note"] = rolled[-1].get("text") if rolled else ""
    return {"services": sorted(services.values(), key=lambda s: str((s["latest"] or {}).get("startTime") or ""), reverse=True),
            "error": runs.get("error") or ""}


def _deploy_cloud(run: str, *, opener=None, server_url: str | None = None):
    """The cloud of the service a deploy run deployed: ``(Cloud, names, error)``."""
    from common import cloud_run
    wf = _get_run(run, tasks=True, opener=opener, server_url=server_url)
    if not wf or str(wf.get("workflowName") or wf.get("workflowType") or "") not in DEPLOY_TYPES:
        return None, {}, "that is not a deploy run"
    n = _deploy_task(wf, "prepare").get("names") or {}
    if not n.get("project"):
        return None, {}, "that deploy run never named its service"
    return cloud_run.Cloud(n), n, ""


def deploy_releases(run: str, *, opener=None, server_url: str | None = None) -> dict:
    """The service's releases as Cloud Run has them now: each revision, its release and commit, which one takes the
    traffic, and the one a rollback would go back to (and why not, when it cannot)."""
    from common import cloud_run, deploy
    cloud, n, error = _deploy_cloud(run, opener=opener, server_url=server_url)
    if error:
        return {"ok": False, "error": error}
    try:
        prod = n["service"]["production"]
        service = cloud.describe(prod)
        revisions = cloud.revisions(prod)
    except cloud_run.CloudError as e:
        return {"ok": False, "error": f"gcloud ({e.kind}): {e.message[-400:]}"}
    traffic = {str(t.get("revisionName")): t for t in (((service or {}).get("status") or {}).get("traffic") or [])}
    live = deploy.live_revision(service)
    back, why = deploy.rollback_target(revisions, live)
    rows = []
    for r in sorted(revisions, key=deploy.release_of, reverse=True):
        meta = r.get("metadata") or {}
        labels = meta.get("labels") or {}
        name = str(meta.get("name") or "")
        rows.append({"name": name, "release": labels.get("release") or "", "commit": labels.get("commit") or "",
                     "run": labels.get("run") or "", "created": meta.get("creationTimestamp") or "",
                     "percent": int((traffic.get(name) or {}).get("percent") or 0), "live": name == live,
                     "noRollback": str(labels.get("norollback") or "") == "true"})
    try:
        public = cloud.is_public(prod) if service else False
    except cloud_run.CloudError:
        public = None
    return {"ok": True, "service": prod, "project": n["project"], "region": n["region"], "public": public,
            "url": str(((service or {}).get("status") or {}).get("url") or ""), "live": live, "revisions": rows,
            "rollbackTo": back, "rollbackWhy": why}


def deploy_open(run: str, *, opener=None, server_url: str | None = None) -> dict:
    """Open a deployed service in this machine's browser: its own address when it is public; when it is private, the
    local proxy that attaches the operator's identity (a browser cannot, and the address answers 403 without it)."""
    import run_files
    from common import cloud_run
    cloud, n, error = _deploy_cloud(run, opener=opener, server_url=server_url)
    if error:
        return {"ok": False, "error": error}
    service = n["service"]["production"]
    try:
        if cloud.is_public(service):
            url = str(((cloud.describe(service) or {}).get("status") or {}).get("url") or "")
            if url:
                return {"ok": True, "url": url, "service": service, "public": True, **run_files.open_on_this_machine(url)}
        if not cloud.proxy_installed():
            return {"ok": False, "error": f"this machine has no gcloud {cloud_run.PROXY_COMPONENT} component: run "
                                          f"`gcloud components install {cloud_run.PROXY_COMPONENT}` once"}
        url = cloud.proxy(service)
    except cloud_run.CloudError as e:
        return {"ok": False, "error": f"gcloud ({e.kind}): {e.message[-400:]}"}
    return {"ok": True, "url": url, "service": service, "public": False, **run_files.open_on_this_machine(url)}


def deploy_access(run: str, public: bool, *, author: str, blackboard_dir: str | None = None, opener=None, server_url: str | None = None) -> dict:
    """Make a deployed service public (anyone with its address may call it) or private (only accounts granted it). A
    person's choice, made here; the next deploy keeps it. An organisation policy may forbid public services: its words
    are returned."""
    from common import blackboard as bb, cloud_run
    board_mod._use_board_dir(blackboard_dir)  # what it records goes on the run's own board
    cloud, n, error = _deploy_cloud(run, opener=opener, server_url=server_url)
    if error:
        return {"ok": False, "error": error}
    prod = n["service"]["production"]
    try:
        cloud.set_public(prod, public)
        now = cloud.is_public(prod)
    except cloud_run.CloudError as e:
        return {"ok": False, "error": f"gcloud ({e.kind}): {e.message[-400:]}"}
    url = str(((cloud.describe(prod) or {}).get("status") or {}).get("url") or "")
    bb.post_fact(run, author, "deploy_step", {"step": "access", "text": f"{author} made {prod} " + ("public" if now else "private")})
    return {"ok": True, "service": prod, "public": now, "url": url}


def deploy_rollback(run: str, to: str = "", *, author: str, blackboard_dir: str | None = None, opener=None, server_url: str | None = None) -> dict:
    """Send all of production's traffic back to an earlier release: the one before the live one, or ``to``. Refused
    while a deploy of the same service is running, and past a release that migrated the database destructively."""
    from common import blackboard as bb, cloud_run, deploy
    board_mod._use_board_dir(blackboard_dir)  # what it records goes on the run's own board
    cloud, n, error = _deploy_cloud(run, opener=opener, server_url=server_url)
    if error:
        return {"ok": False, "error": error}
    holder = cloud_run.take_lease(n, f"console:{author}")
    if holder:
        return {"ok": False, "error": f"deploy run {holder} is deploying this service now: roll back once it has settled"}
    try:
        prod = n["service"]["production"]
        revisions = cloud.revisions(prod)
        live = deploy.live_revision(cloud.describe(prod))
        target, why = deploy.rollback_target(revisions, live)
        if to and to != target:
            names = {str((r.get("metadata") or {}).get("name")) for r in revisions}
            if to not in names:
                return {"ok": False, "error": f"{prod} has no revision {to}"}
            if not target:
                return {"ok": False, "error": why}
            target = to
        if not target:
            return {"ok": False, "error": why}
        cloud.switch(prod, target)
    except cloud_run.CloudError as e:
        return {"ok": False, "error": f"gcloud ({e.kind}): {e.message[-400:]}"}
    finally:
        cloud_run.drop_lease(n, f"console:{author}")
    bb.post_fact(run, author, "deploy_step", {"step": "rollback", "text": f"{author} rolled {prod} back from {live} to {target}"})
    return {"ok": True, "service": prod, "from": live, "to": target}


def deploy_teardown(run: str, payload: dict, *, author: str, blackboard_dir: str | None = None, opener=None, server_url: str | None = None) -> dict:
    """Delete a deployed service: the service, its worker pool and jobs, and the local proxy. The person types the service's
    name to confirm. The database is deleted only when the app has one and they also type its instance's name; the
    images, secrets and service account are kept (they cost cents and a redeploy reuses them).

    What was done is recorded whatever happens after it: deploy run R119's service was deleted, then a database
    delete it never needed (the app has none) was refused, the request reported failure, nothing was recorded, and the
    page went on saying "Deployed"."""
    from common import blackboard as bb, cloud_run
    board_mod._use_board_dir(blackboard_dir)  # what it records goes on the run's own board
    cloud, n, error = _deploy_cloud(run, opener=opener, server_url=server_url)
    if error:
        return {"ok": False, "error": error}
    wf = _get_run(run, tasks=True, opener=opener, server_url=server_url) or {}
    release = _deploy_task(wf, "build").get("release") or {}
    has_db = str(release.get("database") or "") == "postgres"
    # Only what the release had: a teardown never touches what the app does not have (deploy run R119).
    has_worker, has_register = bool(str(release.get("worker") or "").strip()), bool(str(release.get("register") or "").strip())
    prod = n["service"]["production"]
    if str(payload.get("confirm") or "").strip() != prod:
        return {"ok": False, "error": f"type the service's name, {prod}, to confirm"}
    drop_db = bool(payload.get("deleteDatabase"))
    if drop_db and not has_db:
        return {"ok": False, "error": f"{prod} has no database to delete: tear down the service alone"}
    if drop_db and str(payload.get("confirmDatabase") or "").strip() != n["sqlInstance"]:
        return {"ok": False, "error": f"type the database instance's name, {n['sqlInstance']}, to delete it too"}
    holder = cloud_run.take_lease(n, f"console:{author}")
    if holder:
        return {"ok": False, "error": f"deploy run {holder} is deploying this service now"}
    done, gone, failed = [], False, ""
    try:
        cloud.stop_proxy(prod)
        done.append(f"deleted the service {prod}" if cloud.delete_service(prod) else f"the service {prod} was already gone")
        gone = True
        if has_worker and cloud.delete_worker_pool(n["workerPool"]["production"]):
            done.append(f"deleted the worker pool {n['workerPool']['production']}")
        if has_register:
            cloud.delete_job(n["registerJob"]["production"])
        if has_db:
            cloud.delete_job(n["job"]["production"])
        if drop_db and cloud.delete_instance():
            done.append(f"deleted the database instance {n['sqlInstance']} and every database in it")
    except cloud_run.CloudError as e:
        failed = f"gcloud ({e.kind}): {e.message[-400:]}"
    finally:
        cloud_run.drop_lease(n, f"console:{author}")
        bb.post_fact(run, author, "deploy_step", {"step": "teardown", "gone": gone, "text": f"{author}: " + "; ".join(
            done + ([f"then stopped: {failed}"] if failed else [])) if done or failed else f"{author}: nothing was done"})
    if failed:
        return {"ok": False, "error": failed, "done": done, "gone": gone}
    return {"ok": True, "done": done, "gone": gone,
            "kept": [f"the database instance {n['sqlInstance']}"] if has_db and not drop_db else []}


CHAIN_LIMIT = 60


def _came_from(w: dict) -> tuple[str, str]:
    """The run this one was started from, and how: ("continue", id) for a follow-up, a build of a product run's
    hand-over or a fix of a QA run's findings; ("qa", id) for a QA run of a build; ("", "") for a run started fresh."""
    cid = str(w.get("correlationId") or "")
    for link, prefix in (("continue", CONTINUE_PREFIX), ("qa", QA_PREFIX), ("deploy", DEPLOY_PREFIX)):
        if cid.startswith(prefix):
            return link, cid[len(prefix):]
    return "", ""


def run_chain(run: str, rows: list[dict]) -> dict | None:
    """The chain a run belongs to, from Conductor's run summaries (pure): product → the builds of its hand-over →
    the QA runs of each build → the builds that fixed their findings → ..., as a tree from the run nothing started.
    Each run names the one it came from in its correlation id (``launch``); the chain is those links followed up to
    the first run, then down to every run started from it. A run's own child workflows (items, a program's teams)
    carry the same correlation id and are not part of it. None when the run is alone. Each node says what has not
    been started from it yet: a product hand-over nobody has built, a finished build nobody has tested."""
    top = {str(w.get("workflowId")): w for w in rows if not w.get("parentWorkflowId") and w.get("workflowId")}
    if run not in top:
        return None
    kids: dict[str, list[str]] = {}
    for wid, w in top.items():
        _, parent = _came_from(w)
        if parent in top and parent != wid:
            kids.setdefault(parent, []).append(wid)
    root, seen = run, {run}
    while True:
        _, parent = _came_from(top[root])
        if parent not in top or parent in seen:
            break
        root = parent
        seen.add(root)
    count = 0

    def node(wid: str, link: str, on_path: set) -> dict:
        nonlocal count
        count += 1
        w = top[wid]
        kind = str(w.get("workflowType") or w.get("workflowName") or "")
        below = sorted(kids.get(wid, []), key=lambda k: str(top[k].get("startTime") or ""))
        children = [node(k, _came_from(top[k])[0], on_path | {wid}) for k in below
                    if k not in on_path and count < CHAIN_LIMIT]
        kinds = {str(top[k].get("workflowType") or "") for k in below}
        finished = str(w.get("status") or "") == "COMPLETED"
        # A run continued by one of its own kind is superseded by it: only the newer one is waiting on a build or a QA.
        return {"id": wid, "workflow": kind, "link": link, "current": wid == run, "children": children,
                "notBuilt": kind in PRODUCT_TYPES and finished and not kinds & set(SWARM_TYPES + PRODUCT_TYPES),
                "notTested": kind in SWARM_TYPES and finished and not kinds & set(SWARM_TYPES + QA_TYPES)}

    tree = node(root, "", set())
    return tree if tree["children"] else None


_PROJECT_HISTORY = None


def project_rows(*, opener=None, server_url=None):
    """Page through all user-facing workflows, independently of the run history display limit."""
    global _PROJECT_HISTORY
    from urllib.parse import quote
    query = quote("workflowType IN (" + ",".join(LIST_TYPES) + ")")
    # Browsers refresh the same history every few seconds. Share the search across readers;
    # the selected execution and its metered spend are still read fresh on each request.
    source = (server_url or os.environ.get("CONDUCTOR_SERVER_URL"), _conductor)
    previous = _PROJECT_HISTORY
    if opener is None and previous and previous[0] == source and time.monotonic() < previous[1]:
        return previous[2]
    rows = {}
    offset = 0
    while True:
        status, page = _conductor("GET", f"/workflow/search?start={offset}&size=2000&sort=startTime:DESC&freeText=*&query={query}",
                                  opener=opener, server_url=server_url)
        if status != 200 or not isinstance(page, dict) or "results" not in page:
            return None
        batch = page["results"]
        rows.update((w["workflowId"], w) for w in batch if w.get("workflowId"))
        offset += len(batch)
        if offset >= (page.get("totalHits") or 0):
            if opener is None:
                _PROJECT_HISTORY = (source, time.monotonic() + OP_CACHE_S, rows)
            return rows
        if not batch:
            return None


def project_spend(wf, rows, *, project_runs=None, opener=None, server_url=None):
    """Group asks by checkout and continuation, then count each execution's metered calls once."""
    from collections import defaultdict
    from common import budget_gate, links, usage
    if rows is None or not wf.get("workflowId"):
        return None
    run = wf["workflowId"]
    rows = {**rows, run: wf}
    adjacent = defaultdict(list)
    children = defaultdict(list)
    for wid, w in rows.items():
        parent = w.get("parentWorkflowId")
        if parent:
            children[parent].append(wid)
        if project_runs is not None:
            continue
        origin = parent or _came_from(w)[1]
        if origin:
            adjacent[wid].append(origin)
            adjacent[origin].append(wid)
        if parent:
            continue
        inp = _coerce_map(w.get("input"))
        path = _set(inp.get("repoPath")).split("/.cc-worktrees/")[0]
        if path:
            key = (worker_domain.of_run(w), os.path.normpath(path))
            adjacent[wid].append(key)
            adjacent[key].append(wid)
        remote = inp.get("link") or inp.get("repoUrl") or inp.get("repo")
        if remote:
            try:
                key = ("repository", links.parse(remote).key)
            except ValueError:
                continue
            adjacent[wid].append(key)
            adjacent[key].append(wid)

    pending = list(project_runs) if project_runs is not None else [run]
    seen = set()
    while pending:
        node = pending.pop()
        if node not in seen:
            seen.add(node)
            pending.extend(children.get(node, ()) if project_runs is not None else adjacent.get(node, ()))
    ids = {wid for wid in seen if wid in rows}
    if project_runs is not None:
        ids.update(project_runs)
    roots = {wid for wid in ids if rows.get(wid, {}).get("parentWorkflowId") not in ids}

    try:
        metered = usage.costs_by_run(ids)
        total = 0
        for root in roots:
            # Legacy workflow outputs can already include a delegated team's spend.
            # Use that rollup only when there are no invocation records for this ask.
            group = [root]
            for wid in group:
                group.extend(children.get(wid, ()))
            costs = [metered[wid] for wid in group if wid in metered]
            if costs:
                total += sum(costs)
                continue
            w = rows.get(root, {})
            out = _coerce_map(w.get("output"))
            cost = out.get("spendUsd", out.get("costUsd"))
            if cost is None and isinstance(w.get("output"), str) and w.get("status") in _TERMINAL:
                out = _finished_output(root, opener=opener, server_url=server_url)
                cost = out.get("spendUsd", out.get("costUsd"))
            total += float(cost) if _set(cost) else budget_gate.read_spend(root)["usd"]
        return {"usd": round(total, 6), "asks": len(roots)}
    except Exception as exc:
        print(f"[swarm-console] project spend unavailable for {run}: {type(exc).__name__}", file=sys.stderr)
        return None


def chain_of(run: str, *, opener=None, server_url: str | None = None, readonly=False, rows=None) -> dict | None:
    if rows is None:
        rows = project_rows(opener=opener, server_url=server_url)
    rows = [w for w in (rows or {}).values() if (w.get("workflowType") or w.get("workflowName")) in CHAIN_TYPES]
    tree = run_chain(run, rows)
    if not tree:
        return None
    by_id = {str(w.get("workflowId")): w for w in rows}

    def fill(n: dict, parent_kind: str) -> dict:
        row = _run_row(by_id[n["id"]], opener=opener, server_url=server_url, readonly=readonly)
        step, title = chain_step(n["workflow"], parent_kind, _input_of(n["id"], opener=opener, server_url=server_url))
        children = [fill(c, n["workflow"]) for c in n["children"]]
        if readonly:
            return {**n, **row, "step": step, "children": children}
        return {**n, **{k: row.get(k) for k in ("status", "verdict", "delivered", "spendUsd", "startTime", "endTime",
                                                  "report", "repoName", "url")},
                "step": step, "title": title or row.get("title") or "", "children": children}
    return fill(tree, "")


def skill_review_view(run: str, *, blackboard_dir: str | None = None) -> dict | None:
    """The loop of the run's required review skill, for the run's page (workers/common/skill_review.py ``view``)."""
    from common import blackboard as bb, skill_review
    board_mod._use_board_dir(blackboard_dir)
    return skill_review.view([f.get("data") or {} for f in bb.read_facts(run, kind=skill_review.PASS_KIND)])


def permission_catalog() -> dict:
    """Keep the factory policy, repository exceptions and run decisions distinct."""
    from common import blackboard, permissions as p, stacks, tools, tool_policy
    from common.allowed_domains import DEFAULT_ALLOWED_DOMAINS

    scope = cache(p.repository_scope)
    rules = p.factory_rules()
    defaults, requests, decisions, repositories = {}, {}, {}, {}
    for f in sorted(blackboard.facts_by_kind(p.REQUEST_KIND, p.DECISION_KIND, p.GRANT_KIND),
                    key=lambda row: row["ts"]):
        run, row = f["correlation_id"], f["data"]
        if not row.get("id"):
            continue
        key = run, row["id"]
        if f["kind"] == p.GRANT_KIND:
            if run == p.GRANTS_RUN and row.get("repository"):
                repo = scope(row["repository"])
                repositories[repo, row["id"]] = dict(row, repository=repo)
        elif f["kind"] == p.REQUEST_KIND:
            requests[key] = row
        else:
            decisions[key] = row
    # Older grants live on the machine that approved them. Never infer a
    # repository path from a sanitized filename or turn it into a factory rule.
    from common import csf_home
    for path in (csf_home.home() / "permissions").glob("*.json"):
        for row in p._legacy_standing(path.stem):
            if row.get("id"):
                repositories.setdefault((path.stem, row["id"]), dict(row, repository=path.stem, legacy=True))

    def default(kind, target, decision, source):
        defaults.setdefault((kind, target), dict(kind=kind, target=target, decision=decision, source=source))

    default("write", "Files inside the checkout", "grant", "Within the task’s write scope")
    default("write", "Git metadata (.git)", "deny", "Reserved for the harness")
    default("write", "Outside the checkout", "deny", "Repository boundary")
    for path in p.AGENT_CONFIG:
        default("write", path, "ask", "Protected agent settings")
    default("network", "Other network hosts", "ask", "When a worker reports a blocked host")
    default("tool", "Other missing tools", "grant" if tools.mode() == "auto" else "ask", "TOOL_INSTALL")
    default("host", "Toolchain readiness", "ask", "Requires a passing worker probe after setup")
    default("decision", "Docker daemon unavailable", "ask", "Checks readiness again before continuing")
    default("decision", "Decisions outside agent authority", "ask", "Lead-owned files stay with the lead")
    default("budget", "Extra budget", "ask", "Run only")
    default("rounds", "Extra rounds", "ask", "Run only")
    default("deploy", "Release to a service", "ask", "Approval can stand for the repository")
    for host in DEFAULT_ALLOWED_DOMAINS:
        default("network", host, "grant", "Default development host")
    for host in os.getenv("CSF_DEVELOPMENT_HOSTS", "").split(","):
        if host.strip():
            default("network", host.strip().lower(), "grant", "Configured development host")
    for host in stacks.hosts(list(stacks.PACKS)):
        packs = [key for key, pack in stacks.PACKS.items() if host in pack.hosts]
        default("network", host, "grant", "Stack only · " + ", ".join(packs))
    for item in [*requests.values(), *decisions.values(), *repositories.values(), *rules.values()]:
        kind, target = item.get("kind"), item.get("target")
        if kind == "host" and item.get("formula"):
            kind = "tool"
        if target and p.configurable(kind, target):
            auto = kind == "tool" and tools.mode() == "auto"
            default(kind, target, "grant" if auto else "ask", "Tool installation" if kind == "tool" else "On request")
    for tool in tool_policy.DEFAULT_DISALLOWED_TOOLS:
        default("agent", tool, "deny", "Default agent tool policy")
    for tool in tool_policy.DEFAULT_ALLOWED_TOOLS:
        default("agent", tool, "grant", "Default agent tool policy")
    for key, row in defaults.items():
        row["editable"] = p.configurable(*key)
        if key in rules:
            row.update(rules[key], source="Factory override", override=True)

    history = []
    for key in requests.keys() | decisions.keys():
        req, answer = requests.get(key, {}), decisions.get(key, {})
        item = {**req, **answer}
        history.append(dict(run=key[0], kind=item.get("kind"), target=item.get("target"),
                            source=item.get("requirement"),
                            repository=req.get("repo"), decision=answer.get("decision", "pending"),
                            by=item.get("by"), ts=item.get("ts"), scope=answer.get("scope", "run")))
    grants = []
    for row in repositories.values():
        rule = rules.get((row.get("kind"), row.get("target")))
        grants.append(dict(kind=row.get("kind"), target=row.get("target"), repository=row["repository"],
                           by=row.get("by"), ts=row.get("ts"), decision=rule["decision"] if rule else "grant",
                           source="Factory override" if rule else "Legacy grant" if row.get("legacy") else "Standing grant"))
    return dict(factory=list(defaults.values()), repositories=grants,
                history=sorted(history, key=lambda x: x["ts"] or 0, reverse=True))


def permission_view(run: str, *, blackboard_dir: str | None = None) -> dict:
    """The run's permission requests (docs/PERMISSIONS.md): those waiting for an approver, and the
    decisions made, newest first."""
    from common import permissions
    board_mod._use_board_dir(blackboard_dir)
    pending = permissions.pending(run)
    decided = sorted(permissions.decisions(run).values(), key=lambda d: -float(d.get("ts") or 0))
    label = cache(actors.sender_label)
    for row in [*pending, *decided]:
        row["byLabel"] = label(row.get("by") or "")
    return {"pending": pending, "decided": decided}


def permissions_waiting(*, opener=None, server_url: str | None = None, blackboard_dir: str | None = None) -> list[dict]:
    """Every running workflow's pending permission requests, for an approver (a person or an agent) that
    watches all runs: ``[{"run", "title", ...request}]``."""
    out = []
    for r in list_swarm_runs(types=LIST_TYPES, opener=opener, server_url=server_url).get("items") or []:
        if str(r.get("status")) != "RUNNING":
            continue
        for req in permission_view(str(r["id"]), blackboard_dir=blackboard_dir)["pending"]:
            out.append({"run": r["id"], "title": r.get("title") or "", **req})
    return out


def decide_permission(payload: dict, *, author: str, blackboard_dir: str | None = None) -> dict:
    """An approver's decision on one request: ``{"run", "id", "decision": grant|deny, "scope": run|repository,
    "note"}``, and for a run out of budget ``"addUsd"``: the dollars a grant adds. The run waiting on it continues
    with the answer."""
    from common import permissions
    board_mod._use_board_dir(blackboard_dir)
    run, rid = str(payload.get("run") or "").strip(), str(payload.get("id") or "").strip()
    if not run or not rid:
        return {"ok": False, "error": "run and id are required"}
    try:
        d = permissions.decide(run, rid, str(payload.get("decision") or ""), by=author,
                               note=str(payload.get("note") or ""), scope=str(payload.get("scope") or "run"),
                               add_usd=payload.get("addUsd"), add_rounds=payload.get("addRounds"))
    except (KeyError, ValueError) as e:
        return {"ok": False, "error": str(e).strip("'\"")}
    return {"ok": True, "decision": d}


def _required(spec, name: str) -> set[str]:
    """Fields a console launch must fill: the catalog's must-fill fields, plus — for an "at least one of"
    group where the form shows only one member — that member."""
    import catalog
    names = {f.name for f in spec.fields}
    out = {f.name for f in spec.fields if f.must_fill}
    for group in catalog.AT_LEAST_ONE_OF_GROUPS.get(name, ()):
        shown = [g for g in group if g in names]
        if len(shown) == 1:
            out.add(shown[0])
    return out


def launchers() -> list[dict]:
    """The launch forms, generated from the catalog (one definition of each form)."""
    import catalog
    policy = _module('model_profiles')
    model_settings = next((p.data for p in policy.load_profiles()), policy.DEFAULT_MODEL_PROFILES)
    profiles = sorted(model_settings.get('profiles', {}))
    from common import chores
    out = []
    for name in LAUNCH_TYPES:
        spec = catalog.CATALOG[name]
        out.append({**({"tools": chores.catalog()} if name == "chore" else {}), "workflow": name, "action": spec.action, "blurb": spec.blurb, "fields": [
            {"name": f.name, "label": f.label, "kind": f.kind, "default": f.form_default, "help": f.help,
             "choices": list(f.choices), "labels": list(f.labels), "advanced": f.advanced, "required": f.name in _required(spec, name),
             **({"themeDefaults": _theme_defaults(name)} if f.name == "theme" else {}),
             **({'kind': 'enum', 'choices': ['', *profiles], 'labels': ['Configured default', *profiles]} if f.name == 'modelProfile' else {}),
             **({'labels': [f"Default ({model_settings.get('choreProfile') or model_settings.get('defaultProfile') or 'standard'})", *profiles],
                 'help': 'Used for chore planning and implementation. Exact commands run directly.'}
                if f.name == 'modelProfile' and name == 'chore' else {})}
            for f in spec.fields]})
    return out


def _theme_defaults(workflow: str) -> dict:
    """What an empty UX theme choice wears, by template id ("" for no template), so the chooser previews it: the
    template's own theme, else Material 3 for a new product, else none."""
    from common import app_templates, ux_themes
    fallback = ux_themes.DEFAULT if workflow in PRODUCT_TYPES else ""
    return {"": fallback, **{tid: str((t.get("ux") or {}).get("design") or fallback)
                             for tid, t in app_templates.catalog().items()}}


def launch(payload: dict, *, author: str, opener=None, server_url: str | None = None, skill_defaults=None) -> dict:
    """Start a swarm run from the launch form. Required fields are checked here; optional fields left at
    their default are not sent (the workflow applies its own). Never passes a version (one version)."""
    # The worker it runs on decides where its repository is read: another machine's launch runs on that machine (its
    # checks, a follow-up's checkout, a new project's folder are all there).
    name = worker_domain.launch_name(str(payload.get("workflow") or ""))
    if name not in LAUNCH_TYPES:
        return {"ok": False, "error": f"cannot launch {name!r} from the console"}
    if skill_defaults is None:
        skill_defaults = _saved_skills(author, name)
    if not getattr(_ON_WORKER, "local", False):
        domain, no_worker = launch_domain(payload, author, prior=str(payload.get("continueFrom") or "").strip(),
                                          chain=str(payload.get("chainFrom") or "").strip(), opener=opener,
                                          server_url=server_url)
        if no_worker:
            return {"ok": False, "error": no_worker}
        remote = worker_call("launch", domain, payload={**payload, "workflow": name, **({"worker": domain} if domain else {})},
                             author=author, skill_defaults=skill_defaults)
        if remote is not NOT_REMOTE:
            return remote
    import catalog
    spec = catalog.CATALOG[name]
    values = catalog.normalize_local_paths(dict(payload.get("values") or {}))
    from common import request_images
    if values.get("descriptionImages") and not values.get(_TEXT_FIELD.get(name, "description")):
        values[_TEXT_FIELD.get(name, "description")] = "See attached image."
    if name in SWARM_TYPES and str(values.get('authentication')).lower() == 'true' and values.get('template'):
        from common.auth_gateway import supported
        if not supported(values['template']):
            return {'ok': False, 'error': 'This custom template does not declare a managed sign-in integration. Choose a bundled starter.'}
    # A build started on a QA run with no request of its own fixes what that run found: the request is its report.
    field = _TEXT_FIELD.get(name, "description")
    prior_id = str(payload.get("continueFrom") or "").strip()
    chore_parent = None
    if name == "chore" and prior_id:
        try:
            values = prepare_continuation(prior_id, values, name, opener=opener, server_url=server_url)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        chore_parent = values.pop("choreParent")
    # Resolve the requested operation before deriving repair mode. Run 7de14f90
    # replaced the review-fix text with a roadmap but retained the repair flag.
    whole = payload.get("wholeRoadmap") if isinstance(payload.get("wholeRoadmap"), dict) else None
    if name in SWARM_TYPES and whole and str(whole.get("product") or "").strip():
        # Every remaining step of a product's roadmap in ONE build run, instead of one build per step: the person
        # chose to build the roadmap in one shot.
        values[field] = product_build_request(str(whole["product"]).strip(), step=max(int(whole.get("step") or 1), 1),
                                              every=True, opener=opener, server_url=server_url)
        values.pop("repair", None)
    elif name not in QA_TYPES + DEPLOY_TYPES + ("chore",) and prior_id and not str(values.get(field) or "").strip():
        prior_wf = _get_run(prior_id, tasks=False, opener=opener, server_url=server_url) or {}
        prior_kind = str(prior_wf.get("workflowName") or prior_wf.get("workflowType") or "")
        if name in PRODUCT_TYPES and str(values.get("review") or "").lower() in ("true", "1"):
            # A product review of what a build made: the request is the review itself (common/product.py REVIEW_GUIDE).
            values[field] = ("Review what was built in this repository: against the product team's hand-over in "
                             "`product/` when there is one, else against the request it was built for and its README.")
        elif name in PRODUCT_TYPES:
            # A product run continued with no request: the team decides itself what to take further.
            values[field] = "Take this product further."
        elif prior_kind in PRODUCT_TYPES and not payload.get("allSteps") and review_fix_request(prior_id):
            # A build started on a product review fixes what the review found.
            values["repair"] = True
            values[field] = review_fix_request(prior_id)
        elif prior_kind in PRODUCT_TYPES:
            # A build started on a product run builds what that team handed over (product/, its roadmap's first step).
            values[field] = product_build_request(prior_id, opener=opener, server_url=server_url)
        elif prior_kind in DEPLOY_TYPES:
            # A build started on a deploy that did not go out fixes what stopped it.
            values[field] = str(_coerce_map(prior_wf.get("output")).get("fixRequest") or "")
        else:
            values[field] = fix_request(prior_id)["description"]
    if name == "chore":
        from common import chores
        try:
            chores.validate(values)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
    required = _required(spec, name)
    missing = [f.label for f in spec.fields if f.name in required and not str(values.get(f.name) or "").strip()]
    labels = {f.name: f.label for f in spec.fields}
    for group in catalog.AT_LEAST_ONE_OF_GROUPS.get(name, ()):
        shown = [g for g in group if g in labels]
        if len(shown) > 1 and not any(str(values.get(g) or "").strip() for g in shown):
            missing.append(" or ".join(labels[g] for g in shown))
    if missing:
        return {"ok": False, "error": "Fill in " + ", ".join(missing) + "."}
    prior = str(payload.get("continueFrom") or "").strip()
    asked = str(values.get(_TEXT_FIELD.get(name, "description")) or "")
    if name in QA_TYPES:
        problem = _qa_problem(values)
        if problem:
            return {"ok": False, "error": problem}
    if name in DEPLOY_TYPES:
        values, problem = _deploy_settings(values)
        if problem:
            return {"ok": False, "error": problem}
    if name in REVIEW_TYPES:
        values, problem = _review_target(values)
        if problem:
            return {"ok": False, "error": problem}
    elif str(values.get("link") or "").strip():
        # Every run with a link starts at swarm_intake, which parses it the same way: a link it cannot work from is
        # refused here, on the form. A build from a Jira link started anyway and showed as running while intake
        # failed on every retry.
        _ref, problem = _parse_link(str(values["link"]))
        if problem:
            return {"ok": False, "error": problem}
        if name == "chore" and _ref.kind != "repo":
            return {"ok": False, "error": "Choose a repository URL for a chore."}
    from common import skills as skills_mod
    folder = str(values.get("repoPath") or "")
    link = str(values.get("link") or "")
    suggested = skills_mod.suggested(folder, link).get("skills", {})
    values, problem = _merge_role_skills(values, {**suggested, **skill_defaults})
    if problem:
        return {"ok": False, "error": problem}
    if prior and name != "chore":
        # A follow-up run builds on a finished run's branch (its repoPath is a checkout of that branch); a QA
        # run started on a finished run tests that branch.
        try:
            values = prepare_continuation(prior, values, name, on_branch=bool(payload.get("onBranch")),
                                          opener=opener, server_url=server_url)
        except Exception as e:  # noqa: BLE001 - tell the human exactly what stands in the way
            return {"ok": False, "error": str(e)}
    repo = str(values.get("repoPath") or "")
    if name in SWARM_TYPES and not payload.get("buildAgain"):
        # A roadmap step already built (or being built) in this repository is not built again by accident: two builds
        # of one step can only be merged by throwing one away.
        key = _step_key(values.get(field))
        if key:
            built = step_builds(repo, key, continuing=prior, opener=opener, server_url=server_url)
            if built:
                b = built[0]
                shown = _ROADMAP_STEP.search(str(values.get(field) or ""))
                what = (f"Step {key[0]}, {_step_title(shown.group(2)) if shown else key[1]}," if key[0] != "hand-over"
                        else "This product hand-over")
                state = ("being built now" if b["status"] in ("RUNNING", "PAUSED") else
                         f"{str(b.get('verdict') or 'finished').lower()}, {'merged' if b['merged'] else 'not merged'}")
                return {"ok": False, "duplicate": built,
                        "error": f"{what} is already built on {b['branch'] or 'a branch'} (run {str(b['run'])[:8]}, {state}). "
                                 "Continue that build instead, or build it again anyway (buildAgain: true)."}
    for key, what in (("template", "A template"), ("theme", "A UX theme")):
        # A template and a UX theme are chosen when a project starts: never for a run that continues another, never for
        # code that exists.
        if not str(values.get(key) or "").strip() or name not in SWARM_TYPES + PRODUCT_TYPES:
            continue
        from common import app_templates, ux_themes
        # A run that continues another is still a project's start while its tree holds no code and no template (only
        # hand-overs: product/, design/): the first run that builds there lays the starter project down. Product
        # R044's starter never landed, and its build could not be given one (UI template RCA).
        started = bool(repo and os.path.isdir(repo) and (app_templates.has_code(repo) or app_templates.in_tree(repo)))
        if prior and started:
            return {"ok": False, "error": f"{what} is chosen only when a project starts; this run continues another, "
                                          "which keeps the one it was built with."}
        check = app_templates.refusal if key == "template" else ux_themes.refusal
        refused = check(repo, str(values[key]).strip()) if repo and os.path.isdir(repo) else ""
        if refused:
            return {"ok": False, "error": refused[0].upper() + refused[1:] + "."}
    if repo and name in PRODUCT_TYPES and not os.path.exists(repo):
        # A new product starts in a new, empty folder: the run makes it a repository.
        os.makedirs(repo, exist_ok=True)
    if repo and not os.path.isdir(repo) and not (name == "chore" and not os.path.exists(repo)):
        return {"ok": False, "error": f"Repo path {repo} is not a directory on this machine."}
    body = spec.build_payload(values)
    if chore_parent:
        body["choreParent"] = chore_parent
    try:
        request_images.attach(body, values.get("descriptionImages"), field)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if name in SWARM_TYPES and values.get("repair") is True:
        body["repair"] = True
    if name in REVIEW_TYPES:
        # pr_review takes the repository and number, and its gate is always on: the draft waits for a person.
        body.pop("link", None)
        body.update({"repo": values["repo"], "prNumber": values["prNumber"], "approve": True})
    # The run a follow-up continues is not a form field, so build_payload dropped it, and no console follow-up ever
    # reached swarm_setup with it: none warmed up from the earlier run's dependencies and measurement, and whether it
    # resumed or planned was guessed from its request's preamble (repair run R203 had continueFrom '').
    # A QA or product run names it too: its agents are handed what changed since and where it ended.
    if str(values.get("continueFrom") or "").strip() and name in SWARM_TYPES + QA_TYPES + PRODUCT_TYPES:
        body["continueFrom"] = str(values["continueFrom"]).strip()
    # Not a form field either: the ref a follow-up brings the earlier run's harness files back from.
    if str(values.get("restoreHarnessFrom") or "").strip() and name in _HARNESS_RESTORING:
        body["restoreHarnessFrom"] = str(values["restoreHarnessFrom"]).strip()
    # The model-profile snapshot of the policy edited under Settings, so the run records which policy
    # chose its models.
    model_profiles = _module("model_profiles")
    try:
        if body.get('modelProfile') or name == 'chore':
            model_profiles.bootstrap_profiles()
        body = model_profiles.apply_profile_snapshot(name, body)
    except model_profiles.ProfileError as e:
        return {"ok": False, "error": f"Fix the model settings first: {e}"}
    # A run from a link names its branch after the issue or pull request (intake does).
    if name in _BRANCHED and not str(body.get("branchName") or "").strip() and not str(body.get("link") or "").strip():
        # The result branch reads as what was asked for: swarm/<words of the request>-<run id>. A build of a roadmap
        # step is named after the step: from the request's words every step of the example app's roadmap (and every
        # follow-up of one) was swarm/what-product-team-handed-over-<run>, the preamble every step request starts
        # with, and step 6 (R208) could not be told from step 4 by its branch (2026-11-23).
        from common import git
        body["branchName"] = git.branch_slug(_step_words(asked) or asked or _title(name, values),
                                             prefix="qa" if name in QA_TYPES else "product" if name in PRODUCT_TYPES
                                             else "deploy" if name in DEPLOY_TYPES else "swarm")
    link = QA_PREFIX if name in QA_TYPES else DEPLOY_PREFIX if name in DEPLOY_TYPES else CONTINUE_PREFIX
    # A run started from another without building on its checkout (an integration run starts from the base and merges
    # the branch in) still belongs to that run's chain.
    chain = str(payload.get("chainFrom") or "").strip()
    domain, no_worker = launch_domain(payload, author, prior=prior, chain=chain, opener=opener, server_url=server_url)
    if no_worker:
        return {"ok": False, "error": no_worker}
    start = worker_domain.start_body({"name": name, "input": body, **({"correlationId": link + prior} if prior else
                                     {"correlationId": CONTINUE_PREFIX + chain} if chain else {})}, domain)
    if payload.get("a2aMessageId"):
        from console.a2a_agents import start_once
        status, wid = start_once(start, author, payload, _conductor, opener=opener, server_url=server_url)
    else:
        status, wid = _conductor("POST", "/workflow", start, opener=opener, server_url=server_url)
    if status != 200 or not isinstance(wid, str) or not wid:
        detail = wid.get("message") or wid.get("error") if isinstance(wid, dict) else wid
        return {"ok": False, "error": f"Conductor refused the start: {detail or status}",
                **({"unavailable": True} if payload.get("a2aMessageId") and status == 503 else {})}
    if not payload.get("a2aMessageId") or not actors.launch_record(wid):
        _record_start(wid, author, **({"continues": prior} if prior else {}),
                      **({"allSteps": True} if payload.get("allSteps") and name in SWARM_TYPES else {}))
    return {"ok": True, "run": wid, "workflow": start["name"], "author": author, **({"worker": domain} if domain else {}),
            **({"continues": prior, "repoPath": repo} if prior else {})}


def _parse_link(link: str):
    """``(link, "")`` for a link swarm_intake can work from, else ``(None, why not)`` in words for the form."""
    from common import links
    try:
        return links.parse(link), ""
    except links.LinkError as e:
        return None, str(e)


def _skill_key(author: str, workflow: str) -> str:
    import hashlib
    # Existing build preferences use this storage key on every installation.
    if workflow in SWARM_TYPES:
        workflow = "swarm"
    if workflow not in ("*", *LIST_TYPES):
        raise ValueError("Unknown workflow for skill defaults.")
    return f"skill-defaults/{hashlib.sha256(author.encode()).hexdigest()}/{workflow}.json"


def _skill_settings(author: str, workflow: str) -> dict:
    from common import blackboard
    raw = blackboard.backend_from_env().get(_skill_key(author, workflow))
    return json.loads(raw) if raw else {}


def _saved_skills(author: str, workflow: str) -> dict:
    return {**_skill_settings(author, "*"), **_skill_settings(author, workflow)}


def _save_skill_settings(author: str, workflow: str, defaults) -> None:
    from common import blackboard, skills
    if not isinstance(defaults, dict):
        raise ValueError("Give skill defaults as an object keyed by role.")
    for role, entries in defaults.items():
        if role not in (*skills.ROLES, "*"):
            raise ValueError(f"Unknown skill role: {role}")
        if role == "*" and isinstance(entries, str):
            skills.selection(entries)
            continue
        if not isinstance(entries, list):
            raise ValueError(f"Expected a list of skills for {role}.")
        for entry in entries:
            if isinstance(entry, str) and entry.strip():
                continue
            if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"].strip():
                raise ValueError(f"Each skill for {role} needs a name.")
            if any(type(entry[k]) is not bool for k in ("required", "subagents") if k in entry):
                raise ValueError("Required and subagents must be booleans.")
            if "threshold" in entry and entry["threshold"] not in ("major", "blocking"):
                raise ValueError("Use major or blocking for the review threshold.")
            if "maxPasses" in entry and (type(entry["maxPasses"]) is not int or not 1 <= entry["maxPasses"] <= 10):
                raise ValueError("Use 1 to 10 review passes.")
    blackboard.backend_from_env().put(_skill_key(author, workflow), json.dumps(defaults).encode())


def _merge_role_skills(values: dict, defaults=None) -> tuple[dict, str]:
    """Resolve the launch API and form inputs before recording the workflow. Explicit empty role lists clear a role."""
    from common import skills as skills_mod
    values = dict(values)
    roles = values.pop("roleSkills", None)
    raw = values.get("skills")
    try:
        if raw is not None and not isinstance(raw, (dict, str, list)):
            raise ValueError("Skills must be names, a list, or an object keyed by role.")
        if isinstance(raw, str) and raw.lstrip().startswith("{"):
            raw = json.loads(raw)
        if isinstance(roles, str) and roles.strip():
            roles = json.loads(roles)
        if roles not in (None, "") and not isinstance(roles, dict):
            raise ValueError("Skills by role must be an object.")
        if raw not in (None, "") and not isinstance(raw, dict) and not isinstance(roles, dict):
            skills_mod.plan(raw)
            return values, ""
        merged = dict(defaults or {})
        if isinstance(raw, dict):
            merged.update(raw)
        elif raw not in (None, ""):
            merged["*"] = raw
        merged.update(roles or {})
        if merged:
            skills_mod.plan(merged)
            values["skills"] = json.dumps(merged)
    except json.JSONDecodeError as exc:
        return values, f"Skills by role is not JSON: {exc}."
    except ValueError as exc:
        return values, str(exc)
    return values, ""


def _review_target(values: dict) -> tuple[dict, str]:
    """The pull request a review reads, ``repo`` (owner/name) and ``prNumber``, from the form's link; or why the link
    names no pull request."""
    link = str(values.get("link") or "").strip()
    ref, problem = _parse_link(link)
    if problem:
        return values, problem
    if ref.host != "github.com":
        return values, "The separate review workflow only accepts github.com pull requests."
    if ref.kind not in ("pull", "number") or not ref.number:
        return values, f"{link} is not a pull request: give its link (…/pull/12) or owner/name#12."
    if ref.kind == "number":
        # owner/name#12 may be an issue: GitHub numbers both from one sequence.
        from common import github
        try:
            kind = github.issue_or_pull(ref.slug, ref.number)
        except Exception as e:  # noqa: BLE001 - say what stands in the way
            return values, f"GitHub could not say what {ref.slug}#{ref.number} is: {e}"
        if kind != "pull":
            return values, f"{ref.slug}#{ref.number} is an issue, not a pull request."
    return {**values, "repo": ref.slug, "prNumber": ref.number}, ""


def review_view(wf: dict) -> dict:
    """What a pull request review's page shows: the pull request, the reviewer's draft (its verdict, summary and line
    comments), the questions asked of it and their answers, and, while the review gate is open, what may be decided.
    Once decided: what was posted on GitHub, or that nothing was."""
    inp, out = wf.get("input") or {}, _coerce_map(wf.get("output"))
    var = _coerce_map(wf.get("variables"))
    tasks = wf.get("tasks") or []
    slug, number = str(inp.get("repo") or ""), inp.get("prNumber")
    draft = _coerce_map(var.get("currentReview"))
    gate = next((t for t in reversed(tasks) if t.get("taskType") == "WAIT"
                 and str(t.get("referenceTaskName") or "").startswith("review_gate") and t.get("status") == "IN_PROGRESS"), None)
    actions = (gate or {}).get("inputData", {}).get("availableActions") or []
    diff = next(((t.get("outputData") or {}) for t in tasks if t.get("referenceTaskName") == "diff"), {})
    checkout = review_checkout(wf)
    history = var.get("investigationHistory") or out.get("investigationHistory") or []
    comments = [c for c in (draft.get("comments") or []) if isinstance(c, dict)]
    return {
        "repo": slug, "number": number, "url": f"https://github.com/{slug}/pull/{number}" if slug and number else "",
        "mode": inp.get("reviewMode") or "quick", "readerCount": diff.get("readerCount", 0),
        "guidance": str(inp.get("reviewGuidance") or ""),
        "draft": {"verdict": str(draft.get("verdict") or ""), "summary": str(draft.get("summary") or ""),
                  "comments": [{"path": c.get("path"), "line": c.get("line"), "body": c.get("body")} for c in comments],
                  # Never posted: the reviewer's account for the person deciding, and its answer to each of their points.
                  "assessment": str(draft.get("assessment") or ""),
                  "answers": [a for a in (draft.get("answers") or []) if isinstance(a, dict)]}
                 if draft else None,
        "changedFiles": diff.get("changedFiles") or out.get("changedFiles") or [],
        # Where the reviewer reads the code: the workflow's clone of the repository with the pull request's head
        # checked out, on the workers' machine (the console's own), kept after the review ends.
        "checkout": checkout,
        "waiting": bool(gate), "actions": [a for a in actions if a in ("approve", "revise", "investigate", "stop")],
        "questions": [{"question": h.get("question"), "answer": h.get("answer")} for h in history if isinstance(h, dict)]
                     if isinstance(history, list) else [],
        "decision": str(var.get("approvalState") or out.get("approvalState") or ""),
        "posted": str(var.get("publicationState") or out.get("publicationState") or "") == "published",
        "event": str(var.get("event") or out.get("event") or ""),
        "reviewUrl": str(var.get("reviewUrl") or out.get("reviewUrl") or ""),
        "inlineCount": var.get("inlineCount") or out.get("inlineCount") or 0,
        "costUsd": var.get("costUsd") or out.get("costUsd"),
    }


def review_checkout(wf: dict) -> dict:
    """The folder a review's reviewer reads (its ``clone`` step), the pull request branch and commit checked out there
    (its ``co`` step), and whether the folder is still on this machine."""
    from common import worker_domain as _wd
    remote = worker_call("review_checkout", _wd.of_run(wf), run=str(wf.get("workflowId") or ""))
    if remote is not NOT_REMOTE:
        return remote if isinstance(remote, dict) else {}
    out = {t.get("referenceTaskName"): t.get("outputData") or {} for t in wf.get("tasks") or []
           if t.get("referenceTaskName") in ("clone", "co")}
    path = str(out.get("clone", {}).get("repoPath") or "")
    return {"path": path, "branch": str(out.get("co", {}).get("branch") or ""),
            "head": str(out.get("co", {}).get("head") or ""), "exists": bool(path) and os.path.isdir(path)}


def review_decide(run: str, payload: dict, *, author: str, opener=None, server_url: str | None = None) -> dict:
    """A person's decision at a review's gate (docs/REVIEW.md): ``approve`` posts LGTM and the chosen line comments as an
    approving review; ``revise`` posts the chosen comments and the person's note as Request changes; ``investigate`` asks
    the reviewer the note's question and the draft comes back to the gate; ``stop`` posts nothing. ``review`` is the
    review as the person edited it, posted as it stands: ``{summary, comments: [{path, line, body}]}`` (the summary is
    the Request changes message; an approval posts LGTM). Without it, ``comments`` lists the indexes of the draft's
    comments to post (all when absent)."""
    action, note = str(payload.get("action") or ""), str(payload.get("note") or "").strip()
    if action not in ("approve", "revise", "investigate", "stop"):
        return {"ok": False, "error": "action must be approve, revise, investigate or stop"}
    wf = _get_run(run, tasks=True, opener=opener, server_url=server_url)
    if str(wf.get("workflowName") or "") not in REVIEW_TYPES:
        return {"ok": False, "error": f"Run {run} is not a pull request review."}
    view = review_view(wf)
    gate = next((t for t in reversed(wf.get("tasks") or []) if t.get("taskType") == "WAIT"
                 and str(t.get("referenceTaskName") or "").startswith("review_gate") and t.get("status") == "IN_PROGRESS"), None)
    if not gate:
        return {"ok": False, "error": "The review is not waiting for a decision"
                + (" yet: the reviewer is still reading." if wf.get("status") == "RUNNING" else ".")}
    if action not in view["actions"]:
        return {"ok": False, "error": "No more questions can be asked of this review; decide it."
                if action == "investigate" else f"{action} is not open at this review."}
    if (action == "investigate" or (action == "revise" and not isinstance(payload.get("review"), dict))) and not note:
        return {"ok": False, "error": "Ask the reviewer a question first." if action == "investigate"
                else "Say what the author must change: it is posted with the review."}
    draft = view["draft"] or {"summary": "", "verdict": "", "comments": []}
    every = [c for c in _coerce_map(_coerce_map(wf.get("variables")).get("currentReview")).get("comments") or []
             if isinstance(c, dict)]
    edited = payload.get("review") if isinstance(payload.get("review"), dict) else None
    if edited is not None and action in ("approve", "revise"):
        chosen, problems = [], []
        for n, c in enumerate(edited.get("comments") or [], 1):
            c = c if isinstance(c, dict) else {}
            path, body = str(c.get("path") or "").strip(), str(c.get("body") or "").strip()
            try:
                line = int(c.get("line"))
            except (TypeError, ValueError):
                line = 0
            if not path or line < 1 or not body:
                problems.append(f"comment {n} needs a file, a line and a text")
                continue
            chosen.append({"path": path, "line": line, "body": body, "severity": "blocking"})
        if problems:
            return {"ok": False, "error": "; ".join(problems).capitalize() + "."}
        message = str(edited.get("summary") or "").strip()
        if action == "revise":
            if not message:
                return {"ok": False, "error": "Write the review's message: it is posted with the requested changes."}
            note = message
    else:
        picked = payload.get("comments")
        chosen = every if picked is None else [every[i] for i in picked if isinstance(i, int) and 0 <= i < len(every)]
        message = draft["summary"]
    review = {"summary": message, "verdict": "approve" if action == "approve" else draft["verdict"] or "request_changes",
              "comments": chosen}
    result = {"action": action, "approved": action == "approve", "feedback": note, "review": review, "by": author,
              # The person's edited review is posted as it stands (gate_decision.review_to_publish).
              **({"final": True} if edited is not None and action == "revise" else {})}
    status, body = _conductor("POST", "/tasks", {"workflowInstanceId": run, "taskId": gate.get("taskId"),
                                                 "status": "COMPLETED", "outputData": result},
                              opener=opener, server_url=server_url)
    if status != 200:
        return {"ok": False, "error": f"Conductor refused the decision: {body}"}
    return {"ok": True, "run": run, "action": action, "comments": len(chosen), "author": author}


def _deploy_settings(values: dict) -> tuple[dict, str]:
    """A deploy's cloud settings, from the form or else from the console's environment (DEPLOY_GCP_PROJECT,
    DEPLOY_GCP_REGION, DEPLOY_AR_REPO, DEPLOY_WATCH_MINUTES in .env). The run carries them, so a deploy lands where
    it was started for even when the settings change later; workers need no restart to see them."""
    values = dict(values)
    for field, env in (("gcpProject", "DEPLOY_GCP_PROJECT"), ("gcpRegion", "DEPLOY_GCP_REGION"), ("arRepo", "DEPLOY_AR_REPO"),
                       ("watchMinutes", "DEPLOY_WATCH_MINUTES")):
        if not str(values.get(field) or "").strip() and os.environ.get(env, "").strip():
            values[field] = os.environ[env].strip()
    if not str(values.get("gcpProject") or "").strip() or not str(values.get("gcpRegion") or "").strip():
        return values, ("Name the Google Cloud project and region to deploy to: set DEPLOY_GCP_PROJECT and DEPLOY_GCP_REGION "
                        "in .env and restart the console, or fill them in on the form.")
    return values, ""


# ─────────────────────────────── a repository's unmerged branches ─────────────
def _branch_place(run: str, *, opener=None, server_url: str | None = None) -> tuple[str, str, str]:
    """``(main checkout, base branch, error)`` of the repository a finished run worked in."""
    from common import git
    wf = _get_run(run, tasks=True, opener=opener, server_url=server_url)
    if not wf:
        return "", "", "Conductor does not know this run."
    result = run_result({**wf, "workflowId": run}, opener=opener, server_url=server_url) or {}
    repo, base = str(result.get("repo") or ""), str(result.get("base") or "")
    if not repo or not os.path.isdir(repo):
        return "", "", "This run has no repository on this machine."
    main = git.main_checkout(repo)
    if not base:
        base = git.git(main, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
    return main, base, ""


def repo_branches(run: str, *, opener=None, server_url: str | None = None) -> dict:
    """Every run branch of the repository ``run`` worked in that is not yet in its base branch: how far each is ahead and
    behind, whether another already holds it, whether it merges cleanly (else the files that conflict), the run that
    made it, and an integration run already merging it. Two lines of work built from the same start (sample CRM's
    R164 and the build master already has) cannot merge without someone resolving them."""
    remote = worker_call("repo_branches", _domain_of(run), run=run)
    if remote is not NOT_REMOTE:
        return remote
    import re as _re
    from common import git
    main, base, error = _branch_place(run, opener=opener, server_url=server_url)
    if error:
        return {"ok": False, "error": error}
    branches = git.unmerged_branches(main, base)
    rows = list_swarm_runs(300, types=CHAIN_TYPES, opener=opener, server_url=server_url)["items"]
    by8 = {str(r.get("id"))[:8]: r for r in rows}
    by_id = {str(r.get("id")): r for r in rows}
    for b in branches:
        if not b["clean"] and not b.get("containedIn"):
            kind = line_kind(main, base, b["branch"], by_id, by8)
            b["kind"], b["kindWhy"] = kind["kind"], kind["why"]
        m = _re.search(r"-([0-9a-f]{8})$", b["branch"])
        made = by8.get(m.group(1)) if m else None
        b["run"] = {"id": made["id"], "title": made.get("title"), "workflow": made.get("workflow")} if made else None
        merging = next((r for r in rows if r.get("mergeBranch") == b["branch"]), None)  # newest first
        b["integration"] = ({"id": merging["id"], "status": merging.get("status"), "verdict": merging.get("verdict")}
                            if merging else None)
    return {"ok": True, "repo": main, "base": base, "branches": branches}


def _step_key(text: str) -> tuple:
    """The roadmap step a build request builds: (number, title without its size), ("hand-over",) for a build of a
    product hand-over that names no step, or () for anything else."""
    every = _ROADMAP_ALL.search(str(text or ""))
    if every:
        return (f"{every.group(1)}-{every.group(2)}", "every remaining step")
    m = _ROADMAP_STEP.search(str(text or ""))
    if m:
        return (m.group(1), _step_title(m.group(2)).strip().lower())
    return ("hand-over",) if str(text or "").startswith("Build what the product team handed over") else ()


def _lineage_steps(run_id: str, by_id: dict) -> tuple[set, str]:
    """The roadmap steps one line of work built (its tip and every run it continued, back to the first build of the
    line), and that first build's id. R164 (step 2) continued R027 (step 1): its line built both."""
    steps, cur, origin, seen = set(), str(run_id), str(run_id), set()
    while cur in by_id and cur not in seen:
        seen.add(cur)
        row = by_id[cur]
        if str(row.get("workflow")) not in SWARM_TYPES:
            break
        key = _step_key(_input_of(cur).get("description"))
        if key:
            steps.add(key)
        origin = cur
        prior = str(row.get("continues") or "")
        if prior not in by_id or str(by_id[prior].get("workflow")) not in SWARM_TYPES:
            break
        cur = prior
    return steps, origin


def line_kind(main: str, base: str, branch: str, by_id: dict, by8: dict) -> dict:
    """Whether a branch and the base are two lines building different things (complementary: merge both) or competing
    builds of the same thing (keep one). Competing when the lines built a roadmap step in common, or, for lines no
    roadmap names, when most of the files they changed are the same. sample CRM's two builds both built step 1 ("Work the
    exact promise") from the same product run, in different layouts (server/ against src/): only 9% of their files were
    shared, so the step, not the overlap, is what tells."""
    import re as _re
    from common import git
    m = _re.search(r"-([0-9a-f]{8})$", branch)
    tip = by8.get(m.group(1)) if m else None
    merged = [b for b in _lines_of(git.git(main, "branch", "--merged", base, "--format=%(refname:short)").stdout)
              if b.startswith("swarm/")]
    base_runs = [by8[x.group(1)] for b in merged for x in [_re.search(r"-([0-9a-f]{8})$", b)] if x and x.group(1) in by8]
    base_tip = max(base_runs, key=lambda r: str(r.get("startTime") or ""), default=None)
    ours, our_origin = _lineage_steps(str(base_tip["id"]), by_id) if base_tip else (set(), "")
    theirs, their_origin = _lineage_steps(str(tip["id"]), by_id) if tip else (set(), "")
    common = sorted(" ".join(k) for k in ours & theirs)
    overlap = git.changed_overlap(main, base, branch)
    competing = bool(common) or overlap["ratio"] >= 0.5
    why = (f"both lines built {', '.join('step ' + c if c[0].isdigit() else 'the product hand-over' for c in common)}"
           if common else f"{int(overlap['ratio'] * 100)}% of the files they changed are the same" if competing else
           f"they built different things ({int(overlap['ratio'] * 100)}% of their files in common)")
    return {"kind": "competing" if competing else "complementary", "why": why, "overlap": overlap,
            "base": {"run": base_tip["id"] if base_tip else "", "origin": our_origin, "steps": sorted(" ".join(k) for k in ours)},
            "branch": {"run": tip["id"] if tip else "", "origin": their_origin, "steps": sorted(" ".join(k) for k in theirs)}}


def _lines_of(text: str) -> list[str]:
    return [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]


def _last_measure(run_id: str) -> dict:
    wf = _get_run(run_id, tasks=True) or {}
    for t in reversed(wf.get("tasks") or []):
        if (str(t.get("referenceTaskName") or "").startswith(("remeasure", "measure", "baseline", "repair_result", "edit_result")) and t.get("status") == "COMPLETED"
                and not (t.get("outputData") or {}).get("skipped")):  # skipped: nothing measured (swarm_measure)
            res = (t.get("outputData") or {}).get("results") or []
            return {"green": sum(1 for r in res if r.get("exitCode") == 0), "total": len(res)}
    return {"green": 0, "total": 0}


def compare_lines(run: str, branch: str) -> dict:
    """The two competing lines side by side, for the person who chooses which to keep: each line's runs and the steps
    they built, its last measurement, the product-design check on its tree, its size and its data store, and a
    recommendation (more of its own checks green, then the closer design)."""
    remote = worker_call("compare_lines", _domain_of(run), run=run, branch=branch)
    if remote is not NOT_REMOTE:
        return remote
    import json as _json
    import re as _re
    import tarfile
    import tempfile
    from common import design_check, git
    main, base, error = _branch_place(run)
    if error:
        return {"ok": False, "error": error}
    rows = list_swarm_runs(300, types=CHAIN_TYPES)["items"]
    by_id = {str(r["id"]): r for r in rows}
    by8 = {str(r["id"])[:8]: r for r in rows}
    kind = line_kind(main, base, branch, by_id, by8)
    sides = {}
    for side, ref in (("base", base), ("branch", branch)):
        info = kind[side]
        tip = info["run"]
        with tempfile.TemporaryDirectory(prefix="sf-line-") as tmp:
            tar = os.path.join(tmp, "tree.tar")
            git.git(main, "archive", "-o", tar, ref)
            tree = os.path.join(tmp, "tree")
            with tarfile.open(tar) as tf:
                tf.extractall(tree, filter="data")
            design = design_check.check(tree)
            try:
                deps = _json.load(open(os.path.join(tree, "package.json"))).get("dependencies") or {}
            except (OSError, ValueError):
                deps = {}
            store = ("SQLite" if any("sqlite" in d for d in deps) or _re.search(r"node:sqlite", " ".join(
                open(os.path.join(b, f), errors="replace").read() for b, _, fs in os.walk(tree) for f in fs
                if f.endswith((".js", ".mjs", ".ts")) and "node_modules" not in b)[:2_000_000]) else
                "Postgres" if "pg" in deps else "files / in memory")
        mb = git.git(main, "merge-base", base, branch, check=False).stdout.strip()
        stat = git.git(main, "diff", "--shortstat", mb, ref, check=False).stdout.strip()
        sides[side] = {"ref": ref, "run": tip, "title": (by_id.get(tip) or {}).get("title", ""),
                       "origin": info["origin"], "steps": info["steps"], "measure": _last_measure(tip) if tip else {},
                       "design": {"ok": design.get("ok"), "summary": design.get("summary"),
                                  "misses": len(design.get("missing", [])) + len(design.get("different", [])) + len(design.get("stray", []))},
                       "size": stat, "store": store,
                       "lastChange": git.git(main, "log", "-1", "--format=%cr", ref, check=False).stdout.strip()}

    def score(s):
        # Its own checks first, then how much of the roadmap it built (keeping a line that built fewer steps throws
        # steps away: sample CRM's line B had built steps 1 and 2, line A only step 1), then the closer design (which the
        # kept line is held to from now on anyway).
        m = s["measure"] or {}
        return ((m.get("green", 0) / m["total"]) if m.get("total") else 0, len(s["steps"]), -s["design"]["misses"])
    keep = "base" if score(sides["base"]) >= score(sides["branch"]) else "branch"
    return {"ok": True, "base": base, "branch": branch, "kind": kind["kind"], "why": kind["why"], "sides": sides,
            "recommend": keep}


def _line_of(run: str, rows: dict) -> set[str]:
    """A build and every build it continued, back to the first of its line."""
    out, cur = set(), str(run or "")
    while cur and cur in rows and cur not in out and str(rows[cur].get("workflow")) in SWARM_TYPES:
        out.add(cur)
        cur = str(rows[cur].get("continues") or "")
    return out


def step_builds(repo: str, key: tuple, *, continuing: str = "", opener=None, server_url: str | None = None) -> list[dict]:
    """The build runs of the same repository that built (or are building) the roadmap step ``key`` (``_step_key``):
    the same number and the same title, since two product runs may number different steps alike. sample CRM's step 1
    was built twice, in parallel (face0072 and R027), and nothing said so."""
    from common import git
    if not key or not repo or not os.path.isdir(repo):
        return []
    main = git.main_checkout(repo)
    rows = list_swarm_runs(300, types=SWARM_TYPES, opener=opener, server_url=server_url)["items"]
    # A retry or a follow-up of a build continues its line: that line is not a second build of the step.
    same_line = _line_of(continuing, {str(r["id"]): r for r in rows})
    mains: dict[str, str] = {}
    out = []
    for r in rows:
        if str(r.get("status")) not in ("RUNNING", "PAUSED", "COMPLETED") or str(r["id"]) in same_line:
            continue  # a stopped or failed build did not build the step
        other = str(r.get("repo") or "")
        if not other or not os.path.isdir(other):
            continue
        # Only a folder in this repository can hold a build of it: its main checkout or a worktree under it. Git ran in
        # every build's folder on the machine, and product run R116's "Build step" failed on java-sdk run
        # R050's folder, a clone the OS had emptied in its temp folder (2026-12-21).
        if os.path.commonpath([os.path.realpath(other), os.path.realpath(main)]) != os.path.realpath(main):
            continue
        if other not in mains:
            mains[other] = git.main_checkout(other)
        if mains[other] != main:
            continue
        # Every build that names the step: a step after the first is built as a follow-up ("Build step N" starts one
        # on the last build's branch), so its request starts with the follow-up preamble, not the hand-over's.
        if _step_key(_input_of(str(r["id"]), opener=opener, server_url=server_url).get("description")) != key:
            continue
        wf = _get_run(str(r["id"]), tasks=True, opener=opener, server_url=server_url) or {}
        branch = str(_handoff(wf).get("branch") or "")
        head = git.git(main, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
        merged = bool(branch) and bool(git.holds_work_of(main, branch, head))
        out.append({"run": r["id"], "title": r.get("title"), "status": r.get("status"), "verdict": r.get("verdict"),
                    "branch": branch, "merged": merged, "repo": other})
    return out


def merge_one_branch(run: str, branch: str, *, set_aside: bool = False, opener=None, server_url: str | None = None) -> dict:
    """Merge one run branch that merges cleanly into the repository's base branch (``git.merge_branch``)."""
    remote = worker_call("merge_one_branch", _domain_of(run), run=run, branch=branch, set_aside=set_aside)
    if remote is not NOT_REMOTE:
        return remote
    from common import git
    main, base, error = _branch_place(run, opener=opener, server_url=server_url)
    if error:
        return {"ok": False, "error": error}
    try:
        merged = git.merge_branch(main, branch, base, set_aside=set_aside)
    except git.MergeBlocked as e:
        return {"ok": False, "error": str(e), "blockedBy": e.files}
    except Exception as e:  # noqa: BLE001 - say exactly why, and change nothing
        return {"ok": False, "error": str(e)}
    return {"ok": True, "branch": branch, "into": base, **(merged if isinstance(merged, dict) else {})}


def integration_request(branch: str, base: str, conflicts: list[str], made: dict | None) -> str:
    """The request of an integration run: merge ``branch`` into ``base`` and resolve what conflicts."""
    who = f" (run {str(made['id'])[:8]}: {made.get('title')})" if made else ""
    return (f"Integrate branch `{branch}`{who} into `{base}`. Two lines of work were built from the same start: what is "
            f"in `{base}` now, and `{branch}`. This checkout is `{base}` with `{branch}` merged in, and the merge stopped on "
            "conflicts. Resolve every conflict so the result keeps what BOTH lines built: their features, their fixes, "
            "their tests and their documents. Do not drop either line's work to make a conflict go away, and do not "
            "rebuild either line.\n\nThe files that conflict, with git's markers (`<<<<<<<`, `=======`, `>>>>>>>`) left "
            "in them:\n" + "\n".join(f"- `{c}`" for c in conflicts)
            + "\n\nThe harness has already settled its own records: `.cc/checks.json` holds both lines' checks (where both "
            "had a check with the same id, the branch's is renamed `<id>-merged`: keep ONE check that proves both lines' "
            "behaviour, and remove the other), `.cc/findings.json` both lines' findings, and the repository memory is "
            f"`{base}`'s. Every check must pass. The harness's own check `merge-conflicts-resolved` stays red while any "
            "conflict marker is left anywhere in the tree.")


def keep_one_request(kept: str, other: str, base: str, why: str) -> str:
    """The request of an integration run between two competing lines: the kept line is the checkout, the other is
    recorded as merged without its files, and only what the kept line lacks is ported."""
    return (f"Two competing builds of the same thing met here ({why}). The person chose to keep `{kept}`: this checkout "
            f"is that line, and `{other}` has been merged into it with `git merge -s ours`, so history records it but "
            "none of its files are here. Do not bring its implementation in. Read it with `git show <commit>:<path>` "
            "(its commit is MERGE_HEAD^2 of the first commit, or the branch name) and port ONLY what this line lacks: a "
            "journey of `product/bar.md` it covers and this line does not, a fix this line still needs. Name each thing "
            "you port and where it came from in your report; port nothing that this line already does in its own way. "
            f"Every check of this line must stay green. The result is merged into `{base}`.")


def integrate_branch(run: str, branch: str, *, author: str, keep: str = "", opener=None, server_url: str | None = None) -> dict:
    """Start an integration run for a branch that conflicts with the base: a build run that starts from the base, has
    the branch merged in, and resolves the conflicts (``mergeBranch``, docs/workflows.md). It belongs to the chain of
    the run that made the branch."""
    remote = worker_call("integrate_branch", _domain_of(run), run=run, branch=branch, author=author, keep=keep)
    if remote is not NOT_REMOTE:
        return remote
    from common import git
    found = repo_branches(run, opener=opener, server_url=server_url)
    if not found.get("ok"):
        return found
    b = next((x for x in found["branches"] if x["branch"] == branch), None)
    if not b:
        return {"ok": False, "error": f"{branch} is not an unmerged branch of {found['repo']}"}
    if b["clean"]:
        return {"ok": False, "error": f"{branch} merges cleanly: merge it instead"}
    if b.get("integration") and b["integration"].get("status") == "RUNNING":
        return {"ok": False, "error": f"run {b['integration']['id'][:8]} is already integrating {branch}"}
    if b.get("kind") == "competing":
        # Two builds of the same thing are never glued together (sample CRM: two backends and two APIs in one master):
        # the person keeps one, chosen from the comparison.
        if keep not in ("base", "branch"):
            return {"ok": False, "choose": True, "error": f"{branch} and {found['base']} are competing builds "
                    f"({b.get('kindWhy')}): choose which to keep"}
        kept, other = (found["base"], branch) if keep == "base" else (branch, found["base"])
        values = {"repoPath": found["repo"], "base": kept, "mergeBranch": other, "mergeStrategy": "ours",
                  "description": keep_one_request(kept, other, found["base"], b.get("kindWhy") or ""),
                  "specs": "none", "design": "none", "architects": "1", "verifiers": "0"}
        return launch({"workflow": worker_domain.BUILD, "values": values, **({"chainFrom": b["run"]["id"]} if b.get("run") else {})},
                      author=author, opener=opener, server_url=server_url)
    values = {"repoPath": found["repo"], "base": found["base"], "mergeBranch": branch,
              "description": integration_request(branch, found["base"], [c for c in b["conflicts"] if c not in
                                                                          git.HARNESS_SETTLED], b.get("run")),
              # It designs nothing and needs no verifiers: both lines' checks decide when the merge is done.
              "specs": "none", "design": "none", "architects": "1", "verifiers": "0"}
    return launch({"workflow": worker_domain.BUILD, "values": values, **({"chainFrom": b["run"]["id"]} if b.get("run") else {})},
                  author=author, opener=opener, server_url=server_url)


def merge_all_branches(run: str, *, author: str, opener=None, server_url: str | None = None) -> dict:
    """Bring every unmerged run branch of the repository into its base, oldest first: a branch another one holds is left
    to that one; a clean one is merged; the first that conflicts gets an integration run, and the rest wait for it
    (each merge changes the base the next is merged into)."""
    remote = worker_call("merge_all_branches", _domain_of(run), run=run, author=author)
    if remote is not NOT_REMOTE:
        return remote
    merged, skipped = [], []
    while True:
        found = repo_branches(run, opener=opener, server_url=server_url)
        if not found.get("ok"):
            return {**found, "merged": merged}
        todo = [b for b in found["branches"] if not b.get("containedIn")]
        clean = next((b for b in todo if b["clean"] and b["branch"] not in skipped), None)
        if clean:
            got = merge_one_branch(run, clean["branch"], opener=opener, server_url=server_url)
            (merged if got.get("ok") else skipped).append(clean["branch"])
            if not got.get("ok"):
                return {"ok": False, "error": got.get("error"), "merged": merged}
            continue
        conflicting = next((b for b in todo if not b["clean"]), None)
        if not conflicting:
            return {"ok": True, "merged": merged, "integration": None, "left": []}
        if conflicting.get("kind") == "competing":
            return {"ok": True, "merged": merged, "integration": None, "choose": conflicting["branch"],
                    "why": conflicting.get("kindWhy"), "left": [b["branch"] for b in todo if b is not conflicting]}
        if conflicting.get("integration") and conflicting["integration"].get("status") == "RUNNING":
            return {"ok": True, "merged": merged, "integration": conflicting["integration"]["id"],
                    "left": [b["branch"] for b in todo if b is not conflicting]}
        started = integrate_branch(run, conflicting["branch"], author=author, opener=opener, server_url=server_url)
        if not started.get("ok"):
            return {"ok": False, "error": started.get("error"), "merged": merged}
        return {"ok": True, "merged": merged, "integration": started["run"],
                "left": [b["branch"] for b in todo if b is not conflicting]}


def _qa_problem(values: dict) -> str:
    """Why a QA launch is refused ("" when it is fine). The workflow enforces the same rules (common/qa.py);
    saying so here answers the person before a run is started."""
    from common import qa
    try:
        asked = qa.asked_suites(values.get("suites"))
    except ValueError as e:
        return str(e).capitalize() + "."
    if values.get("qaScope") not in (None, "", "changes", "full"):
        return "Choose Changes only or Full project for QA."
    target = str(values.get("targetUrl") or "").strip()
    if target and not target.startswith(("http://", "https://")):
        return "The running URL must start with http:// or https://."
    if target and asked == ["chaos"]:
        return ("Chaos runs only against an app QA starts itself: it breaks things on purpose. Leave the URL empty, "
                "or pick other suites.")
    if str(values.get("baselines") or "compare").strip().lower() not in ("compare", "update"):
        return "Baselines is compare or update."
    return ""


RETRYABLE = {"FAILED", "TIMED_OUT", "TERMINATED"}


def lifecycle_actions(wf: dict) -> dict:
    """What can be done with a finished run, from its Conductor state (pure). ``retry`` resumes the same
    run from the step that failed — what completed is kept, and the board stays the run's own. ``startOver``
    starts a NEW run with the same input: Conductor's own restart reuses the run id, and the swarm's
    board is keyed by it, so the restarted run would read the old run's teams, done items and spend (spend
    counted twice against the ceiling). ``retryUnfinished``: Conductor reports a run that ended without
    delivering as COMPLETED, has no failed step to resume, and refuses a retry; the run is retried as a
    new run on its own branch instead. A child team of a program is driven by its program: none of these
    applies to it alone."""
    status = str(wf.get("status") or "")
    inp = wf.get("input") or {}
    top = not inp.get("parentCorrelationId") and not wf.get("parentWorkflowId")
    name = str(wf.get("workflowName") or wf.get("workflowType") or "")
    finished = status in _TERMINAL
    out = wf.get("output") or {}
    # Not delivered: said by `delivered`, or by the verdict alone. A product run's output has a verdict and no `delivered`,
    # so an INCOMPLETE product run (R214, 2026-12-04) could not be continued at all.
    undelivered = status == "COMPLETED" and (out.get("delivered") is False or str(out.get("delivered")).lower() == "false"
                                             or str(out.get("verdict") or "").upper() == "INCOMPLETE")
    return {"retry": top and status in RETRYABLE, "retryUnfinished": top and undelivered and name in LIST_TYPES,
            "startOver": top and finished and name in SWARM_TYPES + PRODUCT_TYPES,
            "editAndRun": top and finished and name in LIST_TYPES}


def retry_run(run: str, *, author: str = "", opener=None, server_url: str | None = None) -> dict:
    """Resume a failed, timed-out or stopped run from the step that ended it, or retry a run that
    finished without delivering as a new run on its branch."""
    status, wf = _conductor("GET", f"/workflow/{run}?includeTasks=true", opener=opener, server_url=server_url)
    if status != 200 or not isinstance(wf, dict):
        return {"ok": False, "error": f"Conductor does not know run {run}."}
    actions = lifecycle_actions(wf)
    if actions["retryUnfinished"]:
        return _retry_unfinished(run, wf, author=author, opener=opener, server_url=server_url)
    if not actions["retry"]:
        return {"ok": False, "error": f"Only a run that failed, was stopped or did not deliver can be retried "
                                      f"(this one is {str(wf.get('status') or 'unknown').lower()})."}
    # A run that outgrew Conductor's payload limit fails again one round after a retry (it keeps its definition and its
    # loop's output): it is continued as a new run on its branch, as the workers' recovery does (run R065).
    from common import run_recovery
    if run_recovery.payload_failure(str(wf.get("reasonForIncompletion") or "")):
        try:
            new = run_recovery.continue_as_new(run)
        except Exception as e:  # noqa: BLE001 - said to the person, who can try again
            return {"ok": False, "error": f"could not continue the run on its branch: {e}"}
        if author:
            _record_start(new, author, continuedFrom=run)
        return {"ok": True, "run": new, "from": run, "continued": True}
    # A failed child team is started afresh by its program's retry (its SUB_WORKFLOW task re-runs).
    status, body = _conductor("POST", f"/workflow/{run}/retry?resumeSubworkflowTasks=false",
                              opener=opener, server_url=server_url)
    if status not in (200, 204):
        detail = body.get("message") or body.get("error") if isinstance(body, dict) else body
        return {"ok": False, "error": f"Conductor refused the retry: {detail or status}"}
    return {"ok": True, "run": run}


def _retry_unfinished(run: str, wf: dict, *, author: str, opener=None, server_url: str | None = None) -> dict:
    """A new run on the branch of one that finished without delivering: the same launch form filled from
    the prior run's input, its own report of what is left added to the request, and a fresh budget. It
    goes through ``launch`` like a hand-filled continuation, so it takes only the form's fields (never a
    stale workspace or branch bookkeeping), the model policy as it stands now, and a result branch of its
    own. With no branch there is nothing to keep."""
    if not _handoff(wf).get("branch"):
        return start_over(run, author=author, opener=opener, server_url=server_url)
    import catalog
    name = worker_domain.launch_name(str(wf.get("workflowName") or wf.get("workflowType")))
    inp = wf.get("input") or {}
    values = {}
    for f in catalog.CATALOG[name].fields:
        given = next((inp[k] for k in (f.name, *f.targets) if inp.get(k) not in (None, "")), None)
        if given is not None and f.name not in ("template", "theme"):
            # A template and a theme are chosen when a project starts; the continued tree keeps them, and a launch that
            # names them again is refused (product run R214's continuation, 2026-12-04).
            values[f.name] = given
    field, report = _TEXT_FIELD[name], str((wf.get("output") or {}).get("report") or "").strip()
    values[field] = (str(values.get(field) or "").strip()
                     + (f"\n\nThe previous attempt did not finish. Its report:\n{report}" if report else "")
                     + "\n\nFinish everything this request still needs.")
    out = launch({"workflow": name, "values": values, "continueFrom": run, "onBranch": True}, author=author,
                 opener=opener, server_url=server_url)
    if not out.get("ok"):
        return out
    return {"ok": True, "run": out["run"], "from": run, "workflow": name}


def start_over(run: str, *, author: str = "", opener=None, server_url: str | None = None) -> dict:
    """Start a new run of the same workflow with the same input; the original stays as it was."""
    remote = worker_call("start_over", _domain_of(run), run=run, author=author)
    if remote is not NOT_REMOTE:
        return remote
    status, wf = _conductor("GET", f"/workflow/{run}?includeTasks=false", opener=opener, server_url=server_url)
    if status != 200 or not isinstance(wf, dict):
        return {"ok": False, "error": f"Conductor does not know run {run}."}
    if not lifecycle_actions(wf)["startOver"]:
        return {"ok": False, "error": "Only a finished top-level swarm run can be started over."}
    name = worker_domain.launch_name(str(wf.get("workflowName") or wf.get("workflowType")))
    repo = str((wf.get("input") or {}).get("repoPath") or "")
    if repo and not os.path.isdir(repo):
        return {"ok": False, "error": f"Repo path {repo} is no longer a directory on this machine."}
    # A started-over follow-up run still continues the run it continued.
    cid = str(wf.get("correlationId") or "")
    # Started over on the machine the run was on (its repository is there).
    start = worker_domain.start_body({"name": name, "input": dict(wf.get("input") or {}),
                                      **({"correlationId": cid} if cid.startswith(CONTINUE_PREFIX) else {})},
                                     worker_domain.of_run(wf))
    status, wid = _conductor("POST", "/workflow", start, opener=opener, server_url=server_url)
    if status != 200 or not isinstance(wid, str) or not wid:
        detail = wid.get("message") or wid.get("error") if isinstance(wid, dict) else wid
        return {"ok": False, "error": f"Conductor refused the start: {detail or status}"}
    if author:
        _record_start(wid, author, startedOverFrom=run)
    return {"ok": True, "run": wid, "from": run, "workflow": name}


# ─────────────────────────────── a run's result: branch, continue, ship ───────
# Every swarm run delivers onto its own branch in the repository it was pointed at. The console shows
# that branch as the run's result and offers what comes next: continue the work with a follow-up run,
# open a pull request (a GitHub remote is configured), or merge it into the branch it started from.
CONTINUE_PREFIX = "continue:"
SHIP_PREFIX = "ship:"
_TEXT_FIELD = {**dict.fromkeys(SWARM_TYPES, "description"), "qa": "description", "product": "description", "deploy": "description",
               "pr_review": "reviewGuidance"}
_BRANCHED = (*SWARM_TYPES, "qa", "product", "deploy")


def _handoff(wf: dict) -> dict:
    """Where a run's work landed (``sourceHandoff``): its own output, or — for the front door, which
    routes to a stage workflow — the output of the stage it ran."""
    found = (wf.get("output") or {}).get("sourceHandoff")
    if isinstance(found, dict) and found.get("branch"):
        return found
    for t in reversed(wf.get("tasks") or []):
        h = (t.get("outputData") or {}).get("sourceHandoff")
        if t.get("taskType") == "SUB_WORKFLOW" and isinstance(h, dict) and h.get("branch"):
            return h
    return {}


def _setup_branches(wf: dict) -> dict:
    """The branch a run's setup step made and the branch it started from (a pure read of the execution): what a run
    that never finished can still say about where its work is."""
    setup = next((t for t in reversed(wf.get("tasks") or []) if t.get("referenceTaskName") == "setup"), {})
    out = setup.get("outputData") or {}
    if not out.get("branch"):
        return {}
    return {"branch": str(out.get("branch") or ""), "originalBranch": str(out.get("originalBranch") or "")}


def stopped_handoff(wf: dict) -> dict:
    """Where a run that never reached its last step left its work: the branch its setup made, in its own clone. A run
    hands its branch back as it finishes, so a stopped one had none, and the console could not continue it: run
    face0016, stopped to start fresh, "reported no result branch to continue from" (2026-12-03). What its agents left
    in the clone after the last commit is committed first, then the branch is brought into the repository if the clone
    is not a worktree of it (the workers' recovery does the same, common/run_recovery.py)."""
    from common import git
    setup = next((t for t in reversed(wf.get("tasks") or []) if t.get("referenceTaskName") == "setup"), {})
    out = setup.get("outputData") or {}
    branch, work = str(out.get("branch") or ""), str(out.get("workdir") or "")
    repo = git.live_checkout(str((wf.get("input") or {}).get("repoPath") or ""))
    if not (branch and repo and work and os.path.isdir(work)):
        return {}
    git.stage_all(work)
    if git.git(work, "diff", "--cached", "--quiet", check=False).code != 0:
        git.git(work, "commit", "--quiet", "--no-verify", "-m", "work in the tree when the run was stopped")
    if git.git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).code != 0:
        git.git(repo, "fetch", "--quiet", work, f"+{branch}:{branch}")
    return {"branch": branch, "sourceRepoPath": repo, "stopped": True}


def _get_run(run: str, *, tasks: bool, opener=None, server_url: str | None = None) -> dict:
    status, wf = _conductor("GET", f"/workflow/{run}?includeTasks={'true' if tasks else 'false'}",
                            opener=opener, server_url=server_url)
    return wf if status == 200 and isinstance(wf, dict) else {}


# A run's input, by run id: it never changes once the run is started, so one read per run per console process. The
# search's summaries carry it as a Java Map toString(), which a comma or a brace in a request cuts short.
_INPUTS: dict[str, dict] = {}


def _input_of(run: str, *, opener=None, server_url: str | None = None) -> dict:
    if run not in _INPUTS:
        inp = (_get_run(run, tasks=False, opener=opener, server_url=server_url) or {}).get("input")
        if not isinstance(inp, dict):
            return {}
        _INPUTS[run] = inp
    return _INPUTS[run]


def chain_step(kind: str, parent_kind: str, inp: dict) -> tuple[str, str]:
    """What a run is in its chain, and its title there, from its request (pure): ("Build", "Step 2: Search contacts")
    for a build of a product's roadmap step, ("Fix", "5 defects from QA") for a fix of a QA run's findings, and so
    on. The run's own title is its request's first line, which for every run started from another is the same
    preamble ("Build what the product team handed over…", "Follow-up to an earlier swarm run…")."""
    text = str(inp.get("description") or inp.get("request") or "").strip()
    first = lambda s: (s.strip().splitlines() or [""])[0][:120]  # noqa: E731
    if kind == "chore":
        return "Chore", first(text or str(inp.get("command") or inp.get("tool") or ""))
    if kind in QA_TYPES:
        return "QA", ""
    if kind in DEPLOY_TYPES:
        return "Deploy", ""
    if kind in PRODUCT_TYPES:
        if parent_kind in PRODUCT_TYPES:
            focus = text.split("What the person asked to focus on:", 1)
            return "Product", first(focus[1]) if len(focus) > 1 else "taken further"
        return "Product", first(text)
    every = _ROADMAP_ALL.search(text)
    if every:
        return "Build", f"Steps {every.group(1)} to {every.group(2)}: every remaining step in one build"
    step = _ROADMAP_STEP.search(text)
    if step:
        return "Build", f"Step {step.group(1)}: " + _step_title(step.group(2))
    from common import deploy, qa
    if parent_kind in DEPLOY_TYPES or text.startswith(deploy.FIX_REQUEST):
        return "Fix", "what stopped the deploy"
    if parent_kind in QA_TYPES or text.startswith(qa.FIX_REQUEST):
        n = re.search(r": (\d+) defect\(s\)", text)
        return "Fix", (f"{n.group(1)} defect{'' if n.group(1) == '1' else 's'} from QA" if n else "what QA found")
    if text.startswith("Follow-up to an earlier swarm run"):
        rest = text.split("\n\n", 1)
        return "Follow-up", first(rest[1]) if len(rest) > 1 else ""
    return "Build", first(text)


def _lineage(wf: dict, *, opener=None, server_url: str | None = None) -> list[dict]:
    """The runs this one continues, nearest first: each run's correlation id names the run it came from
    (``continue:<run>`` for a follow-up or a fix of QA's findings, ``qa:<build>`` for the QA run of a build).
    The walk goes through a QA run to the build it tested: stopping there made the tested build's branch the base, so
    every Merge after the example app's QA fix (R122) went into swarm/example-follow-up-R273 instead of
    master, and master fell four deliveries behind (R152, R024, R277, R208; 2026-11-23)."""
    out, seen, cur = [], set(), wf
    while len(out) < CHAIN_LIMIT:
        link, pid = _came_from(cur)
        if link not in ("continue", "qa") or not pid:
            break
        if pid in seen:
            break
        seen.add(pid)
        cur = _get_run(pid, tasks=True, opener=opener, server_url=server_url)
        if not cur:
            break
        # A run from a pull request link: the pull request's real branch on GitHub, which a follow-up's pull request
        # goes into (the run's own branch name is the harness's local copy of it).
        pull = _coerce_map(_coerce_map(cur.get("output")).get("target"))
        pull = pull if pull.get("kind") == "pull" else {}
        own_pr = _coerce_map(_coerce_map(cur.get("output")).get("pullRequest"))
        pr_url = str(own_pr.get("url") or pull.get("url") or "")
        if not pr_url and str(cur.get("status") or "") in _TERMINAL:
            pr_url = str(_latest_ship(pid, opener=opener, server_url=server_url).get("url") or "")
        # A run that was stopped never handed its branch back, but its setup step recorded the branch it made and the
        # one it started from. Read as "no branch, no base", stopped build face0016 dropped out of its line, and its
        # follow-up face0176 took the stopped run's own branch for the line's base: Merge and the pull request both
        # defaulted to swarm/...-face0016 instead of master (2026-12-03).
        landed = _handoff(cur) or _setup_branches(cur)
        out.append({"id": pid, "title": _TITLES.get(pid) or _title(str(cur.get("workflowName") or ""), cur.get("input") or {}),
                    "branch": landed.get("branch") or "", "base": landed.get("originalBranch") or "",
                    "status": cur.get("status"), "workflow": str(cur.get("workflowName") or cur.get("workflowType") or ""),
                    "pullHead": str(pull.get("headBranch") or ""),
                    "pullHeadRepo": str(pull.get("headRepo") or ""), "pullBase": str(pull.get("base") or ""),
                    "prUrl": pr_url})
    return out


def _latest_ship(run: str, *, opener=None, server_url: str | None = None) -> dict:
    from urllib.parse import quote
    query = quote(f"workflowType IN (ship_run) AND correlationId = '{SHIP_PREFIX}{run}'")
    status, body = _conductor("GET", f"/workflow/search?start=0&size=1&sort=startTime:DESC&freeText=*&query={query}",
                              opener=opener, server_url=server_url)
    hits = (body or {}).get("results") or [] if status == 200 and isinstance(body, dict) else []
    hits = [h for h in hits if (h.get("workflowType") or h.get("workflowName")) == "ship_run"]
    if not hits:
        return {}
    h = hits[0]
    out = _coerce_map(h.get("output"))
    # The base it was opened against, as asked (its input): the page said a pull request opened against main was open
    # against the branch a new one would go into.
    return {"run": h.get("workflowId"), "status": h.get("status"), "base": str(_coerce_map(h.get("input")).get("base") or ""),
            "url": out.get("prUrl") or "",
            "number": out.get("prNumber") or 0, "state": out.get("publicationState") or "",
            "reason": out.get("reason") or h.get("reasonForIncompletion") or ""}


def why_not_delivered(wf: dict) -> dict | None:
    """Why a finished build run was not delivered, from its own steps: how it ended (out of budget, nothing more
    for the team, the last round), the checks still red with the line each printed, and the lead's last words.
    The page said INCOMPLETE and nothing else, and every incomplete run had to be investigated by hand."""
    if str(wf.get("status") or "") != "COMPLETED" or str((wf.get("output") or {}).get("verdict") or "") in ("", "DELIVERED"):
        return None
    if str(wf.get("workflowName") or wf.get("workflowType") or "") in QA_TYPES + PRODUCT_TYPES + DEPLOY_TYPES:
        # A deploy says itself why it did not go out (its report). A QA run's failing tests are its findings, not its failure, and its report says what it could not cover; a
        # product run's tab says why it handed over. The build's explanation read "it used all 1 rounds" over a list
        # of QA's own findings.
        return None
    output = wf.get("output") or {}
    if output.get("verdict") == "INCOMPLETE" and isinstance(output.get("passes"),dict):
        latest = output["passes"].get(f"{output['stage']}-{output['rounds']}", {})
        findings = [dict(id=owner,said=str(row.get("output") or row.get("reason") or row))
                    for field in ("blocked","defects") for owner,rows in latest.get(field,{}).items() for row in rows]
        # An execution iteration records one note per item it could not deliver or skipped.
        findings += [dict(id=row.get("id"), said=f"{row.get('status')}: {row.get('reason')}")
                     for row in latest.get("items") or [] if isinstance(row, dict) and row.get("status")]
        return dict(ended=f"{output['stage']} ended incomplete on pass {output['rounds']}",red=findings,
                    checks=0,green=0,lead=output.get("assessment"),passes=output["passes"])
    tasks = wf.get("tasks") or []
    decide = next((t.get("outputData") or {} for t in reversed(tasks)
                   if str(t.get("referenceTaskName") or "").startswith("decide")), {})
    measured = next(((t.get("outputData") or {}).get("results") or [] for t in reversed(tasks)
                     if str(t.get("referenceTaskName") or "").startswith(("remeasure", "measure", "baseline", "repair_result", "edit_result"))
                     and not (t.get("outputData") or {}).get("skipped")), [])
    rounds = sum(1 for t in tasks if str(t.get("referenceTaskName") or "").startswith("decide"))
    ceiling = decide.get("ceilingUsd") or (wf.get("input") or {}).get("ceilingUsd")
    spent = decide.get("spentUsd") or (wf.get("output") or {}).get("spendUsd")
    settlement = _coerce_map(_coerce_map(wf.get("output")).get("delivery"))
    if settlement.get("reason"):
        ended = settlement["reason"]
    elif decide.get("overBudget"):
        ended = f"it spent its ceiling (${float(spent or 0):.2f} of ${ceiling}) with work still to do"
    elif decide.get("idle"):
        ended = "its lead handed the team nothing more to do while checks were still red"
    elif rounds >= int((wf.get("input") or {}).get("maxRounds") or 8):
        ended = f"it used all {rounds} rounds"
    else:
        ended = "its lead did not deliver it"
    red = [{"id": r.get("id"), "said": " ".join(str(r.get("output") or "").split())[-240:]}
           for r in measured if r.get("exitCode") != 0 and not r.get("unmeasured")]
    return {"ended": ended, "red": red, "green": sum(1 for r in measured if r.get("exitCode") == 0),
            "checks": len(measured), "lead": str(decide.get("assessment") or (wf.get("output") or {}).get("assessment") or "")}


def run_result(wf: dict, *, opener=None, server_url: str | None = None) -> dict | None:
    """A finished run's result: the branch its work is on, what it adds over the branch the work
    started from, and which next steps apply. None while the run has not reported a branch."""
    from common import worker_domain as _wd
    remote = worker_call("run_result", _wd.of_run(wf), run=str(wf.get("workflowId") or ""))
    if remote is not NOT_REMOTE:
        return remote
    from common import git
    h = _handoff(wf)
    branch, repo = str(h.get("branch") or ""), git.live_checkout(str(h.get("sourceRepoPath") or ""))
    if not branch or not repo or not os.path.isdir(repo):
        return None
    status = str(wf.get("status") or "")
    lineage = _lineage(wf, opener=opener, server_url=server_url)
    # Where the work is merged is the branch it started from (``originalBranch``): a follow-up continues an earlier run's
    # branch or a pull request's, and its work belongs there, not on the branch the first run of the chain started
    # from (the console offered only `main` for a follow-up on an existing branch). The chain's root stays visible.
    root = str((lineage[-1]["base"] if lineage else "") or "")
    # The line's base: the branch its FIRST build started from (main, or whatever branch the work began on). Every run of
    # the line merges and opens its pull request there: a follow-up's branch holds the earlier runs' work too, so its
    # pull request into main carries all of it (R086, a follow-up of a follow-up, offered the previous run's branch).
    # A line that began on an existing pull request has that pull request's branch as its base. Product and QA runs are
    # skipped: their branches hold hand-overs and reports, not the code.
    kind = str(wf.get("workflowName") or wf.get("workflowType") or "")
    builds = [s for s in lineage if worker_domain.launch_name(s.get("workflow")) == worker_domain.launch_name(kind)
              and (s.get("branch") or s.get("base"))]
    first = builds[-1] if builds else {}
    base = str((first.get("branch") if first.get("pullHead") else first.get("base")) or h.get("originalBranch") or root)
    # The working branch: while an earlier run of the line has an OPEN pull request, the line's work goes onto that
    # pull request's branch (merged into it, which updates the pull request, or by a pull request into it); once it is
    # merged or closed, back to the line's base.
    working = next((s for s in builds if s.get("prUrl") and s.get("branch") and pr_state(s["prUrl"]) == "OPEN"), None)
    if working:
        base = str(working["branch"])
    working_pr = str(working.get("prUrl") or "") if working else ""
    # Where a merge into the working branch is pushed: the pull request's real branch on GitHub. A line that began on
    # someone's pull request works on a local copy (conductor/pr-1918-...); pushing that name would make a new branch and
    # leave the pull request as it was. A pull request from a fork cannot be pushed to from here: "".
    working_push = ("?" if working.get("pullHead") else str(working["branch"])) if working else ""  # "?": needs the remote
    in_place = branch == str(h.get("originalBranch") or "")
    if base and base != branch and root and base != root:
        try:
            if (not git.git(repo, "rev-parse", "--verify", "--quiet", base, check=False).stdout.strip()
                    or git.git(repo, "merge-base", "--is-ancestor", base, root, check=False).code == 0):
                base = root  # gone, or the main branch has it: the work starts from the main branch now
        except Exception:  # noqa: BLE001 - unreadable: keep the branch the run recorded
            pass
    try:
        summary = git.branch_summary(repo, branch, base if not in_place else "")
        remote = git.remote_info(repo)
    except Exception as e:  # noqa: BLE001 - the repository moved or is unreadable: show why
        return {"branch": branch, "repo": repo, "error": str(e), "actions": {}}
    finished = status in _TERMINAL
    exists = summary.get("exists", False)
    merged = bool(summary.get("merged"))
    has_work = exists and (in_place or summary.get("commits", 0) > 0)
    targets = merge_targets(repo, branch, [base, (remote or {}).get("defaultBranch") or "", root]) if exists else []
    # A run from a link opens its own pull request; others are shipped from the console (a ship_run).
    out = _coerce_map(wf.get("output"))
    own, linked = _coerce_map(out.get("pullRequest")), _coerce_map(out.get("target"))
    ship = ({"url": own.get("url"), "number": own.get("number") or 0, "state": "published", "status": "COMPLETED",
             "base": str(linked.get("base") or ""),
             "draft": bool(own.get("draft")) and not out.get("readyForReview"), "ci": str(out.get("ci") or "")}
            if own.get("url") else
            _latest_ship(str(wf.get("workflowId") or ""), opener=opener, server_url=server_url) if finished else {})
    default = (remote or {}).get("defaultBranch") or ""
    place = continuation_place(repo, branch, str(h.get("commit") or "")) if exists else None
    if working_push == "?":
        working_push = (str(working["pullHead"]) if working.get("pullHeadRepo") in ("", (remote or {}).get("github"))
                        else "")
    # A pull request goes where the merge goes: into the branch the work started from when that is not the default
    # branch (a follow-up's or a pull request's branch: a stacked pull request), else the linked pull request's base.
    target = base if base and base != default and not in_place else (linked.get("base") or default or base)
    # A follow-up on a pull request's branch: the harness's local name for that branch (conductor/pr-1918-...) is not the
    # pull request's branch on GitHub. The pull request goes into its real head branch, which GitHub has; from a fork
    # it cannot (a pull request in this repository targets this repository's branches), so into that pull request's base.
    pr_of_base = next((s for s in lineage if s.get("branch") == base and s.get("pullHead")), None)
    if pr_of_base:
        same_repo = pr_of_base.get("pullHeadRepo") in ("", (remote or {}).get("github"))
        target = pr_of_base["pullHead"] if same_repo else (pr_of_base.get("pullBase") or default or target)
    # A branch the remote does not have yet is pushed with the run's own, so the pull request has a base to go into.
    base_on_remote = bool(pr_of_base) or (bool(remote) and git.git(
        repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote['name']}/{target}", check=False).code == 0)
    return {
        "branch": branch, "repo": repo, "base": base, "chainBase": root or base, "inPlace": in_place,
        "workingPr": working_pr, "workingPush": working_push,
        "head": summary.get("head", ""), "prBaseOnRemote": base_on_remote,
        # Where a run started from this one works (QA, a product review, a follow-up): the checkout once merged.
        "continueIn": place["path"] if place else repo,
        # Why a run started from this one runs there, for the launch form; and where the work is, for the run page.
        "continueWhy": place["why"] if place else "",
        "location": work_location(place, branch) if place else {},
        "commits": summary.get("commits", 0), "files": summary.get("files", 0),
        "insertions": summary.get("insertions", 0), "deletions": summary.get("deletions", 0),
        "exists": exists, "merged": merged, "remote": remote, "pullRequest": ship, "lineage": lineage,
        # The pull requests still open for this work, for the run page's header: its own, and the line's working one.
        "openPrs": open_prs(ship, working_pr),
        # Where the branch can be merged, the repository's main branch first (the default choice): only branches that
        # do not have its work yet, and none at all once the main branch has it.
        "mergeTargets": targets,
        # What merging into each of them means, in a sentence, so the choice is not a guess between branch names.
        "mergeNotes": merge_notes(targets, base=base, root=root or base, working=str(working["branch"]) if working else "",
                                  lineage=lineage, default_branch=str((remote or {}).get("defaultBranch") or "")),
        "prBase": target,
        "actions": {
            "continue": finished and exists and wf.get("workflowName") in LIST_TYPES,
            "pullRequest": finished and has_work and not merged and bool((remote or {}).get("github"))
                           and str(ship.get("status") or "") not in ("RUNNING",) and not ship.get("url"),
            # The list decides: it holds only branches without this work (a run merged into the branch it started from
            # still offers the main branch).
            "merge": finished and exists and not in_place and bool(targets) and not own.get("url"),
        },
    }


MERGE_TARGETS_SHOWN = 30  # the main branch, the starting branch, then the other local branches, most recent first


_PR_STATES: dict[str, tuple[float, str]] = {}
PR_STATE_CACHE_S = 60  # how long a pull request's state is reused for the run page (a display cache, not a deadline)


def open_prs(ship: dict, working_pr: str) -> list[dict]:
    """The run's own pull request while it is open on GitHub, and the open pull request of the line it is part of."""
    import re as _re
    out = []
    for url, which in ((str((ship or {}).get("url") or ""), "run"), (working_pr, "line")):
        if not url or any(p["url"] == url for p in out):
            continue
        if which == "line" or pr_state(url) == "OPEN":   # the line's was found open by pr_state already
            m = _re.search(r"/pull/(\d+)", url)
            out.append({"url": url, "number": int(m.group(1)) if m else 0, "which": which,
                        "draft": bool((ship or {}).get("draft")) if which == "run" else False})
    return out


def pr_state(url: str) -> str:
    """A pull request's state on GitHub (OPEN, MERGED, CLOSED), reused for a minute; "" when it cannot be read, which
    counts as not open (the line's base is offered)."""
    import re as _re
    import time as _time
    seen = _PR_STATES.get(url)
    if seen and _time.time() - seen[0] < PR_STATE_CACHE_S:
        return seen[1]
    m = _re.search(r"github\.com/([^/]+/[^/]+)/pull/(\d+)", url or "")
    state = ""
    if m:
        try:
            from common import github
            state = str(github.pr_view(m.group(1), int(m.group(2))).get("state") or "").upper()
        except Exception:  # noqa: BLE001 - GitHub unreachable or not signed in: not known to be open
            state = ""
    _PR_STATES[url] = (_time.time(), state)
    return state


def sync_from_remote(repo: str, branch: str, remote: str, remote_branch: str, *, set_aside: bool = False) -> dict:
    """Bring into the local ``branch`` what its pull request's branch has on GitHub and the local one does not (pull
    requests merged into it there, a reviewer's commit), before more work is merged into it and it is pushed. Run
    R264's merge went into a local branch that GitHub had moved past (pull requests #4336 and #4337 were merged into
    it there): the push was refused, and the pull request never got the work. A conflict changes nothing and is said."""
    from common import git
    from common import github
    github.ensure_git_auth()
    if not git.git(repo, "ls-remote", "--heads", remote, remote_branch, check=False).stdout.strip():
        return {"took": 0}  # the remote has no such branch yet: nothing to take in
    git.git(repo, "fetch", "--quiet", remote, f"+refs/heads/{remote_branch}:refs/remotes/{remote}/{remote_branch}")
    theirs = f"refs/remotes/{remote}/{remote_branch}"
    ahead = int(git.git(repo, "rev-list", "--count", f"{branch}..{theirs}", check=False).stdout.strip() or 0)
    if not ahead:
        return {"took": 0}
    temp = f"cc-sync/{branch}"
    git.git(repo, "branch", "--force", temp, theirs)
    try:
        git.merge_branch(repo, temp, branch, set_aside=set_aside)
    finally:
        git.git(repo, "branch", "-D", temp, check=False)
    return {"took": ahead}


def merge_notes(targets: list[str], *, base: str, root: str, working: str, lineage: list[dict],
                default_branch: str = "") -> dict:
    """``{branch: what merging this run's work into it means}`` (pure). A follow-up's branch holds the earlier runs'
    work too, so into the line's base it brings the whole line; into an earlier run's own branch it only moves that
    branch. The page offered bare branch names, the first of them a stopped run's (2026-12-03)."""
    earlier = {str(s.get("branch")): s for s in lineage if s.get("branch")}
    said = {"TERMINATED": "stopped", "FAILED": "failed", "TIMED_OUT": "stopped", "COMPLETED": "finished"}
    out = {}
    for b in targets:
        if working and b == working:
            out[b] = "the open pull request of this line of work: merging here updates it"
        elif b in (base, root, default_branch) and b not in earlier:
            out[b] = ("where this line of work started: this brings in all of it"
                      + (f" ({len(lineage) + 1} runs)" if lineage else ""))
        elif b in earlier:
            s = earlier[b]
            out[b] = (f"the branch of an earlier run of this line ({said.get(str(s.get('status')), 'earlier')} "
                      f"{s.get('workflow') or 'run'}): this run already holds its work, so merging here only moves "
                      "that branch")
        else:
            out[b] = "another branch of this repository"
    return out


def merge_targets(repo: str, branch: str, first: list[str]) -> list[str]:
    """The branches ``branch`` can be merged into, in the order offered: the repository's main branch (the first of
    ``first`` that exists: its default, else the branch the first run of the chain started from), then the branch this
    run started from, then the other local branches by their last commit. A branch that already has this work is not
    offered, and once the main branch has it nothing is: the work is where it belongs (a follow-up's page offered only
    the branch it continued, and then master next to it whether or not master had the work)."""
    from common import git
    local = [b for b in _lines_of(git.git(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname:short)",
                                          "refs/heads", check=False).stdout) if b and b != branch]
    # The main branch counts work rebased into it (continuation_place); every other branch counts only its commits,
    # so a page with thirty local branches does not run a three-way merge for each.
    has = lambda b: git.git(repo, "merge-base", "--is-ancestor", branch, b, check=False).code == 0  # noqa: E731
    main = next((b for b in first if b and b in local), "")
    if main and git.holds_work_of(repo, branch, main):
        return []
    out: list[str] = []
    for b in [main, *[f for f in first if f], *local]:
        if b and b in local and b not in out and not has(b):
            out.append(b)
        if len(out) >= MERGE_TARGETS_SHOWN:
            break
    return out


def _follow_up(text: str, prior: dict, branch: str) -> str:
    title = _title(str(prior.get("workflowName") or ""), prior.get("input") or {})
    # A continuation of a continuation keeps one preamble: the previous one is dropped, not nested
    # ("Follow-up to (\"Follow-up to (\"Follow-up to ...", run R115).
    if text.strip().startswith("Follow-up to an earlier swarm run"):
        text = text.strip().split("\n\n", 1)[1] if "\n\n" in text.strip() else ""
    return (f"Follow-up to an earlier swarm run (\"{title}\"). Its delivered work is already in this "
            f"repository on branch {branch}: build on it, keep what works, and do not rebuild what exists.\n\n"
            f"{text.strip()}")


def _product_follow_up(text: str, prior: dict, branch: str, *, merged: bool) -> str:
    """The request of a product run that continues an earlier run: the team's own folder is its starting point, and it
    decides for itself what most needs improving. What the person wrote, if anything, is a focus, not a script."""
    title = _title(str(prior.get("workflowName") or ""), prior.get("input") or {})
    text = text.strip()
    if text.startswith("Continue the product work"):
        text = text.split("\n\n", 1)[1].strip() if "\n\n" in text else ""
    where = (f"Branch {branch} is merged here, so this checkout holds the product folder and whatever has been built "
             "from it since." if merged else f"This checkout is branch {branch}, the folder as that run left it.")
    return (f"Continue the product work of an earlier run (\"{title}\"). Its `product/` folder is here: the brief, the "
            f"bar, the experience, the roadmap and every decision with its reason. {where} Take the product further: "
            "decide for yourselves what most needs improving now (an assumption the evidence never settled, a journey "
            "that is weak or missing, friction in the experience, the next roadmap step's design, and, when something "
            "has been built, the product itself, used as its users would and judged against the bar), and do not "
            "reopen a settled decision without new evidence."
            + (f"\n\nWhat the person asked to focus on:\n{text}" if text and text != "Take this product further." else ""))


# Where a build request names the roadmap step it builds (product_build_request). A later build of the same product
# reads it back to know which step comes next (next_roadmap_step).
_ROADMAP_STEP = re.compile(r"roadmap \(`product/roadmap\.md`\) now:\s*## (\d+)\.\s*([^\n]*)")
# A build of every remaining step in one run ("Build steps 2 to 5 of its roadmap (...), all in this one run").
_ROADMAP_ALL = re.compile(r"Build steps (\d+) to (\d+) of its roadmap \(`product/roadmap\.md`\), all in this one run")


def _step_title(heading: str) -> str:
    """A roadmap step's title without the size the lead put after it ("Search contacts (medium)")."""
    return re.sub(r"\s*\((small|medium|large)\)\s*$", "", heading.strip())


def _step_words(request: str) -> str:
    """"step 6 Listening round: ..." for a request that builds a roadmap step (its heading may repeat "Step 6."), else
    ""."""
    step = _ROADMAP_STEP.search(request or "")
    if not step:
        return ""
    return f"step {step.group(1)} {_step_title(re.sub(r'^Step [0-9]+[.:]?', '', step.group(2).strip()))}"


def _roadmap_steps(run: str, *, opener=None, server_url: str | None = None) -> list[str]:
    """A product run's roadmap as it handed it over, one "## N. title (size)" section per step."""
    remote = worker_call("roadmap_steps", _domain_of(run), run=run)
    if remote is not NOT_REMOTE:
        return remote if isinstance(remote, list) else []
    from common import git, product
    h = _handoff(_get_run(run, tasks=True, opener=opener, server_url=server_url) or {})
    repo, branch = git.live_checkout(str(h.get("sourceRepoPath") or "")), str(h.get("branch") or "")
    roadmap = git.git(repo, "show", f"{branch}:{product.ROADMAP}", check=False).stdout if repo and branch else ""
    return [("## " + s).strip() for s in roadmap.split("\n## ")[1:]]


def product_build_request(run: str, *, step: int = 1, every: bool = False, opener=None,
                          server_url: str | None = None) -> str:
    """A build run's request from what a product run handed over: build one step of its roadmap (the first, unless a
    build of an earlier step came before it), to its bar and its mocks; or, ``every``, that step and every one after
    it in this one run. The product team decides what to build; the build team builds it (docs/PRODUCT.md)."""
    steps = _roadmap_steps(run, opener=opener, server_url=server_url)
    from common import product
    return product.build_request(steps, step, every)


def next_roadmap_step(run: str, chain: dict | None, *, opener=None, server_url: str | None = None) -> dict | None:
    """What a delivered build of a product's roadmap offers next: the step after the last one built on its way from the
    product run (through any QA runs and the fixes of their findings), with its build request. None when the run is no
    such build, or every step is built. The next step builds on this run's branch, so it holds every step before it."""
    path: list[dict] = []

    def walk(n: dict) -> bool:
        path.append(n)
        if n["current"] or any(walk(c) for c in n["children"]):
            return True
        path.pop()
        return False
    found = bool(chain) and walk(chain)
    if not found or path[-1]["workflow"] not in SWARM_TYPES or path[-1].get("status") != "COMPLETED":
        return None
    verdict = str(path[-1].get("verdict") or "").upper()
    if "DELIVERED" not in verdict or "INCOMPLETE" in verdict:
        return None
    at = max((i for i, n in enumerate(path) if n["workflow"] in PRODUCT_TYPES), default=-1)
    if at < 0:
        return None
    built = []
    for n in path[at + 1:]:
        if n["workflow"] not in SWARM_TYPES:
            continue
        text = str(_input_of(n["id"], opener=opener, server_url=server_url).get("description") or "")
        every, one = _ROADMAP_ALL.search(text), _ROADMAP_STEP.search(text)
        if every or one:
            built.append(int(every.group(2)) if every else int(one.group(1)))
    if not built:
        return None
    product_run = path[at]["id"]
    steps = _roadmap_steps(product_run, opener=opener, server_url=server_url)
    step = max(built) + 1
    if step > len(steps):
        return None
    title = _step_title(re.sub(r"^## \d+\.\s*", "", steps[step - 1].splitlines()[0]))
    return {"step": step, "of": len(steps), "title": title, "product": product_run,
            "request": product_build_request(product_run, step=step, opener=opener, server_url=server_url)}


# ── building every step of a roadmap, one after another ──────────────────────────────────────────────────────────
# A person who wants the whole roadmap built ticks "Build every remaining step" once instead of starting each step by
# hand: when a build started that way is delivered, the next step starts on its branch, the way "Build step N" does,
# marked the same way, until a step is not delivered or none is left. It runs here, beside the launch it reuses; a
# step that finished while the console was down is continued when it is back.
ALL_STEPS_POLL_S = 60.0  # how often finished builds are looked at (a polling interval)
ALL_STEPS_STOPPED = "all_steps_stopped"
_CARRIED = ("ceilingUsd", "maxRounds", "maxWidth", "specs", "design", "verifiers", "skills", "mobilePlatform")
_ADVANCING = threading.Lock()


def _launched(run: str) -> dict:
    from common import blackboard as bb
    out: dict = {}
    for f in bb.read_facts(run, kind=LAUNCHED_KIND):
        out.update(_coerce_map(f.get("data")))
    return out


def _all_steps_stopped(run: str) -> str:
    from common import blackboard as bb
    facts = bb.read_facts(run, kind=ALL_STEPS_STOPPED)
    return str(_coerce_map(facts[-1].get("data")).get("why") or "") if facts else ""


def advance_all_steps(*, opener=None, server_url: str | None = None) -> list[dict]:
    """Start the next roadmap step for every delivered build marked to build all steps that nothing continues yet.
    Returns what it started or why it stopped, one entry per run it acted on."""
    from common import blackboard as bb
    acted = []
    with _ADVANCING:
        status, found = _conductor("GET", f"/workflow/search?query=workflowType%20IN%20({','.join(SWARM_TYPES)})%20AND%20status%3D%22COMPLETED%22"
                                   "&size=50&sort=endTime:DESC", opener=opener, server_url=server_url)
        rows = found.get("results") or [] if status == 200 and isinstance(found, dict) else []
        for row in rows:
            run = str(row.get("workflowId") or "")
            launched = _launched(run) if run else {}
            if not launched.get("allSteps") or _all_steps_stopped(run):
                continue
            chain = chain_of(run, opener=opener, server_url=server_url)
            node = _find_node(chain, run) if chain else None
            if node and any(c["workflow"] in SWARM_TYPES for c in node["children"]):
                continue  # already continued
            wf = _get_run(run, tasks=False, opener=opener, server_url=server_url) or {}
            verdict = str(_coerce_map(wf.get("output")).get("verdict") or "").upper()
            nxt = next_roadmap_step(run, chain, opener=opener, server_url=server_url) if chain else None
            if "DELIVERED" not in verdict or "INCOMPLETE" in verdict:
                why = f"step not delivered ({verdict.lower() or 'no verdict'}): the chain stops here"
            elif not nxt:
                why = "every roadmap step is built"
            else:
                values = {k: v for k, v in _coerce_map(wf.get("input")).items() if k in _CARRIED and v not in (None, "")}
                values["description"] = nxt["request"]
                started = launch({"workflow": worker_domain.BUILD, "continueFrom": run,
                                  "values": values, "allSteps": True},
                                 author=str(launched.get("by") or "console"), opener=opener, server_url=server_url)
                if started.get("ok"):
                    acted.append({"run": run, "started": started["run"], "step": nxt["step"], "of": nxt["of"]})
                    continue
                why = f"step {nxt['step']} could not be started: {started.get('error')}"
            bb.post_fact(run, "console", ALL_STEPS_STOPPED, {"why": why})
            acted.append({"run": run, "stopped": why})
    return acted


def _find_node(chain: dict, run: str) -> dict | None:
    if chain.get("id") == run:
        return chain
    for c in chain.get("children") or []:
        got = _find_node(c, run)
        if got:
            return got
    return None


def _all_steps_loop() -> None:  # pragma: no cover - the console's background thread
    while True:
        try:
            for a in advance_all_steps():
                print(f"[swarm-console] all steps: {a}", flush=True)
        except Exception as e:  # noqa: BLE001 - one bad look is retried at the next; the console keeps serving
            print(f"[swarm-console] all steps: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(ALL_STEPS_POLL_S)


def continuation_repo(repo: str, branch: str, commit: str = "") -> tuple[str, bool]:
    """``(repoPath, merged)`` for a run that starts from a finished run's work. Once that work is merged into the
    checkout's current branch, the checkout is where the latest code is (that work and everything merged since): QA, a
    review, a deploy or a follow-up build starts there. A run's own branch, checked out apart, stopped at that run, so a
    QA run or a product review of a merged build tested code that master had long moved past. Only work not merged yet
    is checked out on its own (``git.continuation_checkout``). The run's commit decides when it is known: a merged
    branch may since have been deleted or moved."""
    from common import git
    target, merged = continuation_target(repo, branch, commit)
    return (target, True) if merged else (git.continuation_checkout(repo, branch), False)


def continuation_target(repo: str, branch: str, commit: str = "") -> tuple[str, bool]:
    """Where a run started from this work would run, without making anything: ``(the main checkout, True)`` once the
    work is merged into it, else ``(the checkout of its branch, False)`` (``continuation_place``)."""
    place = continuation_place(repo, branch, commit)
    return place["path"], place["merged"]


def continuation_place(repo: str, branch: str, commit: str = "") -> dict:
    """Where a run started from this work would run, and why, in a sentence the launch form shows: ``path``, ``merged``,
    ``mainCheckout``, ``mainBranch``, ``held`` (the worktree that has the branch checked out), ``head`` (the branch's
    commit) and ``why``. Asked of the MAIN checkout, whatever path the run recorded: a fix of a QA run records QA's
    continuation worktree as its repository, and the merge check asked of that worktree's HEAD (a qa/ branch) said "not
    merged" for build R025, merged into master long since, so its product review was started on the old branch.
    Work whose changes the main checkout has under other commits (a ``git pull --rebase``) is merged
    (``git.holds_work_of``). The form said only that a follow-up "runs in a checkout of the branch", and the dogfood
    chain face0196 → R305 → face0210 → face0226 went to worktrees with nothing saying why."""
    from common import git
    try:
        main = git.main_checkout(repo)
    except Exception:  # noqa: BLE001 - a folder git cannot read is not merged work: its branch is checked out
        return {"path": repo, "merged": False, "mainCheckout": "", "mainBranch": "", "held": "", "head": "",
                "why": f"{repo} is not a git checkout this console can read, so the run starts there."}
    current = git.git(main, "branch", "--show-current", check=False).stdout.strip()
    shown = current or "the main checkout's HEAD"
    head = git.git(main, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).stdout.strip()
    held = git.worktree_of(main, branch)
    place = {"mainCheckout": main, "mainBranch": current, "held": held, "head": head}
    # The branch first; the run's recorded commit only when it is another commit (the branch was deleted or moved).
    for ref in [r for r in (head and branch, commit if commit != head else "") if r]:
        how = git.holds_work_of(main, ref)
        if how:
            said = f"{branch} is in" if how == "ancestor" else f"the changes of {branch} are in"
            return {**place, "path": main, "merged": True,
                    "why": f"{said} {shown}" + (" under other commits (rebased)" if how == "rebased" else "")
                           + f", so the run starts in the main checkout, {main}."}
    path = held or git.continuation_path(main, branch)
    where = (f"where {branch} is checked out, {held}" if held else f"a new worktree of {branch}, {path}")
    return {**place, "path": path, "merged": False,
            "why": f"{branch} is not in {shown}, the main checkout's branch, so the run starts in {where}."}


def work_location(place: dict, branch: str) -> dict:
    """Where a run's work is, for its page, from its ``continuation_place``: the branch and its commit, the worktree
    that has it checked out (none: the ``git switch`` that checks it out in the main checkout), and whether the main
    checkout's branch has it. In the dogfood chain nothing said that the latest work was on face0226's branch, or that
    main lacked runs 2 to 4."""
    held, main = place.get("held") or "", place.get("mainCheckout") or ""
    return {"branch": branch, "commit": place.get("head") or "", "worktree": held, "mainCheckout": main,
            "mainBranch": place.get("mainBranch") or "", "inMain": bool(place.get("merged")),
            "switch": "" if held or not main else f"git switch {branch}"}


_STOPPED = ("FAILED", "TERMINATED", "TIMED_OUT")


def latest_work(run: str, chain: dict | None, result: dict | None, *, opener=None,
                server_url: str | None = None) -> dict | None:
    """For a run whose work a later run of its own kind carried on: the newest such run in its chain and where its work
    is (``work_location``). None for the newest run of its chain, or a run alone. Each follow-up of the dogfood chain
    was started with review findings read from main, which held only run 1's work.

    A later run carries the work on when its branch holds this run's commit (``git.holds_work_of``), however it was
    reached: a follow-up, or the fix build of a QA run or a product review (build → QA → fix). Following only build →
    build follow-ups never marked a build that QA tested and a fix build carried on. A run that failed or was stopped
    carries nothing on; a direct follow-up still running, with no branch yet, does. Runs are tried newest first, and
    the first that holds the work is the answer: one Conductor read and one git check per run tried, on the machine
    that has that run's repository (``carried_on``)."""
    node = _find_node(chain, run) if chain else None
    commit = str(((result or {}).get("location") or {}).get("commit") or (result or {}).get("head") or "")
    if not node or not commit:
        return None
    later: list[tuple[dict, bool]] = []   # each later run of this kind, and whether it is a direct follow-up

    def walk(n: dict, direct: bool) -> None:
        for c in n.get("children") or []:
            mine = c.get("workflow") == node["workflow"]
            follows = direct and mine and c.get("link") == "continue"
            if mine and str(c.get("status") or "") not in _STOPPED:
                later.append((c, follows))
            walk(c, follows)
    walk(node, True)
    for c, direct in sorted(later, key=lambda x: (_start_ms(x[0].get("startTime")), str(x[0].get("id"))), reverse=True):
        wf = _get_run(c["id"], tasks=False, opener=opener, server_url=server_url)
        if not wf:
            continue
        got = carried_on({**wf, "workflowId": c["id"]}, commit)
        if got.get("error"):
            # Not silent: a page with no "Superseded by" must say in the log which run it could not ask, and why.
            print(f"[swarm-console] latest work of {run}: could not check {c['id']}: {got['error']}",
                  file=sys.stderr, flush=True)
            continue
        if not got.get("holds") and not (direct and not got.get("branch")):
            continue
        return {"supersededBy": {"id": c["id"], "title": str(c.get("title") or ""), "status": str(c.get("status") or ""),
                                 "workflow": str(c.get("workflow") or ""), **_coerce_map(got.get("location"))}}
    return None


def carried_on(wf: dict, commit: str) -> dict:
    """Whether run ``wf``'s branch holds ``commit`` (``git.holds_work_of``), and where its work is (``work_location``):
    ``{"branch", "holds", "location"}``, or ``{"error"}``. Asked of the machine that has the run's repository
    (``worker_call``, as ``run_result`` is): a console on another machine has none of its branches, and asked there
    every later run read as not holding the work, so no page was marked superseded."""
    from common import git
    from common import worker_domain as _wd
    remote = worker_call("carried_on", _wd.of_run(wf), run=str(wf.get("workflowId") or ""), commit=commit)
    if remote is not NOT_REMOTE:
        return remote if isinstance(remote, dict) else {"error": f"unexpected answer from its worker: {remote!r}"}
    h = _handoff(wf)
    branch, repo = str(h.get("branch") or ""), git.live_checkout(str(h.get("sourceRepoPath") or ""))
    if not branch:
        return {"branch": "", "holds": False}
    if not repo or not os.path.isdir(repo):
        return {"error": f"its repository {repo or '(none recorded)'} is not on this machine"}
    try:
        place = continuation_place(repo, branch, str(h.get("commit") or ""))
        holds = bool(place["head"]) and bool(git.holds_work_of(place["mainCheckout"], commit, place["head"]))
    except Exception as e:  # noqa: BLE001 - said to the caller, which logs it
        return {"error": f"its branch {branch} could not be read: {type(e).__name__}: {e}"}
    return {"branch": branch, "holds": holds, "location": work_location(place, branch)}


def _start_ms(value) -> float:
    """A start time from Conductor (epoch milliseconds, or an ISO date in a search summary) as a number to sort by."""
    if isinstance(value, (int, float)) or str(value or "").isdigit():
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000
    except ValueError:
        return 0.0


def prepare_continuation(prior_run: str, values: dict, workflow: str, *, on_branch: bool = False, opener=None,
                         server_url: str | None = None) -> dict:
    """Point a launch at a finished run's work: the checkout once that work is merged (``continuation_repo``), else a
    checkout of its branch, becomes the new run's repository, and the request says what it builds on. Raises
    ValueError naming what is missing."""
    from common import git
    prior = _get_run(prior_run, tasks=True, opener=opener, server_url=server_url)
    if not prior:
        raise ValueError(f"Conductor does not know run {prior_run}.")
    if str(prior.get("status") or "") not in _TERMINAL:
        raise ValueError("That run is still working; continue it once it has finished.")
    if workflow == "chore":
        if (prior.get("workflowName") or prior.get("workflowType")) != "chore":
            raise ValueError("Choose a previous chore to follow up.")
        out = _coerce_map(prior.get("output"))
        repo = git.live_checkout(str(out.get("repoPath") or ""))
        head = str(out.get("head") or "")
        if not (repo and os.path.isdir(repo) and out.get("branch") and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", head)
                and git.git(repo, "cat-file", "-e", head + "^{commit}", check=False).code == 0):
            raise ValueError("The previous chore has no available result commit on its worker.")
        plan = _coerce_map(out.get("plan"))
        return {**values, "repoPath": repo, "link": "", "choreParent": {
            "branch": out["branch"], "head": head,
            "request": str(plan.get("description") or plan.get("command") or plan.get("title") or "")[:4000],
            "outcome": str(out.get("outcome") or ""), "summary": str(out.get("summary") or "")[:12000],
        }}
    h = _handoff(prior) or stopped_handoff(prior)
    branch, repo = str(h.get("branch") or ""), git.live_checkout(str(h.get("sourceRepoPath") or ""))
    if not branch or not repo:
        raise ValueError(f"Run {prior_run} reported no result branch to continue from.")
    values = dict(values)
    prior_kind = str(prior.get("workflowName") or prior.get("workflowType") or "")
    field = _TEXT_FIELD.get(workflow, "description")
    # Merged work starts from the checkout, which has it and everything since; work not merged yet, from its branch.
    # A retry of an unfinished run (``on_branch``) carries on its own branch, whatever is merged.
    values["repoPath"], merged = ((git.continuation_checkout(repo, branch), False) if on_branch
                                  else continuation_repo(repo, branch, str(h.get("commit") or "")))
    # Every continuation names the run it continues: its setup copies that run's installed dependencies and hands
    # each agent what changed since it and where it stopped (common/context_pack.py since_part). A build resumes
    # only a build (swarm_setup); a QA, product or review run only reads it.
    if workflow not in DEPLOY_TYPES:
        values["continueFrom"] = prior_run
    # Work published without the factory's own files (the console's Open pull request or Merge, or a run from a link)
    # kept them at its harness ref: the new run brings them back, so its spec, checks and repository memory carry on.
    if git.git(repo, "rev-parse", "--verify", "--quiet", git.harness_ref(prior_run), check=False).code == 0:
        values["restoreHarnessFrom"] = git.harness_ref(prior_run)
    if workflow in PRODUCT_TYPES:
        # A product run takes the earlier one further, from where the product now is.
        if str(values.get("review") or "").lower() in ("true", "1"):
            return values  # a product review judges the product where it now is: its request is the review
        values[field] = _product_follow_up(str(values.get(field) or ""), prior, branch, merged=merged)
        return values
    if workflow in QA_TYPES:
        return values  # QA tests that work where it now is: it builds nothing on it and resumes nothing
    if workflow in DEPLOY_TYPES:
        return values  # a deploy packages and ships that branch as it is
    if prior_kind in PRODUCT_TYPES:
        # A build of what a product team handed over: its branch holds `product/`; the
        # request says what to build. Nothing was built before it, so there is nothing to resume.
        return values
    if str(prior.get("workflowName") or prior.get("workflowType") or "") in DEPLOY_TYPES:
        # A build run started on a deploy that did not go out fixes what stopped it, on the deploy branch (its packaging).
        text = str(values.get(field) or "").strip() or str(_coerce_map(prior.get("output")).get("fixRequest") or "")
        if not text:
            raise ValueError("That deploy went out: there is nothing to fix.")
        values["repair"] = True
        values[field] = text
        for name, quick in (("specs", "none"), ("design", "none"), ("architects", "1"), ("verifiers", "0")):
            if str(values.get(name) or "auto").strip().lower() in ("", "auto"):
                values[name] = quick
        return values
    if str(prior.get("workflowName") or prior.get("workflowType") or "") in QA_TYPES:
        # A build run started on a QA run fixes what it found: its branch holds the tested code and QA's tests,
        # and the request is the report's defects (the person may have edited it). There is no build to resume.
        field = _TEXT_FIELD.get(workflow, "description")
        text = str(values.get(field) or "").strip() or fix_request(prior_run)["description"]
        if not text:
            raise ValueError("That QA run reported no finding to fix.")
        values["repair"] = True
        values.setdefault("browserTests", True)  # QA's tests show whether a fix is in, and many run in the browser
        values[field] = text
        # A fix run designs nothing: no spec, no design documents, no design team, unless the person set one.
        # Left to the lead, two fix runs each formed a three-architect team and wrote a TLA+ model first: 30 and
        # 38 minutes before the first fix (runs R243, R254).
        # Nor a gate of independent verifiers: QA's tests decide whether a fix is in, and the next QA run looks
        # for more. A fix run had all ten defects passing after 41 minutes and went on for another half hour
        # against the model and the verifiers it had given itself (run R243).
        for name, quick in (("specs", "none"), ("design", "none"), ("architects", "1"), ("verifiers", "0")):
            if str(values.get(name) or "auto").strip().lower() in ("", "auto"):
                values[name] = quick
        return values
    field = _TEXT_FIELD.get(workflow, "description")
    values[field] = _follow_up(str(values.get(field) or ""), prior, branch)
    # A follow-up builds on a design that exists: the lead reviews it once and updates what this request changes,
    # alone, in its plan. It forms a design team only when the person asks for one (Architects, under Advanced).
    if str(values.get("architects") or "auto").strip().lower() in ("", "auto"):
        values["architects"] = "1"
    # The run resumes where this one stopped (swarm_setup's `resume`), never from the beginning.
    values["continueFrom"] = prior_run
    return values


def fix_request(run: str, *, blackboard_dir: str | None = None) -> dict:
    """A QA run's findings as the request of a build run that fixes them (common/qa.fix_request)."""
    from common import qa
    report = qa_view(run, blackboard_dir=blackboard_dir)["report"]
    findings, defects = qa.fixable(report)
    return {"description": qa.fix_request(report, run), "defects": len(defects), "tests": len(findings)}


def _ship_text(wf: dict) -> tuple[str, str]:
    """A shipped run's title and one-paragraph summary: what it was asked, and its report's first paragraph."""
    title = _title(str(wf.get("workflowName") or ""), wf.get("input") or {})
    report = str((wf.get("output") or {}).get("report") or "").strip()
    return title, (report.split("\n\n")[0] if report else title)[:480]


def _leave_out_harness_files(run: str, wf: dict, result: dict, into: str) -> str:
    """The run's branch without the factory's own files (``.cc/``, ``.conductor-code/``), before the console pushes
    it for a pull request or merges it, as ``swarm_publish`` does for a run from a link (``git.leave_out_harness_files``):
    one commit on where the branch left ``into``, the full commit kept at ``refs/conductor/<run>/harness`` for a
    follow-up (``prepare_continuation`` passes it as ``restoreHarnessFrom``). The run's ``publishHarnessFiles`` keeps
    them. The console pushed and merged the branch as it was: run face0196's pull request carried its checks, design
    and repository memory. Returns the commit the branch now points at.

    Only a build's branch: a QA run's work is its tests under ``.cc/qa``,
    a product's its ``.cc/product``. Left out, their pull request or merge would carry nothing of the work, and only the
    build (``swarm``) has ``publishHarnessFiles`` to say otherwise."""
    from common import git
    repo, branch = result["repo"], result["branch"]
    head = git.git(repo, "rev-parse", f"refs/heads/{branch}").stdout.strip()
    kind = str(wf.get("workflowName") or wf.get("workflowType") or "")
    if kind not in SWARM_TYPES or str((wf.get("input") or {}).get("publishHarnessFiles") or "").strip().lower() in (
            "true", "1", "yes"):
        return head
    base = ""
    for ref in dict.fromkeys(r for r in (into, result.get("base")) if r):
        if git.git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{ref}", check=False).code == 0:
            base = git.git(repo, "merge-base", f"refs/heads/{ref}", head, check=False).stdout.strip()
            if base:
                break
    title, summary = _ship_text(wf)
    return git.leave_out_harness_files(repo, branch=branch, head=head, base=base, run_id=run,
                                       message=f"{title[:120]}\n\n{summary}")[0]


def ship_run(run: str, how: str, *, author: str, set_aside: bool = False, into: str = "", opener=None,
             server_url: str | None = None) -> dict:
    """Deliver a finished run's branch: ``pr`` starts ``ship_run`` (push + pull request); ``merge``
    merges it locally into the branch the work started from, only when that is safe. Uncommitted changes
    to files the run also changed stop a merge (``blockedBy`` names them) until ``set_aside`` is given."""
    remote = worker_call("ship_run", _domain_of(run), run=run, how=how, author=author, set_aside=set_aside, into=into)
    if remote is not NOT_REMOTE:
        return remote
    from common import git
    wf = _get_run(run, tasks=True, opener=opener, server_url=server_url)
    if not wf:
        return {"ok": False, "error": f"Conductor does not know run {run}."}
    result = run_result({**wf, "workflowId": run}, opener=opener, server_url=server_url)
    if not result or result.get("error"):
        return {"ok": False, "error": (result or {}).get("error") or "This run has no result branch."}
    if how == "merge":
        if not result["actions"].get("merge"):
            return {"ok": False, "error": "This run's branch has nothing left to merge."}
        target = (into or result["mergeTargets"][0]).strip()
        # A branch typed or pasted in: any local branch that does not have this work yet, listed or not.
        typed_ok = (target != result["branch"] and git.git(result["repo"], "show-ref", "--verify", "--quiet",
                    f"refs/heads/{target}", check=False).code == 0 and git.git(result["repo"], "merge-base",
                    "--is-ancestor", result["branch"], target, check=False).code != 0)
        if target not in result["mergeTargets"] and not typed_ok:
            return {"ok": False, "error": f"{target} is not a branch this work can be merged into (it has the work already, "
                                          "or it does not exist)."}
        before = git.git(result["repo"], "rev-parse", f"refs/heads/{result['branch']}").stdout.strip()
        try:
            _leave_out_harness_files(run, wf, result, target)
        except Exception as e:  # noqa: BLE001 - nothing was merged: say why
            return {"ok": False, "error": f"The factory's own files could not be left out of the merge: {e}"}

        def refused(out: dict) -> dict:
            """Nothing was merged: the branch goes back to the commit it had, so "nothing was changed" holds."""
            try:
                git.move_branch(result["repo"], result["branch"], before)
            except Exception as e:  # noqa: BLE001 - say it rather than hide it
                out = {**out, "error": f"{out['error']} The branch could not be put back on {before[:12]}: {e}"}
            return out
        to_pr = bool(result.get("workingPr")) and target == result["base"] and bool(result.get("workingPush"))
        remote_name = (result["remote"] or {}).get("name") or "origin"
        synced = {}
        if to_pr:
            try:
                synced = sync_from_remote(result["repo"], target, remote_name, result["workingPush"], set_aside=set_aside)
            except git.MergeBlocked as e:
                return refused({"ok": False, "error": str(e), "blockedBy": e.files})
            except Exception as e:  # noqa: BLE001 - nothing was merged: say why
                return refused({"ok": False, "error": f"{target} could not take in what its pull request has on GitHub: {e}"})
        try:
            merged = git.merge_branch(result["repo"], result["branch"], target, set_aside=set_aside)
        except git.MergeBlocked as e:
            return refused({"ok": False, "error": str(e), "blockedBy": e.files})
        except Exception as e:  # noqa: BLE001 - say exactly why, and change nothing
            return refused({"ok": False, "error": str(e)})
        if synced.get("took"):
            merged = {**merged, "tookFromGitHub": synced["took"]}
        # Merged into the working branch of an open pull request: pushed, so the pull request has the work (a local
        # merge alone left the pull request without it). A push GitHub refuses (its copy moved on) is said, not hidden.
        if result.get("workingPr") and target == result["base"]:
            try:
                if not result.get("workingPush"):
                    raise ValueError("the pull request's branch is in a fork, which cannot be pushed to from here.")
                from common import github
                github.ensure_git_auth()
                git.push(result["repo"], branch_name=target, remote=(result["remote"] or {}).get("name") or "origin",
                         destination_branch=result["workingPush"], set_upstream=False)
                merged = {**merged, "pushed": True, "pullRequest": result["workingPr"]}
            except Exception as e:  # noqa: BLE001 - the merge stands locally; say why the pull request has not got it
                merged = {**merged, "pushed": False, "pullRequest": result["workingPr"], "pushError": str(e)[:400]}
        return {"ok": True, "how": "merge", "author": author, **merged}
    if how != "pr":
        return {"ok": False, "error": f"unknown way to ship: {how!r}"}
    if not result["actions"].get("pullRequest"):
        return {"ok": False, "error": "A pull request needs a GitHub remote and unmerged work on the branch."}
    title, summary = _ship_text(wf)
    before = git.git(result["repo"], "rev-parse", f"refs/heads/{result['branch']}").stdout.strip()
    try:
        head = _leave_out_harness_files(run, wf, result, result["prBase"])
    except Exception as e:  # noqa: BLE001 - nothing was pushed: say why
        return {"ok": False, "error": f"The factory's own files could not be left out of the pull request: {e}"}
    body = {"name": "ship_run", "correlationId": SHIP_PREFIX + run, "input": {
        "repoPath": result["repo"], "branch": result["branch"], "head": head, "base": result["prBase"],
        # The branch the pull request goes into, pushed first when the remote does not have it (never the default).
        # Only a follow-up's own starting branch, never the chain's root or the default branch.
        "pushBase": "" if (result.get("prBaseOnRemote") or result["prBase"] in (result["chainBase"], result["base"] if
                           result["base"] == result["chainBase"] else "", (result["remote"] or {}).get("defaultBranch"))
                           ) else result["prBase"],
        "title": title, "summary": summary, "remote": (result["remote"] or {}).get("name") or "origin"}}
    from common import worker_domain
    body = worker_domain.start_body(body, worker_domain.of_run(wf))  # pushed from the machine that has the branch
    try:
        status, wid = _conductor("POST", "/workflow", body, opener=opener, server_url=server_url)
    except Exception as e:  # noqa: BLE001 - not started: the branch goes back below
        status, wid = 0, str(e)
    if status != 200 or not isinstance(wid, str) or not wid:
        detail = wid.get("message") or wid.get("error") if isinstance(wid, dict) else wid
        out = {"ok": False, "error": f"Conductor refused the start: {detail or status}"}
        # Nothing will push it: the branch goes back to the commit it had, harness files and all, as a refused merge's
        # does. Left rewritten, the run's branch had lost its spec and checks for a pull request never opened.
        if head != before:
            try:
                git.move_branch(result["repo"], result["branch"], before)
            except Exception as e:  # noqa: BLE001 - say it rather than hide it
                out["error"] += f" The branch could not be put back on {before[:12]}: {e}"
        return out
    _record_start(wid, author)
    return {"ok": True, "how": "pr", "run": wid, "author": author}


# ─────────────────────────────── settings: model policy and built-in prompts ────
# The user's model policy (in the factory database or the offline models.json) chooses the agent and model
# for every role of every run the console starts; the built-in prompts are listed read-only.
def _module(name: str):
    """A module of the console package (they use package-relative imports, so never import them bare)."""
    import importlib
    root = str(_HERE.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    return importlib.import_module(f"console.{name}")


def settings_view() -> dict:
    model_profiles, prompts = _module("model_profiles"), _module("prompts")
    try:
        from common.model_policy import BACKENDS, ROLES
    except Exception:  # noqa: BLE001
        BACKENDS, ROLES = {"claude", "codex"}, {"design", "plan", "code", "review", "judge", "scribe"}
    models = model_profiles.user_policy()
    data = models.get("data") or {}
    known = set((data.get("prices") or {})) | {r["model"] for r in model_profiles.role_rows(data) if r["model"]}
    known |= set(model_profiles.DEFAULT_MODEL_PROFILES["prices"])
    return {
        "models": models, "roles": sorted(ROLES), "backends": sorted(BACKENDS), "knownModels": sorted(known),
        "builtins": prompts.builtins(),
        # Which credential each backend runs with on this host (a login or a key); never a key's value.
        "auth": _backend_auth(),
        # The console's own Claude calls (ask, message routing, run titles): a key or an SDK sign-in, never
        # the workers' Claude Code login.
        "consoleClaude": console_claude(),
        # The WhatsApp channel: on or off and why, and when it last finished a poll (no deadline bounds
        # its calls, so this line is how a stalled one is seen). Never the token, never a phone number.
        "whatsapp": _module("whatsapp").status(),
        # Where the learnings are kept (files, or a Postgres database) and how many are read.
        "learnings": retrospective.store_info(),
        # How a new mobile app is built (MOBILE_FRAMEWORK in .env, docs/STACKS.md).
        "mobile": _mobile_setting(),
    }


def _mobile_setting() -> dict:
    try:
        from common import stacks
        return {"framework": stacks.mobile_framework(), "choices": list(stacks.MOBILE_FRAMEWORKS),
                "platform": stacks.mobile_platform(), "platforms": list(stacks.MOBILE_PLATFORMS)}
    except Exception as e:  # noqa: BLE001 - the settings page must render without the workers' module
        return {"framework": "", "detail": str(e)}


def console_claude() -> dict:
    """Whether the console's own Claude calls have a credential, and which (``backend_auth.claude_credential``)."""
    try:
        from common import backend_auth
    except ImportError as e:  # the page must render without the workers' module; anything else is a bug to see
        return {"ok": False, "source": "", "reason": str(e)}
    # Only what a person reads: ``profile`` is claude_client's constructor argument, not part of the page's contract.
    c = backend_auth.claude_credential()
    return {k: c[k] for k in ("ok", "source", "reason")}


def _backend_auth() -> list[dict]:
    try:
        from common import backend_auth
        return backend_auth.report()
    except Exception as e:  # noqa: BLE001 - the settings page must render without the workers' module
        return [{"backend": b, "mode": "unknown", "detail": str(e)} for b in ("claude", "codex", "antigravity")]


def save_models(payload: dict) -> dict:
    model_profiles = _module("model_profiles")
    try:
        saved = model_profiles.save_user_policy(payload.get("data"), expected_sha256=str(payload.get("sha256") or ""))
    except model_profiles.ProfileError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "models": saved}


# ─────────────────────────────── steering (write) ─────────────────────────────
def apply_steer(payload: dict, *, blackboard_dir: str | None = None, author: str = "human") -> dict:  # noqa: C901
    """Apply a human steering action from the console as an authored board write (§4.8). Humans are
    passive observers of the swarm — they watch, give feedback, and can terminate; nothing ever waits
    for their approval. Supported: ``message`` (plain language, routed for them), ``nudge`` (directive
    on an item), ``stop`` (blocking directive: interrupts the agent), ``reopen``, ``reprioritize``,
    ``lift`` / ``replace`` (a constraint), and ``terminate`` (the run)."""
    run = str(payload.get("run") or "").strip()
    action = str(payload.get("action") or "").strip()
    item = str(payload.get("item") or "").strip()
    text = str(payload.get("text") or "")
    if not run or not action:
        return {"ok": False, "error": "run and action are required"}
    extra: dict = {}
    if action == "message":
        # Plain-language steering: the human just says it; routing to item/team/action is worked out.
        import steer_message
        result = steer_message.send(run, text, author=author, blackboard_dir=blackboard_dir)
        return {**result, "action": action, "summary": steer_message.describe(result)}
    if action == "nudge":
        board_mod.nudge_item(run, item, text, author=author, blackboard_dir=blackboard_dir)
    elif action == "stop":
        # Blocking feedback (H11): the agent working the item is stopped at its next tool boundary and
        # the item is re-opened with this directive.
        board_mod.nudge_item(run, item, text or "stop", author=author, urgency="blocking",
                             blackboard_dir=blackboard_dir)
    elif action == "reopen":
        board_mod.reopen_item(run, item, author=author, blackboard_dir=blackboard_dir)
    elif action == "reprioritize":
        board_mod.reprioritize(run, item, float(payload.get("priority") or 0), author=author,
                               blackboard_dir=blackboard_dir)
    elif action == "lift":
        board_mod.lift_constraint(run, str(payload.get("directive") or ""), text, author=author,
                                  blackboard_dir=blackboard_dir)
    elif action == "replace":
        board_mod.replace_constraint(run, str(payload.get("directive") or ""), item, text, author=author,
                                     blackboard_dir=blackboard_dir)
    elif action == "terminate":
        extra = board_mod.terminate_run(run, text, author=author)
    elif action in ("run", "team"):
        # ONE board per run: a steer to everyone (`run`) or to one team (`team:<subsystem>`) is a
        # directive on the run board; every agent's running session takes it at its next step and the
        # next standup of every team carries it.
        from common import team_board
        if not text:
            return {"ok": False, "error": "write the note first"}
        target = "run" if action == "run" else f"team:{str(payload.get('team') or item or '').strip()}"
        board_mod._use_board_dir(blackboard_dir)
        team_board.post_directive(run, author, target, text,
                                  authority="human" if str(author).startswith("human") else "agent", sticky=True)
        extra = {"target": target}
    else:
        return {"ok": False, "error": f"unknown action {action!r}"}
    return {"ok": True, "action": action, "item": item, "author": author, **extra}


# ─────────────────────────────── request logic (pure) ─────────────────────────
def _json(status: int, obj) -> tuple[int, str, bytes]:
    return status, "application/json", json.dumps(obj, default=str).encode("utf-8")


def _guarded(handler, *args, **kwargs) -> tuple[int, str, bytes]:
    """A failing handler answers with the error as JSON instead of a dropped connection and a traceback
    the page never sees; the traceback goes to the server log."""
    try:
        return handler(*args, **kwargs)
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        return _json(500, {"error": f"{type(e).__name__}: {e}"})


def _actor(headers: dict | None) -> dict | None:
    auth = str((headers or {}).get("Authorization") or "")
    person = actors.resolve(auth[7:] if auth.lower().startswith('bearer ') else '') if auth else (headers or {}).get('session_actor')
    return {**person, 'role': actors.role(person['author'])} if person else None


def _launch_sources(payload):
    values = payload.get('values') or {}
    roadmap = payload.get('wholeRoadmap') or {}
    return [str(source).strip() for source in (payload.get('chainFrom'), payload.get('continueFrom'),
            values.get('continueFrom'), roadmap.get('product')) if source]


def files_body(run: str, *, path=None, dir=None, changed=None, diff=None) -> dict | None:
    """The Files tab's answer for a run, read where its repository is: its delivered commit (on its branch, merged into
    master, or only in the repository), else its branch, else its own checkout; live while running."""
    import run_files
    wf = _get_run(run, tasks=True)
    if not wf:
        return None
    loc = run_files.locate(wf, _handoff(wf))
    return (run_files.diff(loc, diff) if diff else run_files.changed_files(loc) if changed == "1"
            else run_files.read(loc, path) if path
            else run_files.listing(loc, dir or "", overview=dir is None))


def repo_state(folder: str) -> dict:
    """Is this folder a new project (the launch form offers a template and a UX theme) or existing code?"""
    from common import app_templates, ux_themes
    folder = os.path.abspath(os.path.expanduser(folder))
    return {"path": folder, "exists": os.path.isdir(folder), "hasCode": app_templates.has_code(folder),
            "template": str(app_templates.in_tree(folder).get("id") or ""),
            "theme": str(ux_themes.in_tree(folder).get("id") or "")}


def installed_skills(folder: str = "", link: str = "") -> dict:
    """What the launch form offers for skills: every skill this machine has (the folder's own too, when it is a
    repository here), and the skills by role suggested for the run's repository (common/skills.py SUGGESTED). A name
    no worker has stops the run at its setup; the form shows which names are installed so a person sees that before
    launching. A repository link typed in the folder field is the run's link, not a folder."""
    from common import skills as skills_mod
    if "://" in folder or folder.startswith("git@"):
        folder, link = "", link or folder
    folder = os.path.abspath(os.path.expanduser(folder)) if folder else ""
    folder = folder if folder and os.path.isdir(folder) else ""
    found = skills_mod.installed(folder or None)
    configured = skills_mod.compact(skills_mod.plan(None))
    return {"skills": found, "defaults": configured if isinstance(configured, dict) else {"*": configured},
            "suggested": skills_mod.suggested(folder, link, [s["name"] for s in found])}


def _wf_of(run: str) -> dict:
    return {**(_get_run(run, tasks=True) or {}), "workflowId": run}


# What a console may ask a run's worker to do (worker_call / run_op): each one the same function the console runs when
# the run is on its own machine. Nothing else is accepted.
OPS = {
    "files": lambda run, **q: files_body(run, **q),
    "repo_state": lambda folder: repo_state(folder),
    "installed_skills": lambda folder="", link="": installed_skills(folder, link),
    "run_result": lambda run: run_result(_wf_of(run)),
    "carried_on": lambda run, commit: carried_on(_wf_of(run), commit),
    "product_view": lambda run: product_view(run, _wf_of(run)),
    "review_checkout": lambda run: review_checkout(_wf_of(run)),
    "roadmap_steps": lambda run: _roadmap_steps(run),
    "repo_branches": lambda run: repo_branches(run),
    "compare_lines": lambda run, branch: compare_lines(run, branch),
    "merge_one_branch": lambda run, branch, set_aside=False: merge_one_branch(run, branch, set_aside=set_aside),
    "integrate_branch": lambda run, branch, author, keep="": integrate_branch(run, branch, author=author, keep=keep),
    "merge_all_branches": lambda run, author: merge_all_branches(run, author=author),
    "start_over": lambda run, author="": start_over(run, author=author),
    "ship_run": lambda run, how, author, set_aside=False, into="": ship_run(run, how, author=author,
                                                                            set_aside=set_aside, into=into),
    "launch": lambda payload, author, skill_defaults=None: launch(payload, author=author, skill_defaults=skill_defaults),
    "supervisor_test": lambda author: supervisor_test(author),
}


def _board_workflow(wid, *, opener=None, server_url=None):
    status, body = _conductor("GET", f"/workflow/{quote(wid, safe='')}?includeTasks=true",
                              opener=opener, server_url=server_url)
    return body if status == 200 and isinstance(body, dict) else {}


def _run_progress(run, workflow, blackboard_dir, *, opener=None, server_url=None):
    import live as live_mod
    import swarm_state
    from common import permissions

    def fetch(wid):
        return _board_workflow(wid, opener=opener, server_url=server_url)

    board_mod._use_board_dir(blackboard_dir)
    ceiling = (workflow.get("input") or {}).get("maxBudgetUsd" if workflow.get("workflowName") in REVIEW_TYPES else "ceilingUsd")
    board = board_json(run, ceiling_usd=permissions.ceiling(run, ceiling) or ceiling,
                       blackboard_dir=blackboard_dir, workflow=workflow, fetch=fetch)
    live = live_mod.collect({**workflow, "workflowId": run}, fetch) if workflow else {key: [] for key in ("sessions", "steps", "running", "roles")}
    snapshot = swarm_state.snapshot(run, blackboard_dir=blackboard_dir, wf=workflow, view=board, live=live)
    return board, live, snapshot


def _readonly_dashboard(run, workflow, blackboard_dir, *, member=False):
    import swarm_state

    def fields(record, names):
        return {key: record[key] for key in names.split() if key in record}

    board, live, snapshot = _run_progress(run, workflow, blackboard_dir)
    measuring = swarm_state.measuring(workflow) if workflow.get("workflowName", workflow.get("workflowType")) in SWARM_TYPES else {}
    handoff = (_handoff(workflow) or _setup_branches(workflow)) if member else {}
    return {
        "sourceLink": run_source_link(workflow),
        **({'sourceBranch': fields(handoff, 'branch originalBranch')} if handoff.get('branch') else {}),
        "board": {"rollup": fields(board["rollup"], "done total openExceptions"),
                  "rounds": board.get("rounds", []),
                  **({key: [fields(item, names) for item in board.get(key, [])] for key, names in (
                      ('exceptions', 'kind item detail'), ('constraints', 'text authority target'),
                      ('lessons', 'text kind confidence'))} if member else {}),
                  "items": [fields(item, "id state title deliverable attempt dependsOn acceptanceCriteria") for item in board["items"]]},
        "snapshot": {"phase": next((step["label"] for step in reversed(live["steps"]) if step["status"] == "running"), ""),
                     "spend": fields(snapshot["spend"], "usd ceilingUsd"),
                     "activeAgents": [fields(agent, "item role ts seconds secondsAgo toolCalls tokens costUsd") for agent in snapshot["activeAgents"]],
                     "recentEvents": [{**fields(event, "kind ts"), "summary": event["publicSummary"]}
                                      for event in snapshot["recentEvents"]]},
        "live": {"steps": [fields(step, "ref type label status startedAt endedAt seconds depth role item costUsd ciStatus checkName checkState checkAttempt previousCheckState previousCheckSeconds checkOutputAt") for step in live["steps"]],
                 "sessions": [fields(entry, "costUsd") for entry in live["sessions"]],
                 "roles": [fields(role, "role done running failed costUsd") for role in live["roles"]]},
        "checks": {**fields(measuring, "round running reused"),
                   "checks": [fields(check, "id status seconds") for check in measuring.get("checks", [])]},
    }


def readonly_runs(query: dict, blackboard_dir=None, *, member=False, single_page=False, project_runs=None):
    from urllib.parse import quote

    run = (query.get("run") or [""])[0]
    if run and not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", run):
        return _json(400, {"error": "Invalid run ID."})
    active = query.get("scope") == ["active"]
    kind_filter = (query.get("workflow") or [""])[0]
    if kind_filter and kind_filter not in LIST_TYPES:
        return _json(400, {"error": "Unknown factory workflow."})
    if kind_filter in SWARM_TYPES:
        kind_filter = ",".join(SWARM_TYPES)
    search = quote("workflowType IN (" + (kind_filter or ",".join(LIST_TYPES)) + ")" + (" AND status IN (RUNNING,PAUSED)" if active else ""))
    path = f"/workflow/{run}?includeTasks=true" if run else f"/workflow/search?size=80&sort=startTime:DESC&freeText=*&query={search}"
    offset = (query.get("offset") or ["0"])[0]
    if not re.fullmatch(r"[0-9]{1,9}", offset):
        return _json(400, {"error": "Invalid history offset."})
    if not run and (single_page or not active) and int(offset):
        path += f"&start={int(offset)}"
    status, body = _conductor("GET", path)
    if status == 404 and run:
        return _json(404, {"error": "Run not found."})
    if status != 200 or not isinstance(body, dict):
        return _json(503, {"error": "Run status is temporarily unavailable."})
    workflows = [body] if run else list(body.get("results") or [])
    while not single_page and not run and active and workflows and len(workflows) < (body.get("totalHits") or 0):
        status, body = _conductor("GET", path + f"&start={len(workflows)}")
        if status != 200 or not isinstance(body, dict):
            return _json(503, {"error": "Run status is temporarily unavailable."})
        if not body.get("results"):
            break
        workflows.extend(body["results"])
    rows = []
    dashboard = None
    for workflow in workflows:
        kind = workflow.get("workflowType") or workflow.get("workflowName")
        if kind not in (READ_TYPES if run else LIST_TYPES):
            continue
        row = {key: workflow.get(key) for key in ("status", "startTime", "endTime")}
        row.update(id=workflow.get("workflowId"), workflow=kind)
        repo = _coerce_map(workflow.get("input")).get("repoPath")
        if isinstance(repo, str) and repo:
            row["repoName"] = os.path.basename(repo.split("/.cc-worktrees/")[0].rstrip("/"))
        wid = str(row["id"] or "")
        row["title"] = _readonly_title(wid, kind)
        if run:
            dashboard = _readonly_dashboard(run, workflow, blackboard_dir, member=member)
            history = project_rows()
            dashboard["projectSpend"] = project_spend(workflow, history, project_runs=project_runs)
            if kind in CHAIN_TYPES and not workflow.get("parentWorkflowId"):
                dashboard["chain"] = chain_of(wid, readonly=True, rows=history or {})
            counts = {}
            for task in workflow.get("tasks") or []:
                state = task.get("status") or "UNKNOWN"
                counts[state] = counts.get(state, 0) + 1
            row["taskCounts"] = counts
        rows.append(row)
    if run and not rows:
        return _json(404, {"error": "Run not found."})
    page = {}
    if not run and (single_page or 'offset' in query and not active):
        following = int(offset) + len(workflows)
        page["nextOffset"] = following if workflows and following < (body.get("totalHits") or 0) else None
    return _json(200, {"items": rows, **page, **({"dashboard": {**dashboard, "run": rows[0]}} if dashboard is not None else {})})


def learning_directory(search: str, page: int) -> dict:
    """Search active learning-board records in the same newest-first order as the retrospective."""
    rows = []
    terms = search.casefold().split()
    for learning in retrospective.everything():
        roles = learning.get("roles") or []
        row = {field: learning.get(field) or "" for field in
               ("id", "text", "scope", "key", "framework", "origin", "evidence", "run", "ts")}
        row["roles"] = roles
        searchable = " ".join([row["text"], row["id"], row["scope"], row["key"], row["framework"],
                               row["origin"], row["evidence"], row["run"], *roles]).casefold()
        if all(term in searchable for term in terms):
            rows.append(row)
    size = 25
    pages = max(1, (len(rows) + size - 1) // size)
    page = min(max(1, page), pages)
    return {"items": rows[(page - 1) * size:page * size], "total": len(rows), "page": page, "pages": pages}


def handle_get(path: str, query: dict, blackboard_dir: str | None = None,
               headers: dict | None = None) -> tuple[int, str, bytes]:
    if (path in ('/api/settings', '/api/usage', '/api/supervisor', '/api/permissions/catalog') or
            (query.get('run') or [''])[0] == '_supervisor') and (_actor(headers) or {}).get('role') != 'ADMIN':
        return _json(403, {'error': 'Administrator access required.'})
    if path == '/api/usage':
        from common import usage
        try:
            rows = usage.daily(query.get('start', [None])[0], query.get('end', [None])[0])
        except ValueError as exc:
            return _json(400, {'error': str(exc)})
        return _json(200, {'rows': rows})
    if path == "/" or path == "/index.html":
        return 200, "text/html; charset=utf-8", (_HERE / "console.html").read_bytes()
    if path == "/api/workers":
        # Worker domains (docs/workers.md): whether runs are pinned, which workers are polling, and the signed-in
        # person's own worker (the launch form's default).
        from common import worker_domain
        me = _actor(headers)
        online = workers_online() if worker_domain.enabled() else []
        return _json(200, {"enabled": worker_domain.enabled(), "online": [name for name in online if policy.selectable(name)],
                           "mine": my_worker(me["author"]) if me else "",
                           # This console's own machine: a run's files open here only when it is the run's worker.
                           "here": worker_domain.local()})
    if path == "/api/supervisor":
        me = _actor(headers)
        return _json(200, supervisor_view(me["author"] if me else ""))
    if path == "/api/me/skills":
        me = _actor(headers)
        if not me:
            return _json(401, {"error": "Sign in to manage your skill defaults."})
        scope = query.get("workflow", ["*"])[0]
        try:
            return _json(200, {"defaults": _skill_settings(me["author"], scope),
                               "inherited": _skill_settings(me["author"], "*") if scope != "*" else {}})
        except ValueError as exc:
            return _json(400, {"error": str(exc)})
    if path == "/api/me/notifications":
        from common import supervisor as sv
        me = _actor(headers)
        if not me or not me["author"].startswith("human:"):
            return _json(403, {"error": "Sign in with a personal account to manage your run notifications."})
        return _json(200, {"notifications": sv.public(sv.preferences(me["author"])), "messages": sv.message_history(me["author"])})
    if path == "/api/runs":
        return 200, "application/json", json.dumps({"runs": _team_runs(blackboard_dir)}).encode("utf-8")
    if path == "/api/swarm-runs":
        # ?area=qa lists the QA runs, ?area=product the product runs, ?area=deploy the deploys; without it, the builds.
        area = (query.get("area") or [""])[0]
        qa_area = area in ("chore", "qa", "product", "deploy", "review")
        if not qa_area and area not in ("", "build"):
            return _json(404, {"error": "Unknown run area."})
        repository = (query.get("repository") or [""])[0]
        listed = list_swarm_runs(repository=repository, repositories=query.get("repositories") == ["1"],
                                 types=("chore",) if area == "chore" else QA_TYPES if area == "qa" else PRODUCT_TYPES if area == "product"
                                 else DEPLOY_TYPES if area == "deploy" else REVIEW_TYPES if area == "review"
                                 else SWARM_TYPES)
        if not listed["items"] and not qa_area and not repository:  # Never mix other repositories into a filtered list.
            listed["items"] = [{"id": r, "title": r, "status": "unknown", "workflow": ""}
                               for r in _team_runs(blackboard_dir)]
        return _json(200, listed)
    if path == "/api/run":
        run = (query.get("run") or [""])[0]
        if not run:
            return _json(400, {"error": "run required"})
        board_mod._use_board_dir(blackboard_dir)
        if not actors.can_change((_actor(headers) or {}).get('author', ''), run):
            status, kind, body = readonly_runs(query, blackboard_dir)
            if status != 200:
                return status, kind, body
            dashboard = json.loads(body)['dashboard']
            if _actor(headers):
                dashboard['run']['startedBy'] = actors.starter_display(run)
            return _json(200, {**dashboard, 'canEdit': False})
        view = run_view(run, blackboard_dir=blackboard_dir)
        if (_actor(headers) or {}).get('role') != 'ADMIN':
            view['workflowInput'] = {key: value for key, value in view.get('workflowInput', {}).items()
                                     if not key.startswith(('modelPolicy', 'promptTemplate'))}
        return _json(200, {**view, 'canEdit': True})
    if path == "/api/branches":
        run = (query.get("run") or [""])[0]
        if not run:
            return _json(400, {"error": "run required"})
        result = repo_branches(run)
        if result.get('ok'):
            board_mod._use_board_dir(blackboard_dir)
            author = (_actor(headers) or {}).get('author', '')
            editable = actors.can_change(author, run)
            result = {**result, 'branches': [dict(row, canMerge=editable and actors.can_change(
                author, (row.get('run') or {}).get('id'))) for row in result['branches']]}
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/branches/compare":
        run, branch = (query.get("run") or [""])[0], (query.get("branch") or [""])[0]
        if not run or not branch:
            return _json(400, {"error": "run and branch are required"})
        result = compare_lines(run, branch)
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/deploy/services":
        return _json(200, deploy_services(blackboard_dir=blackboard_dir))
    if path == "/api/deploy/releases":
        run = (query.get("run") or [""])[0]
        if not run:
            return _json(400, {"error": "run required"})
        result = deploy_releases(run)
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/qa/fix-request":
        run = (query.get("run") or [""])[0]
        if not run:
            return _json(400, {"error": "run required"})
        return _json(200, fix_request(run, blackboard_dir=blackboard_dir))
    if path == "/api/qa/export":
        # A QA report's defects or failing tests as CSV, for sharing outside the console.
        run, what = (query.get("run") or [""])[0], (query.get("what") or ["defects"])[0]
        if not run or what not in ("defects", "findings"):
            return _json(400, {"error": "run and what=defects|findings required"})
        from common import qa
        return 200, "text/csv; charset=utf-8", qa.export_csv(qa_view(run, blackboard_dir=blackboard_dir)["report"], what).encode("utf-8")
    if path == "/api/launchers":
        return _json(200, {"launchers": launchers()})
    if path == "/api/learnings":
        if query.get("view") == ["library"]:
            try:
                page = int(query.get("page", ["1"])[0])
            except ValueError:
                return _json(400, {"error": "Page must be a number."})
            return _json(200, learning_directory(query.get("q", [""])[0], page))
        return _json(200, board_json(retrospective.LEARNINGS_RUN, blackboard_dir=blackboard_dir))
    if path == "/api/settings":
        return _json(200, settings_view())
    if path == "/api/whoami":
        actor = actors.account_view(_actor(headers))
        return _json(200 if actor else 401, actor or {"error": "unknown token"})
    if path == "/api/board":
        run = (query.get("run") or [""])[0]
        if not run:
            return 400, "application/json", b'{"error":"run required"}'
        ceiling = query.get("ceiling", [None])[0]
        view = board_json(run, ceiling_usd=float(ceiling) if ceiling else None, blackboard_dir=blackboard_dir,
                          workflow=_board_workflow(run), fetch=_board_workflow)
        return 200, "application/json", json.dumps(view, default=str).encode("utf-8")
    if path == "/api/permissions/catalog":
        board_mod._use_board_dir(blackboard_dir)
        return _json(200, permission_catalog())
    if path == "/api/permissions":
        # Pending permission requests: one run's (?run=) with its decisions, or every running swarm's.
        run = (query.get("run") or [""])[0]
        body = (permission_view(run, blackboard_dir=blackboard_dir) if run
                else {"pending": permissions_waiting(blackboard_dir=blackboard_dir)})
        return 200, "application/json", json.dumps(body, default=str).encode("utf-8")
    if path == "/api/state":
        # State on demand for UIs, API clients and other agents (structured, no LLM).
        run = (query.get("run") or [""])[0]
        if not run:
            return 400, "application/json", b'{"error":"run required"}'
        import swarm_state
        return 200, "application/json", json.dumps(swarm_state.snapshot(run, blackboard_dir=blackboard_dir),
                                                   default=str).encode("utf-8")
    if path == "/api/discussion":
        # The ONE board of the run: lessons, questions, decisions, steers and exceptions from the program
        # and every team, oldest first.
        run = (query.get("run") or [""])[0]
        if not run:
            return 400, "application/json", b'{"error":"run required"}'
        board_mod._use_board_dir(blackboard_dir)
        from common import blackboard as bb
        runs = [(run, "")] + [(str((f.get("data") or {}).get("childRun")), str((f.get("data") or {}).get("subsystem") or ""))
                              for f in bb.read_facts(run, kind="child") if (f.get("data") or {}).get("childRun")]
        rows = []
        for rid, team in runs:
            for kind in ("directive", "lesson", "decision", "decision_request", "exception"):
                for f in bb.read_facts(rid, kind=kind)[-80:]:
                    d = f.get("data") or {}
                    if d.get("op") in ("lift", "exempt"):
                        continue
                    text = d.get("text") or d.get("question") or d.get("decision") or d.get("mechanism") or ""
                    if kind == "decision":
                        text = f"DECISION: {d.get('decision')}" + (f" — {d.get('rationale')}" if d.get("rationale") else "")
                    rows.append({"ts": f.get("ts"), "kind": kind, "by": d.get("by") or f.get("author"), "team": team,
                                 "target": d.get("target") or "", "text": str(text)[:800]})
        rows.sort(key=lambda r: r["ts"] or 0)
        label = cache(actors.sender_label)
        posts = [{**row, "byLabel": label(row["by"] or "")} for row in rows[-200:]]
        return _json(200, {"run": run, "posts": posts})
    if path == "/api/theme-preview":
        # A UX theme's preview (ux-themes/<id>/preview/<mode>.png), for the launch form's theme chooser.
        from common import ux_themes
        tid, mode = (query.get("id") or [""])[0], (query.get("mode") or ["light"])[0]
        theme = ux_themes.catalog().get(tid)
        if not theme or mode not in ("light", "dark", "site-light", "site-dark"):
            return 404, "application/json", b'{"error":"no such theme preview"}'
        try:
            with open(os.path.join(theme["_dir"], "preview", f"{mode}.png"), "rb") as fh:
                return 200, "image/png", fh.read()
        except OSError:
            return 404, "application/json", b'{"error":"this theme has no preview yet: run scripts/build_ux_themes.py"}'
    if path == "/api/repo-state":
        # Is this folder a new project (the launch form offers a template and a UX theme) or existing code (it shows
        # neither: a template belongs to a new project only, and nothing is changed in existing code)?
        folder = (query.get("path") or [""])[0].strip()
        if not folder or os.path.abspath(os.path.expanduser(folder)) == os.sep:
            return _json(400, {"error": "give a folder"})
        # The folder is on the worker the run will go to (the launch form says which).
        remote = worker_call("repo_state", (query.get("worker") or [""])[0].strip(), folder=folder)
        return _json(200, repo_state(folder) if remote is NOT_REMOTE else remote)
    if path == "/api/skills":
        # The skills the launch form offers, from the worker the run will go to: skills live on workers' machines.
        folder = (query.get("path") or [""])[0].strip()
        link = (query.get("link") or [""])[0].strip()
        remote = worker_call("installed_skills", (query.get("worker") or [""])[0].strip(), folder=folder, link=link)
        return _json(200, installed_skills(folder, link) if remote is NOT_REMOTE else remote)
    if path.startswith("/api/theme-file/"):
        # A theme's own files, so its page blueprints open in the browser as built: /api/theme-file/<id>/pages/index.html
        # (the pages link ../web/tokens.css and ../web/components.css, which resolve under the same prefix).
        from common import ux_themes
        tid, _, rel = path[len("/api/theme-file/"):].partition("/")
        theme = ux_themes.catalog().get(tid)
        root = os.path.realpath(theme["_dir"]) if theme else ""
        full = os.path.realpath(os.path.join(root, rel)) if theme and rel else ""
        types = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png", ".md": "text/plain; charset=utf-8"}
        kind = types.get(os.path.splitext(full)[1])
        if not full or not full.startswith(root + os.sep) or not kind or not os.path.isfile(full):
            return 404, "application/json", b'{"error":"no such theme file"}'
        with open(full, "rb") as fh:
            return 200, kind, fh.read()
    if path == "/api/files":
        run = (query.get("run") or [""])[0]
        if not run:
            return 400, "application/json", b'{"error":"run required"}'
        args = {k: (query.get(k) or [None])[0] for k in ("path", "dir", "changed", "diff")}
        remote = worker_call("files", _domain_of(run), run=run, **args)
        body = files_body(run, **args) if remote is NOT_REMOTE else remote
        if body is None:
            return 404, "application/json", b'{"error":"Conductor does not know this run"}'
        return 200, "application/json", json.dumps(body, default=str).encode("utf-8")
    if path == "/api/trace":
        run = (query.get("run") or [""])[0]
        item = (query.get("item") or [""])[0]
        if not run or not item:
            return 400, "application/json", b'{"error":"run and item required"}'
        board_mod._use_board_dir(blackboard_dir)
        import board_trace as trace_mod
        return 200, "application/json", json.dumps(
            {"run": run, "item": item, "timeline": trace_mod.item_timeline(run, item),
             # The files this item's task created, updated and deleted.
             "files": _item_files(run, item)}, default=str).encode("utf-8")
    return 404, "application/json", b'{"error":"not found"}'


def _item_files(run: str, item: str) -> dict:
    """``board_trace.item_files`` for one item. A run from before sessions recorded their own changes is read
    with the run's whole diff beside it, which needs Conductor and the repository; when either is not there
    the agent's own list is shown as it is."""
    import board_trace as trace_mod
    found = trace_mod.item_files(run, item)
    if found["source"] == "sessions" or not found["files"]:
        return found
    try:
        import run_files
        wf = _get_run(run, tasks=True)
        changes = run_files._changed(run_files.locate(wf, _handoff(wf))) if wf else {}
    except Exception:  # noqa: BLE001 - the list still shows; only what the run did to each file is unknown
        changes = {}
    return trace_mod.item_files(run, item, changes) if changes else found


def handle_post(path: str, body: bytes, blackboard_dir: str | None = None,
                headers: dict | None = None) -> tuple[int, str, bytes]:
    if path not in ("/api/steer", "/api/ask", "/api/launch", "/api/retry", "/api/start-over", "/api/ship", "/api/qa/finish", "/api/ci/continue", "/api/budget/add",
                    "/api/models", "/api/prompts", "/api/permissions/decide", "/api/permissions/rule", "/api/open", "/api/deploy/open", "/api/deploy/rollback",
                    "/api/deploy/teardown", "/api/deploy/access", "/api/branches/merge", "/api/branches/integrate", "/api/me/worker", "/api/me/skills",
                    "/api/supervisor", "/api/supervisor/run", "/api/supervisor/test", "/api/me/notifications", "/api/me/notifications/test",
                    "/api/branches/merge-all", "/api/review/decide"):
        return 404, "application/json", b'{"error":"not found"}'
    # Every steering write is authenticated (H16, §7 #7): the bearer token must belong to a registered
    # actor, and the board write is authored as that actor — never as a caller-supplied name.
    actor = _actor(headers)
    if actor is None:
        return 401, "application/json", b'{"error":"steering requires a registered actor token (Authorization: Bearer <token>)"}'
    try:
        payload = json.loads(body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return 400, "application/json", b'{"error":"invalid json"}'
    if not isinstance(payload, dict) or any(not isinstance(payload.get(k, {}), dict) for k in ('values', 'wholeRoadmap')):
        return _json(400, {'error': 'Expected a JSON object.'})
    board_mod._use_board_dir(blackboard_dir)
    if actor['role'] != 'ADMIN':
        if path.startswith('/api/supervisor') or path in ('/api/models','/api/prompts','/api/branches/merge-all','/api/permissions/rule'):
            return _json(403, {'error': 'Administrator access required.'})
        if path == '/api/launch':
            sources = _launch_sources(payload)
            if (payload.get('values') or {}).get('mergeBranch'):
                return _json(403, {'error': 'Merge run branches through the branch ownership check.'})
        elif path in ('/api/me/notifications', '/api/me/notifications/test', '/api/me/worker', '/api/me/skills'):
            sources = []
        else:
            sources = [str(payload.get('run') or '')]
        if any(not actors.can_change(actor['author'], source) for source in sources):
            return _json(403, {'error': 'Only the person who started this run or an administrator may change it.'})
        if payload.get('setAside') or (path == '/api/permissions/decide' and payload.get('scope', 'run') != 'run'):
            return _json(403, {'error': 'Repository-wide changes require an administrator.'})
        if path in ('/api/branches/merge','/api/branches/integrate'):
            branch = next((row for row in repo_branches(sources[0]).get('branches', []) if row['branch'] == payload.get('branch')), {})
            if not actors.can_change(actor['author'], (branch.get('run') or {}).get('id')):
                return _json(403, {'error': 'You do not own this branch.'})
    if path == '/api/prompts':
        from common.templating import save_default
        try:
            save_default(payload.get('key'), payload.get('body'))
        except ValueError as exc:
            return _json(400, {'error': str(exc)})
        return _json(200, {'ok': True})
    if path == "/api/permissions/rule":
        from common import permissions
        try:
            rule = permissions.set_rule(payload.get("kind"), payload.get("target"), payload.get("decision"),
                                        by=actor["author"])
        except ValueError as exc:
            return _json(400, {"error": str(exc)})
        return _json(200, {"rule": rule})
    if path == "/api/permissions/decide":
        # The approver is whoever holds the token: a person (human:<email>) or an agent (agent:<name>).
        result = decide_permission(payload, author=actor["author"], blackboard_dir=blackboard_dir)
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/open":
        # A file (or folder) of a run opened on this machine, in the app the system picks for it (run_files).
        run, want = str(payload.get("run") or "").strip(), str(payload.get("path") or "")
        if not run:
            return _json(400, {"error": "run required"})
        import run_files
        wf = _get_run(run, tasks=True)
        if not wf:
            return _json(404, {"error": "Conductor does not know this run"})
        from common import worker_domain
        there = worker_domain.of_run(wf)
        if worker_domain.enabled() and there and there != worker_domain.name():
            # Opening starts an app on this machine; the run's files are on its worker's machine.
            return _json(409, {"ok": False, "error": f"This run's files are on the worker {there}: open them there."})
        if str(wf.get("workflowName") or "") in REVIEW_TYPES:
            # A review has no branch of its own: what opens is its checkout, or a file in it.
            folder, rel = review_checkout(wf), want.strip().lstrip("/")
            if not folder["exists"]:
                return _json(400, {"error": f"The review's checkout {folder['path'] or ''} is no longer on this machine."})
            target_path = os.path.realpath(os.path.join(folder["path"], rel))
            if not (target_path == os.path.realpath(folder["path"])
                    or target_path.startswith(os.path.realpath(folder["path"]) + os.sep)) or not os.path.exists(target_path):
                return _json(400, {"error": f"{rel} is not in the review's checkout"})
            return _json(200, {"path": target_path, "copy": False, **run_files.open_on_this_machine(target_path)})
        target = run_files.open_target(run, wf, run_files.locate(wf, _handoff(wf)), want)
        if target.get("error"):
            return _json(400, target)
        return _json(200, {**target, **run_files.open_on_this_machine(target["path"])})
    if path.startswith("/api/branches/"):
        # A repository's unmerged run branches: merge a clean one, start an integration run for one that conflicts, or
        # bring them all in.
        run, branch = str(payload.get("run") or "").strip(), str(payload.get("branch") or "").strip()
        if not run or (path != "/api/branches/merge-all" and not branch):
            return _json(400, {"error": "run and branch are required"})
        result = (merge_one_branch(run, branch, set_aside=bool(payload.get("setAside"))) if path == "/api/branches/merge"
                  else integrate_branch(run, branch, author=actor["author"], keep=str(payload.get("keep") or ""))
                  if path == "/api/branches/integrate"
                  else merge_all_branches(run, author=actor["author"]))
        return _json(200 if result.get("ok") else 400, result)
    if path.startswith("/api/deploy/"):
        # A deployed service (docs/DEPLOY.md): opened through the local proxy, rolled back, or torn down.
        run = str(payload.get("run") or "").strip()
        if not run:
            return _json(400, {"error": "run required"})
        result = (deploy_open(run) if path == "/api/deploy/open" else
                  deploy_access(run, bool(payload.get("public")), author=actor["author"], blackboard_dir=blackboard_dir)
                  if path == "/api/deploy/access" else
                  deploy_rollback(run, str(payload.get("to") or ""), author=actor["author"], blackboard_dir=blackboard_dir)
                  if path == "/api/deploy/rollback" else deploy_teardown(run, payload, author=actor["author"], blackboard_dir=blackboard_dir))
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/review/decide":
        # A person's decision on a pull request review: post it (approve or request changes), ask the reviewer more, or
        # post nothing (docs/REVIEW.md).
        run = str(payload.get("run") or "").strip()
        if not run:
            return _json(400, {"error": "run required"})
        result = review_decide(run, payload, author=actor["author"])
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/supervisor":
        result = save_supervisor(payload, actor["author"])
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/me/notifications":
        from common import supervisor as sv
        result = sv.save_preferences(payload, actor["author"])
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/supervisor/run":
        result = run_supervisor_now(actor["author"])
        return _json(200 if result.get("ok") else 400, result)
    if path in ('/api/me/notifications/test', '/api/supervisor/test'):
        result = supervisor_test(actor["author"])
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/me/skills":
        try:
            _save_skill_settings(actor["author"], payload.get("workflow", "*"), payload.get("defaults"))
        except ValueError as exc:
            return _json(400, {"error": str(exc)})
        return _json(200, {"ok": True})
    if path == "/api/me/worker":
        result = set_my_worker(actor["author"], str(payload.get("worker") or ""))
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/launch":
        result = launch(payload, author=actor["author"])
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/qa/finish":
        # A running QA run finishes with the round it is in: it still reports, hands its branch back and has its
        # retrospective. Nothing is stopped: the round's own stop rule reads this (swarm/qa.py).
        run = str(payload.get("run") or "").strip()
        if not run:
            return _json(400, {"error": "run required"})
        from common import blackboard as bb
        board_mod._use_board_dir(blackboard_dir)
        bb.post_fact(run, actor["author"], "qa_finish", {"by": actor["author"]})
        return _json(200, {"ok": True, "run": run, "author": actor["author"]})
    if path == "/api/budget/add":
        # Money added to a running run before it runs out (common/permissions.py add_budget): a run waiting on a budget
        # request carries on with it; otherwise its next step reads the higher ceiling.
        run = str(payload.get("run") or "").strip()
        if not run:
            return _json(400, {"error": "run required"})
        from common import permissions
        board_mod._use_board_dir(blackboard_dir)
        try:
            d = permissions.add_budget(run, payload.get("usd"), by=actor["author"], note=str(payload.get("note") or ""))
        except (ValueError, KeyError) as e:
            return _json(400, {"error": str(e)})
        return _json(200, {"ok": True, "run": run, "decision": d})
    if path == "/api/ci/continue":
        # A build waiting on the repository's CI stops waiting: the checks that have finished decide, now (a failed one
        # is still a follow-up run). Nothing is stopped: the CI step reads this at its next look (swarm/link.py).
        run = str(payload.get("run") or "").strip()
        if not run:
            return _json(400, {"error": "run required"})
        from common import blackboard as bb
        board_mod._use_board_dir(blackboard_dir)
        bb.post_fact(run, actor["author"], "ci_continue", {"by": actor["author"]})
        return _json(200, {"ok": True, "run": run, "author": actor["author"]})
    if path in ("/api/retry", "/api/start-over"):
        run = str(payload.get("run") or "").strip()
        if not run:
            return _json(400, {"error": "run required"})
        result = (retry_run(run, author=actor["author"]) if path == "/api/retry"
                  else start_over(run, author=actor["author"]))
        return _json(200 if result.get("ok") else 400, {**result, "author": actor["author"]})
    if path == "/api/models":
        result = save_models(payload)
        return _json(200 if result.get("ok") else 400, {**result, "author": actor["author"]})
    if path == "/api/ship":
        run, how = str(payload.get("run") or "").strip(), str(payload.get("how") or "").strip()
        if not run or not how:
            return _json(400, {"error": "run and how are required"})
        result = ship_run(run, how, author=actor["author"], set_aside=bool(payload.get("setAside")),
                          into=str(payload.get("into") or ""))
        return _json(200 if result.get("ok") else 400, result)
    if path == "/api/ask":
        # A plain-language question about the current state, answered from the live snapshot.
        run, question = str(payload.get("run") or "").strip(), str(payload.get("question") or "").strip()
        if not run or not question:
            return 400, "application/json", b'{"error":"run and question are required"}'
        import swarm_state
        result = swarm_state.ask(run, question, blackboard_dir=blackboard_dir)
        # 503: the console has no Claude credential and called nothing; 502: the model call itself failed.
        status = 200 if result.get("ok") else 503 if result.get("unavailable") else 502
        return status, "application/json", json.dumps(result).encode("utf-8")
    result = apply_steer(payload, blackboard_dir=blackboard_dir, author=actor["author"])
    return (200 if result.get("ok") else 400), "application/json", json.dumps(result).encode("utf-8")


# ─────────────────────────────── HTTP transport ───────────────────────────────
def make_handler(blackboard_dir: str | None = None, identity=None, extensions=None):
    from console.identity import LocalOperator
    if identity is None:
        identity = LocalOperator()
    local = isinstance(identity, LocalOperator)
    class ConsoleHandler(BaseHTTPRequestHandler):
        def _send(self, status: int, ctype: str, body: bytes, extra=()) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            # Never serve a stale page or answer: after the console restarts with a new page, a cached copy
            # kept showing the old Files tab until a hard reload.
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            if urlparse(self.path).path.startswith("/api/theme-file/"):
                self.send_header("Content-Security-Policy", "sandbox; script-src 'none'; object-src 'none'; form-action 'none'")
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _request(self, method):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query, keep_blank_values=True)
            headers = {}
            origin = identity.origin_for(self.headers, self.server.server_port)
            if not origin or (local and self.client_address[0] != "127.0.0.1"):
                return self._send(*_json(403, {"error": "Invalid console host or origin."}))
            if path == "/a2a" or path.startswith("/a2a/"):
                from console import a2a_agents as a2a
                if method == "GET":
                    status, data = a2a.discover(origin, path, _conductor)
                    return self._send(*_json(status, data))
                agent = path.removeprefix("/a2a/")
                if agent not in a2a.AGENTS:
                    return self._send(*_json(404, {"error": "Unknown agent."}))
                actor = identity.a2a_actor(self.headers.get("Authorization", ""))
                if not actor:
                    return self._send(*_json(401, {"error": "An A2A token is required."}),
                                      [("WWW-Authenticate", "Bearer")])
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = -1
                if not 0 < length <= 1024 * 1024:
                    return self._send(*_json(413 if length > 0 else 400, {"error": "Invalid request length."}))
                def post(route, payload):
                    status, _, body = handle_post(route, json.dumps(payload).encode(), blackboard_dir,
                                                  headers={"session_actor": actor})
                    return status, json.loads(body)
                result = a2a.rpc(agent, self.rfile.read(length), actor["author"], origin, post, _conductor)
                from common.turn_history import URI
                active = URI in result.get("result", {}).get("metadata", {})
                return self._send(*_json(200, result), [("X-A2A-Extensions", URI)] if active else [])
            if method == "GET" and path == "/description-images.js":
                return self._send(200, "text/javascript", (_HERE / "description-images.js").read_bytes())
            if extensions:
                response = extensions.before_session(method, path, query, self.headers, blackboard_dir)
                if response is not None:
                    return self._send(*response)
            if method == "GET" and path in ("/", "/index.html"):
                page = (_HERE / "console.html").read_text(encoding="utf-8")
                if extensions:
                    page = extensions.page(page)
                return self._send(200, "text/html; charset=utf-8", page.encode())
            subject, headers["session_actor"] = identity.session(self.headers)
            actor = _actor(headers)
            if method == "GET" and path == "/api/auth":
                return self._send(*_json(200, {"actor": actors.account_view(actor)}))
            if not actor:
                return self._send(*_json(401, {"error": "Sign-in required."}))
            if method == "POST" and self.headers.get_all("Origin") != [origin]:
                return self._send(*_json(403, {"error": "A same-origin request is required."}))
            if path == "/api/me/a2a-keys":
                author = headers["session_actor"]["author"]
                if method == "GET":
                    return self._send(*_json(200, {"keys": identity.api_keys(subject, author)}))
                try:
                    size = int(self.headers.get("Content-Length") or 0)
                    if not 0 < size <= 4096:
                        raise ValueError()
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict) or "name" not in data or data.keys() - {"name", "ttlSeconds"}:
                        raise ValueError()
                except (ValueError, UnicodeError):
                    return self._send(*_json(400, {"error": "Supply a key name as JSON."}))
                try:
                    created = identity.create_api_key(subject, author, data["name"], data.get("ttlSeconds"))
                except ValueError as exc:
                    return self._send(*_json(400, {"error": str(exc)}))
                return self._send(*_json(201, created))
            key_route = re.fullmatch(r"/api/me/a2a-keys/([0-9a-f]{32})/revoke", path)
            if method == "POST" and key_route:
                removed = identity.revoke_api_key(subject, headers["session_actor"]["author"], key_route[1])
                return self._send(*(_json(200, {"ok": True}) if removed else _json(404, {"error": "Key not found."})))
            if method == "POST" and path == "/api/me/a2a-token":
                return self._send(*_json(200, {"token": identity.a2a_token(self.headers)}))
            if extensions and path in extensions.admin_routes:
                if actor["role"] != "ADMIN":
                    return self._send(*_json(403, {"error": "Administrator access required."}))
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) if method == "POST" else b""
                return self._send(*_guarded(extensions.admin, method, path, query, body, actor))
            if method == "GET":
                return self._send(*_guarded(handle_get, path, query, blackboard_dir, headers=headers))
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            self._send(*_guarded(handle_post, path, body, blackboard_dir, headers=headers))

        def do_GET(self):  # noqa: N802
            self._request("GET")

        def do_POST(self):  # noqa: N802
            self._request("POST")

        def log_message(self, *a):  # quiet
            pass

    return ConsoleHandler


def serve(port: int = 8750, host: str = "127.0.0.1", blackboard_dir: str | None = None, *, identity=None, extensions=None) -> None:  # pragma: no cover
    # The board the workers write, from the first request on: an API client (an approver agent) that never
    # opens a run page read an empty board until someone did (the board was located lazily per view).
    board_mod._use_board_dir(blackboard_dir)
    from console.identity import LocalOperator
    if identity is None or isinstance(identity, LocalOperator):
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("The local console requires a loopback address.")
        host = "127.0.0.1"
    httpd = ThreadingHTTPServer((host, port), make_handler(blackboard_dir, identity, extensions))
    from common import factory_db
    print(f"[swarm-console] http://{host}:{port}  ({factory_db.description()})", flush=True)
    claude = console_claude()
    print("[swarm-console] Claude for ask, message routing and run titles: "
          + (claude["source"] if claude["ok"] else f"NOT CONFIGURED: {claude['reason']}"), flush=True)
    # One copy of the channel per process: this file runs as ``__main__`` and is also importable as
    # ``console.app``, so the channel is only ever reached through ``_module`` (two copies would poll twice
    # and answer every message twice).
    if os.getenv('FACTORY_BACKGROUND', '1') != '0':
        print(f"[swarm-console] WhatsApp: {_module('whatsapp').start(blackboard_dir)}", flush=True)
        threading.Thread(target=_all_steps_loop, name="all-steps", daemon=True).start()
        if extensions:
            extensions.start()
    httpd.serve_forever()


def _main(argv=None) -> None:  # pragma: no cover - CLI entry
    import argparse
    ap = argparse.ArgumentParser(description="Conductor Software Factory web console — board + exception queue over the blackboard")
    ap.add_argument("--port", type=int, default=8750)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--blackboard-dir", default=None)
    ap.add_argument("--add-actor", metavar="EMAIL", help="register a person who may launch and steer runs, "
                    "print their actor token once, and exit")
    ap.add_argument("--name", default="", help="display name for --add-actor")
    ap.add_argument("--phone", default="", help="with --add-actor: a phone this person texts the factory from "
                    "(country code first, like +14155550100); for a person already registered it is added "
                    "and no new token is made")
    args = ap.parse_args(argv)
    if args.add_actor:
        try:
            token = actors.register(args.add_actor, args.name, phone=args.phone)
        except ValueError as e:
            raise SystemExit(f"Not registered: {e}")
        if not token:
            print(f"Added {args.phone} to {args.add_actor}. Their actor token is unchanged.")
            return
        print(f"Registered {args.add_actor}. Store this actor token securely "
              f"(it is shown only now):\n\n  {token}\n")
        return
    serve(port=args.port, host=args.host, blackboard_dir=args.blackboard_dir)


# The page is its own file (HTML, CSS and JS in one, no build step, no framework): a view over the
# JSON endpoints above. This snapshot is available to gallery exporters. HTTP serves the current file.
PAGE = (_HERE / "console.html").read_text(encoding="utf-8")


if __name__ == "__main__":  # pragma: no cover
    _main()
