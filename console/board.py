"""The console's view and editor over a run's board.

A run's shared state does not live in Conductor — it lives on the append-only blackboard
(``common.blackboard``). §4.8's principle is
that *the boards are the single source of truth and every UI is a view + editor over them*: a human
action in any surface is a **board write, the exact write a monitor or agent makes**. So this module
reuses the workers' pure board read-model (``common.team_board``) rather than reimplementing it, and
steering is literally ``post_directive`` / ``set_state`` authored by ``human``.

The projection and the steering helpers take no HTTP request, so they are unit-testable without a
socket; ``app.py`` serves them.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# The board read-model and blackboard live in the workers package. Add it to the path, so the console
# reuses exactly the fold the Lead/monitor use — no divergent second implementation.
_WORKERS = Path(__file__).resolve().parents[1] / "workers"
if str(_WORKERS) not in sys.path:
    sys.path.insert(0, str(_WORKERS))

from common import actors, budget_gate, file_ownership, team_board  # noqa: E402

from common import csf_home


def current_author() -> str:
    """Who is steering from this process (H16): the registered actor for ``SWARM_ACTOR_TOKEN``, stamped as
    ``human:<email>``. Without a registered token the write is still recorded, but as plain ``human`` —
    which workers rank as an agent, never as a human with override authority."""
    actor = actors.resolve(os.environ.get("SWARM_ACTOR_TOKEN"))
    return actor["author"] if actor else "human"


def _default_blackboard_dir() -> str:
    return os.environ.get("SWARM_BLACKBOARD_DIR") or str(csf_home.state() / "blackboard")


def _use_board_dir(blackboard_dir: str | None) -> None:
    os.environ["SWARM_BLACKBOARD_DIR"] = blackboard_dir or _default_blackboard_dir()


# ─────────────────────────────── projection (read) ────────────────────────────
def item_times(correlation_id: str, *, now: float | None = None) -> dict[str, dict]:
    """How long each item has taken, from the board's own record of its states: ``{item: {seconds, workSeconds,
    reviewSeconds, running}}``. ``work`` is the time it was with its agent (in progress), ``review`` the time
    with its reviewer; time spent waiting in the backlog, blocked or reopened is not counted."""
    import time
    from common import blackboard as bb
    open_phase = {team_board.IN_PROGRESS: "workSeconds", team_board.REVIEW: "reviewSeconds"}
    out: dict[str, dict] = {}
    for fact in sorted(bb.read_facts(correlation_id, kind="state"), key=lambda f: float(f.get("ts") or 0)):
        data = fact.get("data") or {}
        item, ts = str(data.get("item") or ""), float(fact.get("ts") or 0)
        if not item:
            continue
        t = out.setdefault(item, {"workSeconds": 0.0, "reviewSeconds": 0.0, "_phase": None, "_since": 0.0})
        if t["_phase"]:
            t[t["_phase"]] += max(ts - t["_since"], 0.0)
        t["_phase"] = None if data.get("waitingFor") else open_phase.get(str(data.get("state")))
        t["_since"] = ts
    at = time.time() if now is None else now
    for t in out.values():
        phase, since = t.pop("_phase"), t.pop("_since")
        if phase:
            t[phase] += max(at - since, 0.0)
        t["running"] = bool(phase)
        t["workSeconds"], t["reviewSeconds"] = round(t["workSeconds"]), round(t["reviewSeconds"])
        t["seconds"] = t["workSeconds"] + t["reviewSeconds"]
    return {item: t for item, t in out.items() if t["seconds"] or t["running"]}


def project_board(correlation_id: str, *, blackboard_dir: str | None = None) -> dict:
    """Fold a run's board into a human-facing view: the rollup (H7), items sorted for a kanban, the
    learning/review boards, shared-file owners, and aggregate spend. Pure read over the blackboard."""
    _use_board_dir(blackboard_dir)
    board = team_board.fold_board(correlation_id)
    # QA's work planned in a build is not the build's: neither shown nor counted (team_board.for_qa).
    board = {**board, "items": {k: v for k, v in board["items"].items() if not team_board.for_qa(v)}}
    rollup = team_board.board_rollup(board)
    order = {team_board.IN_PROGRESS: 0, team_board.REVIEW: 1, team_board.REOPENED: 2,
             team_board.READY: 3, team_board.BACKLOG: 4, team_board.BUDGET: 5, team_board.BLOCKED: 6, team_board.DONE: 7}
    times = item_times(correlation_id)
    items = sorted(({**it, "timing": times.get(str(it.get("id")))} for it in board["items"].values()),
                   key=lambda it: (order.get(it.get("state"), 9),
                                   -float(it.get("priority") or 0), str(it.get("id"))))
    return {
        "correlationId": correlation_id,
        "rollup": rollup,
        "items": items,
        "lessons": board["lessons"],
        "reviews": board["reviews"],
        "directives": board["directives"],
        "owners": file_ownership.owner_map(correlation_id),
        "spend": budget_gate.read_spend(correlation_id),
    }


# ─────────────────────────────── steering (write) ─────────────────────────────
# Every steering action is an authored board write — the same wire an agent/monitor writes on (§4.4).
# The human author carries override authority (H16); it is recorded, never a side channel.
def nudge_item(correlation_id: str, item_id: str, text: str, *, author: str | None = None,
               sticky: bool = True, urgency: str = "advisory", blackboard_dir: str | None = None) -> str:
    """Post a steering directive/constraint to one item. An agent already working the item takes it at
    its next tool boundary (advisory) or is stopped by it (blocking); otherwise the next standup injects
    it into whoever works the item. A sticky directive persists until lifted or superseded."""
    _use_board_dir(blackboard_dir)
    author = author or current_author()
    return team_board.post_directive(correlation_id, author, item_id, text,
                                     authority="human" if author.startswith("human") else "agent",
                                     sticky=sticky, urgency=urgency)


def reprioritize(correlation_id: str, item_id: str, priority: float, *, author: str | None = None,
                 blackboard_dir: str | None = None) -> str:
    """Re-prioritize an item by appending an updated item fact (the fold takes the latest). The Lead's
    next standup orders ready work by this priority."""
    _use_board_dir(blackboard_dir)
    author = author or current_author()
    cur = team_board.fold_board(correlation_id)["items"].get(item_id, {"id": item_id})
    return team_board.post_item(correlation_id, author, {**cur, "priority": priority})


def reopen_item(correlation_id: str, item_id: str, reason: str = "human reopened", *,
                author: str | None = None, blackboard_dir: str | None = None) -> str:
    """Reopen an item so the next standup re-dispatches it (e.g., after human review)."""
    _use_board_dir(blackboard_dir)
    author = author or current_author()
    return team_board.set_state(correlation_id, author, item_id, team_board.REOPENED, reason=reason)


_POLICY_KEYS = ("modelProfile", "modelPolicy", "modelPolicySource", "modelPolicySha256", "modelsConfig", "modelOverrides")


def terminate_run(run_id: str, reason: str = "", *, author: str | None = None,
                  server_url: str | None = None, opener=None) -> dict:
    """Terminate a run (and every agent session in it) through the Conductor API — the human's hard stop —
    then start its retrospective. Humans are passive observers of the swarm: they watch, give feedback, and
    can terminate; they never approve. ``opener`` is injectable for tests."""
    import json as _json
    import urllib.parse as _up
    import urllib.request as _rq
    base = (server_url or os.environ.get("CONDUCTOR_SERVER_URL") or "http://localhost:8080/api").rstrip("/")
    token = os.environ.get("CONDUCTOR_AUTH_TOKEN", "")
    headers = {"Content-Type": "application/json", **({"X-Authorization": token} if token else {})}
    open_ = opener or _rq.urlopen
    author = author or current_author()
    why = f"terminated by {author}" + (f": {reason}" if reason else "")
    with open_(_rq.Request(f"{base}/workflow/{run_id}?includeTasks=false", headers=headers)) as resp:  # noqa: S310
        raw = resp.read() if hasattr(resp, "read") else b"{}"
    wf = _json.loads(raw or b"{}") or {}
    with open_(_rq.Request(f"{base}/workflow/{run_id}?reason={_up.quote(why)}", method="DELETE",
                           headers=headers)):  # noqa: S310 - operator-configured Conductor URL
        pass
    # Conductor runs a workflow's failure workflow only when it FAILS, never when it is terminated through the
    # API, so the stop starts the run's retrospective itself (the next run's catch-up covers any other stop).
    # On the run's own worker domain (its evidence is in the run's checkout): POST /workflow, which carries a domain.
    body = _json.dumps(termination_retrospective(run_id, wf, why)).encode()
    with open_(_rq.Request(f"{base}/workflow", data=body, method="POST",
                           headers=headers)) as resp:  # noqa: S310
        retro = (resp.read() if hasattr(resp, "read") else b"").decode().strip().strip('"')
    return {"terminated": True, "run": run_id, "reason": why, "retrospective": retro}


def termination_retrospective(run_id, wf, why):
    from common import worker_domain
    wf_input = wf.get("input") or {}
    return worker_domain.start_body({"name": "run_retrospective", "input": {
        "runId": run_id, "verdict": "TERMINATED", "report": why,
        **{k: wf_input[k] for k in _POLICY_KEYS if wf_input.get(k) not in (None, "")}}}, worker_domain.of_run(wf))


def lift_constraint(correlation_id: str, directive_id: str, reason: str = "", *, author: str | None = None,
                    blackboard_dir: str | None = None) -> str:
    """Lift a sticky constraint by id (H16 lifecycle) — it stops reaching any agent from the next tool
    boundary / standup on."""
    _use_board_dir(blackboard_dir)
    return team_board.lift_directive(correlation_id, author or current_author(), directive_id, reason)


def replace_constraint(correlation_id: str, directive_id: str, item_id: str, text: str, *,
                       author: str | None = None, blackboard_dir: str | None = None) -> str:
    """Replace a constraint: a new directive that supersedes the old one (H16 lifecycle)."""
    _use_board_dir(blackboard_dir)
    author = author or current_author()
    return team_board.post_directive(correlation_id, author, item_id, text,
                                     authority="human" if author.startswith("human") else "agent",
                                     supersedes=directive_id)
