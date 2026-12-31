"""The product workflow's own tasks (common/product.py is their logic, docs/PRODUCT.md the design).

A product run works in one tree, its clone (`setup.output.workdir`). Its lenses research, sketch and critique there,
and its commits hold only the `product/` folder (and the domain marker under `.cc/product/`). It can exercise an existing
product or prototype while Build and QA own implementation and the test suite.
"""
from __future__ import annotations

import json
import os

from conductor.client.worker.worker_task import worker_task

from common import execution, git, product, product_v2
from common.results import fail, ok

HEAD_FILE = os.path.join(".cc-cache", "product-head")
ROUND_KIND, PLAN_KIND = "product_round", "product_plan"
IGNORED = "node_modules/\n*.log\n.DS_Store\n"
MAX_HANDOVER_BYTES = 2 * 1024 * 1024   # a hand-over is documents and mocks; bigger files are generated data


def _review(i: dict) -> bool:
    return str(i.get("review") or "").strip().lower() in ("true", "1", "yes")


def _mapping(value) -> dict:
    return product._mapping(value)


def _list(value) -> list:
    return product._list(value)


def _structured(output) -> dict:
    out = _mapping(output)
    inner = out.get("structured")
    if inner is None and isinstance(out.get("result"), dict):
        inner = out["result"].get("structured")
    return _mapping(inner) if inner is not None else out


def _keep_head(work: str, head_file: str = HEAD_FILE) -> str:
    head = git.head(work)
    os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
    with open(os.path.join(work, head_file), "w", encoding="utf-8") as fh:
        fh.write(head)
    return head


def _outside(keep: tuple = product.KEEP) -> list[str]:
    return [f":(exclude){p}" for p in keep]


def tidy(work: str, keep: tuple = product.KEEP, head_file: str = HEAD_FILE) -> list[str]:
    """A product run changes nothing but `product/`: put back every tracked file a lens changed outside it, undo a
    commit a lens made, and remove untracked files outside it (a lens that started the product to use it leaves its
    installs and data behind). Ignored files (the run's caches) stay. Returns what was put back."""
    put_back = []
    try:
        with open(os.path.join(work, head_file), encoding="utf-8") as fh:
            ours = fh.read().strip()
    except OSError:
        ours = ""
    if ours and git.head(work) != ours:
        git.git(work, "reset", "--quiet", "--mixed", ours)
        put_back.append("a commit made by a session (undone)")
    git.exclude_path(work, "/.cc-cache/")
    git.exclude_path(work, "/.cc-worktrees/")
    git.exclude_generated(work)
    changed = git.git(work, "diff", "--name-only", "HEAD", "--", ".", *_outside(keep), check=False).stdout.split()
    if changed:
        git.git(work, "checkout", "--quiet", "HEAD", "--", *changed, check=False)
        put_back += changed
    stray = git.git(work, "clean", "-fd", "-n", "--", ".", *_outside(keep), check=False).stdout.split("\n")
    if [s for s in stray if s.strip()]:
        git.git(work, "clean", "-fdq", "--", ".", *_outside(keep), check=False)
        put_back += [s.replace("Would remove ", "").strip() for s in stray if s.strip()]
    return put_back


def commit_product(work: str, message: str, keep: tuple = product.KEEP, root: str = product.ROOT,
                   head_file: str = HEAD_FILE) -> str:
    """Commit `product/` (and the domain marker) and nothing else; ``keep``/``root`` for another hand-over folder."""
    if not os.path.isfile(os.path.join(work, root, ".gitignore")):
        product.write_text(work, os.path.join(root, ".gitignore"), IGNORED)
    git.git(work, "add", "--", *[p for p in keep if os.path.exists(os.path.join(work, p))])
    staged = [p for p in git.git(work, "diff", "--cached", "--name-only", check=False).stdout.split("\n") if p.strip()]
    outside = [p for p in staged if not any(p.startswith(k + "/") for k in keep)]
    if outside:
        git.git(work, "reset", "--quiet", "--", *outside, check=False)
    # Generated data is regenerated, not handed over: product run R191 committed a 14 MB `product/sample/ticks.json`
    # beside the script that writes it. A file over MAX_HANDOVER_BYTES stays on disk, ignored, out of the commit.
    big = [p for p in staged if p not in outside and os.path.isfile(os.path.join(work, p))
           and os.path.getsize(os.path.join(work, p)) > MAX_HANDOVER_BYTES]
    if big:
        git.git(work, "reset", "--quiet", "--", *big, check=False)
        ignore = os.path.join(work, root, ".gitignore")
        have = product.read_text(work, os.path.join(root, ".gitignore"))
        with open(ignore, "a", encoding="utf-8") as fh:
            for p in big:
                rel = "/" + os.path.relpath(p, root).replace(os.sep, "/")
                if rel not in have.split("\n"):
                    fh.write(rel + "\n")
        git.git(work, "add", "--", os.path.join(root, ".gitignore"), check=False)
    if git.git(work, "diff", "--cached", "--quiet", check=False).code != 0:
        git.git(work, "commit", "--quiet", "--no-verify", "-m", message)
    return _keep_head(work, head_file)


def _facts(run: str, kind: str) -> list[dict]:
    from common import blackboard as bb
    return [_mapping(f.get("data")) for f in bb.read_facts(run, kind=kind)]


# ─────────────────────────────── product_prepare ──────────────────────────────
@worker_task(task_definition_name="product_prepare")
def product_prepare(task):
    """Turn the lead's first plan into the run: the brief's skeleton, the domain, and the first round's charters, as
    many as the plan requires."""
    i = task.input_data or {}
    try:
        from common import blackboard as bb
        work, run = str(i["workdir"]), str(i.get("runId") or task.workflow_instance_id)
        plan = _structured(i.get("plan"))
        if not os.path.isfile(os.path.join(work, product.BRIEF)):
            product.write_text(work, product.BRIEF, product.brief_skeleton(str(i.get("request") or ""), plan))
        product.write_domain(work, plan.get("domain"))
        items = product_v2.assignments(plan, "plan", _review(i))
        if not items:
            raise ValueError("Product planner returned no assignments")
        if _review(i):
            items = [product.as_review(x) for x in items]
        commit_product(work, "product: the brief's skeleton")
        bb.post_fact(run, "harness", PLAN_KIND, {"mode": plan.get("mode"), "review": _review(i),
                                                 "assignments": [{k: x.get(k) for k in ("id", "title", "execution", "lens", "brief", "blueprints")} for x in items],
                                                 "domain": plan.get("domain"), "kind": plan.get("kind"),
                                                 "existing": plan.get("existing"), "summary": plan.get("summary"),
                                                 "items": [x["id"] for x in items]})
        return ok(task, {"items": items, "mode": plan.get("mode", ""), "hasWork": bool(items), "domain": str(plan.get("domain") or ""),
                         "kind": str(plan.get("kind") or ""),
                         "roundCeiling": i.get("ceilingUsd") or 0,
                         "schemas": {"evaluate": product.EVALUATE_SCHEMA}},
                  [f"[product_prepare] {len(items)} charter(s): {', '.join(x['id'] for x in items)}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "product_prepare", e)


# ─────────────────────────────── product_round ────────────────────────────────
@worker_task(task_definition_name="product_round")
def product_round(task):
    """Settle a round: keep the lead's brief, bar, roadmap and decisions in `product/`, decide whether another round
    is worth it, and charter it; on the last round, write the hand-off (`product/README.md`)."""
    i = task.input_data or {}
    try:
        from common import budget_gate
        from common import blackboard as bb
        work, run = str(i["workdir"]), str(i.get("runId") or task.workflow_instance_id)
        ev = _structured(i.get("evaluation"))
        from common import permissions
        # The rounds it was started with plus every round an approver added (a `rounds` request, below).
        rnd, max_rounds = int(i.get("round") or 1), permissions.max_rounds(run, int(i.get("maxRounds") or 3))
        request, ceiling = str(i.get("request") or ""), permissions.ceiling(run, i.get("ceilingUsd"))
        put_back = tidy(work)
        mock_sources = product.move_html_mocks(work)  # scratch HTML out; a screen's HTML stays (its contract)
        # Each screen: theme components only, rendered to its PNG and its contract by the harness (common/product.py).
        screens = {"rendered": [], "reused": [], "problems": []} if _review(i) else product.compile_screens(work)
        screen_problems = [] if _review(i) else product.mock_problems(work) + screens["problems"]
        reviewing = _review(i)
        review = _mapping(ev.get("review"))
        if reviewing:
            # A review judges the product by the hand-over; it never rewrites the brief, the bar or the roadmap.
            if review:
                previous = product.record_review(work, run, review)
                product.write_text(work, product.REVIEW_MD, product.review_md(review, request=request, previous=previous))
        else:
            if str(ev.get("brief") or "").strip():
                product.write_text(work, product.BRIEF, str(ev["brief"]))
            if _list(ev.get("bar")):
                product.write_text(work, product.BAR, product.bar_md(ev["bar"]))
            if _list(ev.get("roadmap")):
                product.write_text(work, product.ROADMAP, product.roadmap_md(ev["roadmap"], request=request))
            if _list(ev.get("bar")) or _list(ev.get("roadmap")):
                # The same bar and roadmap as data: build and QA read these, never the markdown.
                old = lambda p: json.loads(product.read_text(work, p) or "[]")  # noqa: E731
                product.write_contracts(work, _list(ev.get("bar")) or old(product.JOURNEYS_JSON),
                                        _list(ev.get("roadmap")) or old(product.ROADMAP_JSON))
        product.write_domain(work, ev.get("domain"), keep=True)
        spent = budget_gate.read_spend(run)["usd"]
        from common import team_board
        owed = [x["id"] for x in team_board.reopened_by_people(team_board.fold_board(run))] if run else []
        reports = product_v2.records(run)
        evidence = product_v2.render(work, reports, ev, reviewing)
        gaps = product_v2.resolve(ev, reports, _facts(run, PLAN_KIND)[-1])
        outcome = product.decide(ev, round_no=rnd, max_rounds=max_rounds, ceiling=ceiling, spent=spent, owed=owed)
        if not reviewing:
            screen_problems += product.contract_problems(work)  # the bar and roadmap as the next stages' contract
        # Screens that cannot be the build's contract hold the hand-over while rounds and money are left: the design
        # lens gets them back, exactly (a build was checked against PNGs no code could read, UI template RCA).
        if screen_problems and outcome["stop"] and rnd < max_rounds and (not ceiling or spent < ceiling):
            outcome = {**outcome, "stop": False, "why": f"{len(screen_problems)} screen problem(s) to fix first"}
        # Rule #1, the work always completes: out of rounds or money with work left (screens that are not yet the
        # build's contract, work a person reopened), the run asks an approver for more and carries on; it ends without
        # delivering only on the approver's no. Product run R214 ended INCOMPLETE at its last round with a screen
        # problem it had handed out twice and never got built (2026-12-04).
        left = (f"{len(screen_problems)} screen problem(s)" if screen_problems else "") or \
            (f"{len(owed)} item(s) a person reopened" if owed else "")
        if gaps:
            left = left or f"{len(gaps)} evidence gaps"
        if outcome["stop"] and left and run:
            from swarm.approval import repo_key as approval_repo_key
            key = approval_repo_key(i.get("target"), str(i.get("repoPath") or work))
            broke = bool(ceiling) and spent >= ceiling
            ask = (permissions.ask_budget(run, rnd, spent=spent, limit=ceiling, repo_key=key, why=(
                       f"The product run spent ${spent:.2f} of its ${ceiling:.2f} with {left} still to fix. Add money and "
                       "it carries on from here; hand over and it ends with what it has.")) if broke else
                   permissions.ask_rounds(run, rnd, limit=max_rounds, repo_key=key, why=(
                       f"Round {rnd} of {max_rounds} is done with {left} still to fix. Add rounds and it carries on "
                       "from here; hand over and it ends with what it has.")))
            answer = permissions.decisions(run).get(ask["id"]) or {}
            if answer.get("decision") != "deny":
                outcome = {**outcome, "stop": False,
                           "why": f"{left} still to fix: asked an approver for more {'budget' if broke else 'rounds'}"}
        elif run:
            # A lens that waited for money asked at once (swarm/tasks.py _budget_gate); a request no work waits on now
            # would hold the run at the permissions step, which waits for every pending request.
            permissions.withdraw_budget(run, note=f"product round {rnd} ended with no work waiting for money")
        if run and ceiling and not outcome["stop"] and permissions.budget_denied(run, ceiling):
            outcome = {**outcome, "stop": True, "why": "an approver said no to more budget: the run hands over what it has"}
        product.record_decisions(work, rnd, ev, outcome)
        _record_skeptics(work, run, rnd, _list(ev.get("decisions")))
        nxt = [] if outcome["stop"] else product_v2.assignments(ev, f"round-{rnd}", reviewing)
        if owed and not outcome["stop"]:
            nxt += product.reopened_charters(team_board.reopened_by_people(team_board.fold_board(run)),
                                             chartered={x["id"] for x in nxt}, origin=f"reopened-{rnd}")
        if screen_problems and not outcome["stop"]:
            nxt.append(product.stamp({"id": "screens-contract", "lens": "design", "title": "Make the screens and the bar a contract",
                                      "brief": "Fix these so the build and QA can read the hand-over by code:\n"
                                               + "\n".join(f"- {p}" for p in screen_problems[:40])}, origin=f"screens-{rnd}"))
        for item in nxt:
            if not item.get("execution"):
                item.update(productV2=True, execution="prototype" if item["lens"] == "design" else "repository")
        if gaps and nxt:
            # Synthesis can rephrase the same missing evidence each round.
            # Reserve each correction once, independently of sibling progress.
            latest = {r["item"]: r for r in reports}
            with execution.record(run, "product-corrections") as claims:
                exhausted = set()
                for key in gaps:
                    report = latest.get(key, {})
                    # Compare the obligations remaining, never the latest prose,
                    # timestamp, model, or checksum of an unrelated edit.
                    missing = len(report.get("gaps") or []) or 1
                    previous = claims.get(key)
                    if previous and previous["round"] != rnd and previous["missing"] <= missing:
                        exhausted.add(key)
                    else:
                        claims[key] = {"round": rnd, "missing": missing}
                if exhausted:
                    nxt = [x for x in nxt if x["id"] not in exhausted and x["id"] not in
                           {product._slug("repair-" + k) for k in exhausted}]
                    if not nxt:
                        # Nothing is left to do but corrections that were tried: nobody will bring that evidence,
                        # and waiting for it held a run for 14 hours. It hands over with the gaps listed.
                        outcome = {**outcome, "stop": True, "why": "evidence still missing after a correction for "
                                   + ", ".join(sorted(exhausted)) + ": the run hands over what it has"}
        if not reviewing:
            nxt = product_v2.with_browser(nxt, f"round-{rnd}")
        if reviewing:
            nxt = [product.as_review(x) for x in nxt]
        if outcome["stop"]:
            product.write_text(work, product.REPORT_MD, product.render_readme(
                work, request=request, why=outcome["why"], spent=spent, ceiling=ceiling))
            links = "[Evidence](evidence.json)" + ("" if reviewing else " · [Backlog](TODO.md)")
            product.write_text(work, product.REPORT_MD, product.read_text(work, product.REPORT_MD) + "\n" + links + "\n")
        head = commit_product(work, f"product: round {rnd} ({'hand-over' if outcome['stop'] else 'next round'})")
        # Work the person reopened and the run never did (its budget ran out first) is not delivered.
        delivered = not gaps and not owed and ((outcome["stop"] and bool(review)) if reviewing else (
            outcome["stop"] and bool(_list(ev.get("roadmap"))) and bool(product.read_text(work, product.BAR))
            and not screen_problems))
        summary = (f"round {rnd}: {'HANDED OVER' if delivered else 'INCOMPLETE' if outcome['stop'] else 'NEXT ROUND'} ({outcome['why']}); "
                   f"${spent:.2f} of ${ceiling:.2f} spent")
        bb.post_fact(run, "harness", ROUND_KIND, {
            "evidence": evidence, "gaps": gaps,
            "round": rnd, "stop": outcome["stop"], "why": outcome["why"], "spentUsd": spent,
            "bar": [_mapping(j).get("id") for j in _list(ev.get("bar"))],
            "roadmap": [_mapping(s).get("title") for s in _list(ev.get("roadmap"))],
            "decisions": _list(ev.get("decisions")), "next": [x["id"] for x in nxt], "putBack": put_back[:20],
            "mockSourcesMoved": mock_sources[:40], "screens": {**screens, "problems": screen_problems[:40]},
            "head": head, "summary": str(ev.get("summary") or "")[:2000], **({"review": review} if reviewing else {})})
        return ok(task, {
            "stop": outcome["stop"], "why": outcome["why"], "items": nxt,
            "roundCeiling": i.get("ceilingUsd") or 0,
            "verdict": ("REVIEWED" if delivered else "INCOMPLETE") if reviewing else ("DELIVERED" if delivered else "INCOMPLETE"),
            "delivered": delivered, "report": summary, "fixRequest": "",
            **({"review": review, "fixRequest": product.fix_request(review, run)} if reviewing and outcome["stop"] else {}),
            "assessment": str(ev.get("summary") or "")[:4000], "spentUsd": spent, "head": head},
            [f"[product_round] {summary}"] + ([f"[product_round] put back: {', '.join(put_back[:10])}"] if put_back else []))
    except Exception as e:  # noqa: BLE001
        return fail(task, "product_round", e)


def _record_skeptics(work: str, run: str, rnd: int, decisions: list) -> None:
    """How each lens's skeptic did this round, for the review ladder (``product.skeptic_held``)."""
    from common import rung_policy
    from swarm import tasks as st
    key = rung_policy.repo_key(work)
    for rep in st._round_facts(run, rnd, st.REPORT_KIND):
        if rep.get("flow") != product.FLOW:
            continue
        held = product.skeptic_held(_list(rep.get("findings")), decisions)
        if held is not None:
            rung_policy.record(key, role="review", kind=str(rep.get("kind") or "item"),
                               rung=int(rep.get("reviewRung") or 0), ok=held, item=str(rep.get("item")), run=run)


def item_prep(charter: dict, work: str, *, review_top: int) -> dict:
    """What ``swarm_item_prep`` hands a product lens and its skeptic (``product.prep``)."""
    return product.prep(charter, review_top=review_top)
