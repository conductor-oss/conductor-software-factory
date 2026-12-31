"""One spending account per run. All callers use the same admission and settlement rules.

A provider can report usage after doing the work. Admission is linearized against
reported spend, including provisional usage from other active sessions.
"""
from __future__ import annotations

import asyncio
import fcntl
import hashlib
import math
import threading
import time
import uuid
from contextlib import contextmanager
from functools import lru_cache
from urllib.parse import quote

from common import blackboard as bb, budget_gate, csf_home, permissions, round_graph

_locks = [threading.Lock() for _ in range(64)]


@contextmanager
def _locked(run):
    # Tasks of one run share a worker domain. Cover threads and worker generations,
    # including sessions in separate worktrees. Never hold this across inference.
    key = hashlib.sha256(run.encode()).hexdigest()
    folder = csf_home.state() / "budget-locks"
    folder.mkdir(parents=True, exist_ok=True)
    with _locks[int(key[:2], 16) % len(_locks)], (folder / key).open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


@lru_cache(maxsize=1024)
def account(workflow):
    """Use immutable workflow inputs. A fork, delegated chore or CI repair inherits
    its parent's account. Never cache decisions, grants or the available balance."""
    from common.conductor_config import api
    run, base = workflow, 0.0
    seen = set()
    while workflow:
        if workflow in seen:
            raise ValueError("Circular workflow ancestry")
        seen.add(workflow)
        wf = api("GET", "/workflow/" + quote(workflow, safe="") + "?includeTasks=false")
        inputs = wf.get("input") or {}
        name = wf.get("workflowName") or wf.get("workflowType")
        key = "maxBudgetUsd" if name == "pr_review" else "ceilingUsd"
        if key in inputs:
            run, base = workflow, float(inputs[key] or 0)
            if not math.isfinite(base) or base < 0:
                raise ValueError("Invalid run budget")
        parent = wf.get("parentWorkflowId")
        if name in round_graph.WORK_GRAPH_NAMES and not parent:
            raise ValueError("A work graph requires a Conductor parent budget")
        workflow = parent
    return run, base


def scope(run, base):
    """A standalone replay supplies its own scope. In Conductor use trusted ancestry,
    including for already queued items carrying an obsolete round ceiling."""
    from conductor.client.context.task_context import get_task_context
    try:
        context = get_task_context()
    except RuntimeError:
        return run, base
    return account(context.get_workflow_instance_id())


def decision(spent, limit, denied=False):
    if limit <= 0 or spent < limit:
        return "go"
    return "no" if denied else "wait"


def charge(previous, settled, observed, final):
    """Return the signed increment for an absolute provider reading."""
    if settled:
        return 0
    return round(observed - previous, 6) if final else max(0, round(observed - previous, 6))


def _status(run, base, rnd, ask):
    limit = permissions.ceiling(run, base)
    spent = budget_gate.read_spend(run)["usd"] if run else 0.0
    state = decision(spent, limit, 0 < limit <= spent and permissions.budget_denied(run, limit))
    request = None
    if ask and state == "wait":
        request = permissions.ask_budget(run, rnd, spent=spent, limit=limit,
                                         why="The run has spent its budget. Add funds to continue the remaining work.")["id"]
    return dict(state=state, limit=limit, spent=spent, room=round(limit - spent, 6), request=request)


def check(run, base, rnd=0):
    with _locked(run):
        return _status(run, base, rnd, True)


class Denied(Exception):
    """An approver declined to fund the remaining work."""


class Meter:
    """Account for one provider invocation. Partial reports are cumulative.
    A terminal report replaces the provisional estimate, including downward corrections."""

    def __init__(self, workflow, author, model, *, local=False, invocation=None):
        self.run, self.base = account(workflow) if workflow else ("", 0)
        self.author, self.model = author or "agent", model or ""
        self.local = local
        self.invocation = invocation or uuid.uuid4().hex

    def admitted(self, ended=None, progress=None):
        if self.local or not self.run or not self.base:
            return True
        gate = check(self.run, self.base)
        if gate["state"] == "go":
            return True
        if gate["state"] == "no":
            raise Denied("Additional run budget was declined")
        if ended and ended():
            raise Denied("The task ended while waiting for run budget")
        if progress:
            progress({"status": "IN_PROGRESS", "progress": "Waiting for more run budget",
                      "waitingForBudget": True, "request": gate["request"]})
        return False

    def require(self, ended=None, progress=None):
        while not self.admitted(ended, progress):
            time.sleep(3)

    async def ready(self, ended=None, progress=None):
        while not await asyncio.to_thread(self.admitted, ended, progress):
            await asyncio.sleep(3)

    def update(self, usd, tokens, *, final=False):
        if not self.run:
            return True
        usd = 0.0 if self.local else round(float(usd or 0), 6)
        if usd < 0 or not math.isfinite(usd):
            raise ValueError("Invalid provider cost")
        tokens = int(tokens or 0)
        with _locked(self.run):
            facts = bb.read_facts(self.run, kind=budget_gate.SPEND_KIND)
            prior = next((f["data"] for f in reversed(facts)
                          if f["data"].get("invocation") == self.invocation), {})
            before, count = prior.get("cumulative", 0), prior.get("totalTokens", 0)
            delta = charge(before, prior.get("final"), usd, final)
            if not prior.get("final") and (final or delta or tokens > count):
                usd = round(before + delta, 6)
                tokens = tokens if final else max(tokens, count)
                bb.post_fact(self.run, self.author, budget_gate.SPEND_KIND, {
                    "author": self.author, "model": self.model, "invocation": self.invocation,
                    "cumulative": usd, "totalTokens": tokens, "final": final,
                    "usd": delta, "tokens": tokens - count})
            return final or self.local or not self.base or _status(self.run, self.base, 0, False)["state"] == "go"

    def finish(self, result):
        self.update(result.get("cost_usd"), result.get("tokens"), final=True)
        return result

    async def observe(self, usd, tokens):
        return await asyncio.to_thread(self.update, usd, tokens)
