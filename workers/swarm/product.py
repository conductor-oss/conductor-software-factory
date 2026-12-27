"""The product workflow's own tasks (common/product.py is their logic, docs/PRODUCT.md the design).

A product run works in one tree, its clone (`setup.output.workdir`). Its lenses research, sketch and critique there,
and its commits hold only the `product/` folder (and the domain marker under `.cc/product/`). It builds nothing and
tests nothing: build and QA are other teams.
"""
from __future__ import annotations

import json
import os

from conductor.client.worker.worker_task import worker_task

from common import git, product, product_v2
from common.results import fail, ok

HEAD_FILE = os.path.join(".cc-cache", "product-head")
ROUND_KIND, PLAN_KIND = "product_round", "product_plan"
IGNORED = "node_modules/\n*.log\n.DS_Store\n"
MAX_HANDOVER_BYTES = 2 * 1024 * 1024   # a hand-over is documents and mocks; bigger files are generated data

# What a product team looks at when its lead named nothing: research first, then the bar and the sketch; for a product
# that exists, people using it.
FIRST_CHARTERS = [
    {"id": "research", "title": "Who it is for and what the best one does", "lens": "research", "dependsOn": [],
     "brief": "Work out the users, their jobs and the thesis of the best product of this kind."},
    {"id": "bar", "title": "The bar: journeys and sample data", "lens": "analyst", "dependsOn": ["research"],
     "brief": "Write the journeys that decide whether this product is good, and realistic sample data."},
    {"id": "sketch", "title": "The experience sketch", "lens": "design", "dependsOn": ["research"],
     "brief": "Sketch the experience of each journey before anything is built."},
]
EXISTING_CHARTERS = [
    {"id": "use", "title": "Use it as its main persona", "lens": "persona", "dependsOn": [],
     "brief": "Do the main persona's real jobs with the product as it is, with realistic data; time and screenshot them."},
    {"id": "usability", "title": "Where it slows users down", "lens": "usability", "dependsOn": [],
     "brief": "Walk every journey looking for friction, missing states and accessibility problems."},
    {"id": "health", "title": "What will hurt users soon", "lens": "technical", "dependsOn": [],
     "brief": "Measure speed at realistic sizes, data safety, setup and security basics."},
]


# A product review with no charter of its lead's: the product as a whole, side by side in one wave (common/product.py
# REVIEW_GUIDE). Run R130's four sides (journeys, friction, screens, API) judged no screen beside another, nor
# what the product is to a newcomer, nor how its design is built.
REVIEW_CHARTERS = [
    {"id": "journeys", "title": "Every journey on the real product", "lens": "functional", "dependsOn": [],
     "brief": "Run every journey of the bar on the running product with the sample data; pass or fail against its threshold."},
    {"id": "first-look", "title": "What it is to a newcomer", "lens": "narrative", "dependsOn": [],
     "brief": "A blind first look, then its story, its promise and its point of view."},
    {"id": "experience", "title": "Where it slows users down", "lens": "usability", "dependsOn": [],
     "brief": "Walk every journey for friction, missing states, accessibility and mobile width."},
    {"id": "rendering", "title": "How it renders and feels", "lens": "rendering", "dependsOn": [],
     "brief": "A throttled cold load, interaction feel, stress and failure paths, each measured."},
    {"id": "screens", "title": "Every screen against its mock and the theme", "lens": "ui-review", "dependsOn": [],
     "brief": "Compare each screen with its mock and the UX theme, light and dark."},
    {"id": "coherence", "title": "Does it hold together", "lens": "coherence", "dependsOn": [],
     "brief": "Inventory every component across the product; its patterns, colour and words."},
    {"id": "design-code", "title": "The design as the code builds it", "lens": "design-code", "dependsOn": [],
     "brief": "Tokens, leftover CSS, component reuse, semantics and dark mode, each at its file and line."},
    {"id": "api", "title": "The API as a developer meets it", "lens": "api-review", "dependsOn": [],
     "brief": "Review and call the API (or CLI) against its contract: shapes, errors, validation, the first call."},
]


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
        fallback = REVIEW_CHARTERS if _review(i) else EXISTING_CHARTERS if plan.get("existing") else FIRST_CHARTERS
        items = product.charters(plan, origin="plan") or product.charters({"charters": fallback}, origin="plan")
        if product_v2.enabled(i):
            items = product_v2.assignments(plan, "plan", _review(i))
            if not items:
                raise ValueError("Product v2 planner returned no assignments")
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
        v2 = product_v2.enabled(i)
        gaps, evidence = [], {}
        if v2:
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
        nxt = [] if outcome["stop"] else product.charters(ev, origin=f"round-{rnd}")
        if v2 and not outcome["stop"]:
            nxt = product_v2.assignments(ev, f"round-{rnd}", reviewing)
        if owed and not outcome["stop"]:
            nxt += product.reopened_charters(team_board.reopened_by_people(team_board.fold_board(run)),
                                             chartered={x["id"] for x in nxt}, origin=f"reopened-{rnd}")
        if screen_problems and not outcome["stop"]:
            nxt.append(product.stamp({"id": "screens-contract", "lens": "design", "title": "Make the screens and the bar a contract",
                                      "brief": "Fix these so the build and QA can read the hand-over by code:\n"
                                               + "\n".join(f"- {p}" for p in screen_problems[:40])}, origin=f"screens-{rnd}"))
        if v2:
            for item in nxt:
                if not item.get("productV2"):
                    item.update(productV2=True, execution="prototype" if item["lens"] == "design" else "repository")
            if not reviewing:
                nxt = product_v2.with_browser(nxt, f"round-{rnd}")
        if reviewing:
            nxt = [product.as_review(x) for x in nxt]
        if outcome["stop"]:
            product.write_text(work, product.REPORT_MD, product.render_readme(
                work, request=request, why=outcome["why"], spent=spent, ceiling=ceiling))
            if v2:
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
