"""The Architect breaks a tie. Any agent (or a human steer) posts ``board decide "<conflict>"``; the
Architect answers in its own short session with a decision it MUST make, posted on the run board as a
binding directive to the parties and a ``decision`` fact. Nothing waits on a human.
"""
from __future__ import annotations

import asyncio
import json
import os
import logging
import time

log = logging.getLogger("coding-harness.workers.architect_decide")

CHECK_ROOTS = (".cc/checks", ".cc/checks.json", ".cc/design.md")
SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "description": "the decision, in one or two sentences, stated as the rule the parties follow from now on"},
        "rationale": {"type": "string"},
        "directives": {"type": "array", "items": {"type": "object", "properties": {
            "target": {"type": "string", "description": "run (everyone), team:<name>, or an item id"},
            "text": {"type": "string"}}, "required": ["target", "text"]}},
    },
    "required": ["decision", "rationale", "directives"],
}


def _thread(run: str, limit: int = 24) -> str:
    from common import blackboard as bb
    rows = []
    for kind in ("directive", "lesson", "decision", "decision_request"):
        for f in bb.read_facts(run, kind=kind)[-limit:]:
            d = f.get("data") or {}
            rows.append((float(f.get("ts") or 0), f"- [{kind}] ({f.get('author')}) {d.get('text') or d.get('question') or d.get('decision') or ''}"))
    rows.sort()
    return "\n".join(r for _, r in rows[-limit:]) or "(empty)"


def _plan(run: str) -> str:
    """The current round's items as the swarm dispatched them (the latest ``swarm_round`` fact)."""
    from common import blackboard as bb
    rounds = bb.read_facts(run, kind="swarm_round")
    data = (rounds[-1].get("data") or {}) if rounds else {}
    rows = []
    for it in data.get("items") or []:
        it = it if isinstance(it, dict) else {"id": str(it)}
        waits = ", ".join(str(d) for d in it.get("dependsOn") or [])
        rows.append(f"- {it.get('id')}: {str(it.get('description') or it.get('title') or '')[:300]}"
                    + (f" (waits for {waits})" if waits else ""))
    return "\n".join(rows)[:6000] or "(no round dispatched yet)"


def _checks(worktree: str) -> str:
    """The acceptance checks in ``.cc/checks.json``: what each proves and the command that runs it."""
    try:
        with open(os.path.join(str(worktree or ""), ".cc", "checks.json"), encoding="utf-8") as fh:
            checks = json.load(fh)
    except (OSError, ValueError):
        return "(no acceptance checks yet)"
    rows = [f"- {c.get('id')}: {str(c.get('scenario') or c.get('claim') or '')[:300]}\n    command: {c.get('command')}"
            for c in checks if isinstance(c, dict)]
    return "\n".join(rows)[:14000] or "(no acceptance checks yet)"


def decide(req: dict, *, inputs: dict, worktree: str, request: str = "") -> dict:
    """Run the Architect's decision session for one request and post the outcome. Returns the posting."""
    from common import blackboard as bb, experience, templating
    from common.coding_agent import run_coding_agent
    from common.model_policy import select_role_tier
    run = str(req.get("run") or "")
    question = str(req.get("text") or "")
    asked_by = str(req.get("item") or req.get("author") or "an agent")
    ctx = {"question": question, "by": asked_by, "plan": _plan(run), "request": request,
           "contract": "The acceptance checks (`.cc/checks.json`):\n" + _checks(worktree), "thread": _thread(run),
           # A check it fixes follows the rules every writer of a check is given (check_rules.md, run 71bc8a9e).
           "checkRules": templating.render_default("check_rules", {})}
    prompt = templating.render_default("architect_decide", ctx)
    prompt += experience.requirements(worktree, "architect_decide")
    out: dict = {}
    try:
        from common import budget_gate, cost
        tier, resolution = select_role_tier(inputs, role="plan", worktree=worktree)
        # The architect may fix the checks and the contract itself: ruling a check defective and leaving it for
        # nobody to fix (only the lead may change them) sent a whole round of agents into working around it while
        # it kept failing (run f1115a84).
        from swarm import team as team_mod
        before = {rel: team_mod._sha(os.path.join(worktree, rel)) for rel in team_mod._protected_files(worktree)}
        tools = ["Read", "Grep", "Glob", "Edit", "Write", "Bash"]
        with cost.using_prices(resolution.get("prices")):
            # A plan tier served locally runs under the agent it names; any other is read from its model, as before.
            local = ({"backend": tier.get("agent"), "endpoint": "local", "host": tier.get("host") or None}
                     if tier.get("endpoint") == "local" else {})
            res = asyncio.run(run_coding_agent(prompt, worktree=worktree, usage_run=run, model=tier.get("model") or None,
                                               tools=tools, allowed_tools=tools, write_roots=list(CHECK_ROOTS), **local,
                                               max_turns=25, max_budget_usd=2.0, output_schema=SCHEMA))
        after = {rel: team_mod._sha(os.path.join(worktree, rel)) for rel in team_mod._protected_files(worktree)}
        fixed = sorted(rel for rel in set(before) | set(after) if before.get(rel) != after.get(rel))
        if fixed:
            team_mod.adopt(worktree, fixed)
            bb.post_fact(run, "architect", "directive", {
                "target": "run", "by": "architect", "urgency": "advisory",
                "text": "ARCHITECT FIXED: " + ", ".join(fixed) + ". Run the checks that drive your part again once."})
        # The decision is a session like any other: its spend is the run's (it went unrecorded, run c5fbbe5b).
        try:
            budget_gate.record_spend(str(inputs.get("spendRunId") or run), "architect:decision",
                                     usd=float(res.get("cost_usd") or 0.0), tokens=int(res.get("tokens") or 0),
                                     model=str(res.get("model") or tier.get("model") or ""))
        except Exception as e:  # noqa: BLE001 - a board write failure must not lose the decision
            log.warning("architect decision spend not recorded: %s", e)
        structured = res.get("structured")
        if isinstance(structured, str):
            structured = json.loads(structured)
        out = structured if isinstance(structured, dict) else {}
        if not out.get("decision"):
            out = {"decision": str(res.get("result") or "").strip()[:600] or "no decision text returned",
                   "rationale": "", "directives": []}
    except Exception as e:  # noqa: BLE001 - the tie is still broken, by the fallback rule, never left open
        log.warning("architect decide failed: %s", e)
        out = {"decision": f"The Architect's session failed ({type(e).__name__}); until it answers, the party "
                           f"that owns the file in question decides and the other adapts.", "rationale": str(e)[:300],
               "directives": []}
    decision = str(out.get("decision") or "")
    bb.post_fact(run, "architect", "decision", {"requestId": req.get("requestId"), "question": question,
                                               "decision": decision, "rationale": str(out.get("rationale") or ""),
                                               "by": "architect", "ts": time.time()})
    directives = [d for d in (out.get("directives") or []) if isinstance(d, dict) and str(d.get("text") or "").strip()]
    if not directives:
        directives = [{"target": "run", "text": decision}]
    for d in directives:
        bb.post_fact(run, "architect", "directive", {"target": str(d.get("target") or "run"), "by": "architect",
                                                    "urgency": "advisory",
                                                    "text": f"ARCHITECT DECISION (on {asked_by}'s question): {d.get('text')}"})
    return {"decision": decision, "directives": directives}
