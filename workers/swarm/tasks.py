"""Workers of the ``swarm`` workflow. Each is plumbing: no policy, no classification of failures."""
from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import math
import os
import re
import shlex
import shutil
import sys
import threading
import time

from conductor.client.worker.worker_task import worker_task

from common.plan_effort import EFFORTS as PLAN_EFFORTS
from swarm.verify import RISK
from common import check_outcomes as verification
from common import experience, git, retrospective
from common.pr_description import CHANGE_NOTE_SCHEMA, change_note
from common import polling as _polling
from common import templating as _templating
from common.results import fail, ok, wait

log = logging.getLogger("coding-harness.workers.swarm")

CLONES = ".cc-worktrees"
STALL_AFTER_S = 300

# Swarm agents own their git: they commit, rebase and resolve conflicts themselves. They never push,
# never escalate privileges. Only the planning leads get product research tools (swarm.json).
SWARM_ALLOWED_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep", "Bash", "TodoWrite"]
SWARM_DISALLOWED_TOOLS = ["WebSearch", "WebFetch", "Bash(git push*)", "Bash(sudo *)"]

ITEMS_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "title": {"type": "string"}, "brief": {"type": "string"},
            "kind": {"type": "string"}, "rung": {"type": "integer"},
            "dependsOn": {"type": "array", "items": {"type": "string"}},
            # The paths this item may write beyond its own code: a design item's document and stubs, or one
            # of the lead's files the lead hands to this item (swarm/team.py).
            "owns": {"type": "array", "items": {"type": "string"}},
            # The earlier items this one redoes or fixes: their reviews accepted work that was not finished.
            "replaces": {"type": "array", "items": {"type": "string"}},
            # The red checks and screens (ids) this item makes green: the harness hands out every red no item names.
            # An item with `fixes` is a fix: a round of fixes is measured incrementally (swarm/measure.py round_built).
            "fixes": {"type": "array", "items": {"type": "string"}},
            # The checks (ids) this item's work drives: their scripts are in its agent's starting pack. In run
            # R259, 7 of the implementers' 20 read-only reads were the check scripts of their part.
            "checks": {"type": "array", "items": {"type": "string"}},
            # The one small item that writes a compiled project's module file and shared core types: every other
            # build item of its round waits for it (_dispatch).
            "core": {"type": "boolean"}},
            "required": ["id", "title", "brief", "kind", "rung", "dependsOn"]}},
    },
    "required": ["items"],
}
from common.permissions import SCHEMA as _PERMISSIONS_SCHEMA  # noqa: E402

WORK_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}, "done": {"type": "boolean"},
                   "files": {"type": "array", "items": {"type": "string"}},
                   "blockers": {"type": "array", "items": {"type": "string"}},
                   "lessons": {"type": "array", "items": {"type": "string"}},
                   # What the agent needed and was refused (docs/PERMISSIONS.md), instead of retrying it.
                   "permissions": _PERMISSIONS_SCHEMA,
                   # A finding of the run's review skill it was handed and holds to be wrong: left unchanged, with the
                   # evidence. The lead rules on it at its round review (common/skill_review.py); the agent never does.
                   "disputes": {"type": "array", "items": {"type": "object", "properties": {
                       "id": {"type": "string"}, "reason": {"type": "string"}}, "required": ["id", "reason"]}}},
    "required": ["summary", "done", "files"],
}
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {"accepted": {"type": "boolean"}, "notes": {"type": "string"},
                   "fixed": {"type": "array", "items": {"type": "string"}}},
    "required": ["accepted", "notes", "fixed"],
}


def build_review_schema(item):
    # One key per assigned check. A reviewer inventing a name per assertion cannot bind its
    # evidence to the measured command. An empty citation explicitly requests integration review.
    citation = {"type": "object", "properties": {"assertion": {"type": "string"}, "counterexample": {"type": "string"}},
                "required": ["assertion", "counterexample"]}
    names = sorted(set(item.get("checks") or []) | set(item.get("fixes") or []))
    coverage = {"type": "object", "properties": {name: citation for name in names},
                "required": names, "additionalProperties": False}
    return {**REVIEW_SCHEMA, "required": [*REVIEW_SCHEMA["required"], "coverage", "risks"],
            "properties": {**REVIEW_SCHEMA["properties"], "coverage": coverage, "risks": {"type": "array", "items": RISK}}}


ROUND_KIND, REPORT_KIND, CLAIM_KIND = "swarm_round", "swarm_report", "swarm_claim"
MAX_ITEM_WAITS = 2   # attempts an item may spend saying it waits on a sibling, beside its reworks
GATE_KIND = "swarm_gate"
INTERMITTENT_KIND = "swarm_intermittent"  # checks that failed once and passed when run again (swarm_measure)
# A build item its review does not accept goes straight back to an agent, one rung up, up to
# this many times in its round, instead of waiting for the round review (run R271: items sat stuck 7-9 min).
MAX_ITEM_REWORKS = 1  # a rejected item is reworked once in its round; failing that, the lead's review decides. Two
# reworks, each a rung higher, made an item take three build sessions and reviews (the third on the slowest model):
# run face0176's fidelity-gate ran 25 minutes for one item, and items took tens of minutes (2026-12-03).
# An item its agent could not finish because another item of the round has not landed yet is waiting, not stuck: it
# restarts on the same rung the moment that item is accepted (run R215: four of five climbs were agents waiting on
# a sibling's code, and the stronger rung did nothing the landed sibling did not).
AUTHOR_MIN_USD = 1.5
# Integrating a round is the same job whatever the repository: the round review's ladder learns across
# all of them (every run of a request in a fresh folder would otherwise start from nothing).
ROUND_REVIEW_REPO = "*any repository*"
# The architect's plan: the items, and the acceptance checks it decided on, each written afterwards by
# its own author session (planning took 17+ minutes when one session also wrote every check).
from common import csf_home, stacks as _stacks_mod

_STACKS_FIELD = {"type": "array", "items": {"type": "string", "enum": _stacks_mod.ids()}}
# The kind of product a run builds, in one word ("crm", "redis", "todo"): what its retrospective files the lessons of
# building this kind of product under, and every later run on this tree, or asking for this kind of product, reads.
_DOMAIN_FIELD = {"type": "string"}
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        **ITEMS_SCHEMA["properties"],
        "domain": _DOMAIN_FIELD,
        "experience": experience.SCHEMA,
        "appType": {"type": "string", "enum": ["mobile", "website", "webapp", "frontend", "api", "pipeline", "distributed",
                                               "library", "agent", "service", "cli", "desktop"]},
        "checks": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "file": {"type": "string"}, "command": {"type": "string"},
            "scenario": {"type": "string", "description": "Public invocation, inputs, exact expected output and "
                                                          "a contrasting input and result where applicable."},
            "fixCommand": {"type": "string"},
            # The OpenSpec scenarios this check proves (by name); empty without an OpenSpec spec.
            "covers": {"type": "array", "items": {"type": "string"}},
            # The journeys of the product's bar this check proves (ids of product/journeys.json).
            "journeys": {"type": "array", "items": {"type": "string"}},
            # The check that runs the project's own tests, when the person asked for them (projectTests).
            "projectTests": {"type": "boolean"},
            # What it tests (swarm/spec.py LEVELS): a build's are unit, integration and one smoke per platform;
            # a full journey on a device or in a browser (e2e) is QA's.
            "level": {"type": "string", "enum": ["unit", "integration", "smoke", "e2e"]},
            # The lead wrote this check's script itself, at `file` (a few lines: one command and what it must print):
            # it gets no author session.
            "written": {"type": "boolean"}},
            "required": ["id", "file", "command", "scenario", "covers", "level"]}},
        # The level of each check the repository already has that has none yet.
        "checkLevels": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "level": {"type": "string", "enum": ["unit", "integration", "smoke", "e2e"]}},
            "required": ["id", "level"]}},
        # Checks the repository already has that this request makes wrong or obsolete.
        "retireChecks": {"type": "array", "items": {"type": "string"}},
        # Journeys of the product's bar this run does not build, each with why; every other journey has a check.
        "journeysOutOfScope": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "why": {"type": "string"}}, "required": ["id", "why"]}},
        # Every mock of a product hand-over (`product/ux/screens/`), the route that shows it and the items that build it:
        # the harness writes `.cc/screens.json`, the `screens-render` check shoots each, the round review compares.
        "screens": {"type": "array", "items": {"type": "object", "properties": {
            "mock": {"type": "string"}, "route": {"type": "string"}, "state": {"type": "string"},
            "viewport": {"type": "string", "enum": ["desktop", "mobile"]},
            "items": {"type": "array", "items": {"type": "string"}}, "skip": {"type": "string"}},
            "required": ["mock"]}},
        "spec": {"type": "object", "properties": {"kind": {"type": "string", "enum": ["tla", "openspec", "none"]},
                                                  "why": {"type": "string"}}, "required": ["kind", "why"]},
        "design": {"type": "object", "properties": {"docs": {"type": "array", "items": {"type": "string"}},
                                                    "why": {"type": "string"}}, "required": ["docs", "why"]},
        # The platform packs this request uses (common/stacks.py): their caches, hosts, tools and test limits.
        "stacks": _STACKS_FIELD,
        # A direct request the lead built itself in its planning session: what it built, in a sentence. The plan then has
        # no items (swarm/team.py `size`).
        "built": {"type": "string"},
        # Which independent verifiers look at the build once it is green (swarm/verify.py).
        "verification": {"type": "object", "properties": {"focuses": {"type": "array", "items": {"type": "string"}},
                                                          "risks": {"type": "array", "items": RISK},
                                                          "why": {"type": "string"}}, "required": ["focuses", "risks", "why"]},
        # Tests the person asked for are a deliverable of the project (team.tests_problems): where they go and the
        # command that runs them. The swarm's own acceptance checks are not these.
        "projectTests": {"type": "object", "properties": {"wanted": {"type": "boolean"}, "where": {"type": "string"},
                                                          "command": {"type": "string"}, "why": {"type": "string"}},
                         "required": ["wanted", "where", "command", "why"]},
    },
    "required": ["items", "checks", "retireChecks", "spec", "design", "stacks", "verification", "projectTests", "experience"],
}
# The lead's kickoff: the parts of the system, one architect each (swarm/team.py); none for a small change.
KICKOFF_SCHEMA = {
    "type": "object",
    "properties": {"team": {"type": "boolean"}, "why": {"type": "string"},
                   "spec": {"type": "object", "properties": {"kind": {"type": "string", "enum": ["tla", "openspec", "none"]},
                                                             "why": {"type": "string"}}, "required": ["kind", "why"]},
                   "stacks": _STACKS_FIELD,
                   "priorities": {"type": "string"},
                   "parts": {"type": "array", "items": {"type": "object", "properties": {
                       "id": {"type": "string"}, "title": {"type": "string"}, "brief": {"type": "string"},
                       "owns": {"type": "string"}},
                       "required": ["id", "title", "brief", "owns"]}},
                   "planEffort": {"type": "string", "enum": list(PLAN_EFFORTS)}},
    "required": ["team", "why", "spec", "stacks", "parts", "priorities", "planEffort"],
}
# What one part's architect reports: its design, and what it proposes the lead plan for its part.
DESIGN_SCHEMA = {
    "type": "object",
    "properties": {**WORK_SCHEMA["properties"],
                   "provides": {"type": "string"}, "requires": {"type": "string"},
                   "proposedItems": ITEMS_SCHEMA["properties"]["items"],
                   "proposedChecks": PLAN_SCHEMA["properties"]["checks"]},
    "required": ["summary", "done", "files", "provides", "requires", "proposedItems", "proposedChecks"],
}
# The lead's integration of a design team: decisions and CHANGES to the team's proposals, never a re-typed plan
# (integration took 9.4 of its minutes re-typing 41 item briefs and 39 checks the architects had proposed, run R063).
INTEGRATE_SCHEMA = {
    "type": "object",
    "properties": {
        "decisions": {"type": "string"},
        # In R146 the lead listed eight methods, but the client only looked up
        # several of them. Give each call to both the wiring item and the client.
        "publicClients": {"type": "array", "items": {"type": "object", "properties": {
            "item": {"type": "string"}, "check": {"type": "string"},
            "calls": {"type": "array", "items": {"type": "object", "properties": {
                "example": {"type": "string"}, "control": {"type": "string"}},
                "required": ["example", "control"]}}}, "required": ["item", "check", "calls"]}},
        # Missing pieces, one gap-filler architect each, non-overlapping (the lead's review finds them).
        "gaps": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "title": {"type": "string"}, "brief": {"type": "string"}, "owns": {"type": "string"}},
            "required": ["id", "title", "brief", "owns"]}},
        "dropItems": {"type": "array", "items": {"type": "string"}},
        "dropChecks": {"type": "array", "items": {"type": "string"}},
        "items": ITEMS_SCHEMA["properties"]["items"],
        "checks": PLAN_SCHEMA["properties"]["checks"],
        "domain": _DOMAIN_FIELD,
        **{k: PLAN_SCHEMA["properties"][k] for k in ("retireChecks", "checkLevels", "spec", "design", "stacks",
                                                     "verification", "projectTests", "screens", "experience", "appType")},
    },
    "required": ["decisions", "publicClients", "gaps", "dropItems", "dropChecks", "items", "checks", "retireChecks", "spec", "design",
                 "verification", "projectTests", "experience"],
}
EVALUATE_SCHEMA = {
    "type": "object",
    "properties": {"delivered": {"type": "boolean"}, "assessment": {"type": "string"},
                   "changeNote": CHANGE_NOTE_SCHEMA,
                   "risks": {"type": "array", "items": RISK},
                   **ITEMS_SCHEMA["properties"],
                   # Checks the lead rules invalid, each named in its assessment with why: dropped from the run's
                   # checks, so a run is never held INCOMPLETE by a check its lead judged wrong (run R275).
                   "retireChecks": {"type": "array", "items": {"type": "string"}},
                   # The requests the architect judges necessary; the run waits for each to be decided.
                   "permissions": _PERMISSIONS_SCHEMA,
                   # The lead's ruling on each finding of the run's required review skill (common/skill_review.py):
                   # fix (an item names it in `fixes`) or decline with the reason.
                   "findingRulings": {"type": "array", "items": {"type": "object", "properties": {
                       "id": {"type": "string"}, "ruling": {"type": "string", "enum": ["fix", "decline"]},
                       "reason": {"type": "string"}}, "required": ["id", "ruling", "reason"]}}},
    "required": ["delivered", "assessment", "items"],
}


def _mapping(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return {}
    return v if isinstance(v, dict) else {}


def _list(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return v if isinstance(v, list) else []


def _ladder_top(resolution, role: str = "code") -> int:
    """The highest rung of a role's ladder in the resolved model profile (0 when it has one tier)."""
    tiers = ((_mapping(resolution).get("roles") or {}).get(role) or {}).get("tiers") or []
    return max(len(tiers) - 1, 0)


def _ladder_text(resolution, role: str = "code") -> str:
    tiers = ((_mapping(resolution).get("roles") or {}).get(role) or {}).get("tiers") or []
    return "; ".join(f"rung {n}: {t.get('model')} at {t.get('effort') or 'default'} effort"
                     for n, t in enumerate(tiers) if isinstance(t, dict)) or "one rung"


def _history_text(repo: str) -> str:
    """What earlier runs on this repository measured, per kind of item and rung: done or not."""
    from common import rung_policy
    from common import blackboard as bb
    key = rung_policy.repo_key(repo)
    tally: dict[tuple[str, int], list[int]] = {}
    for f in bb.read_facts(rung_policy.OUTCOME_RUN, kind=rung_policy.OUTCOME_KIND):
        d = _mapping(f.get("data"))
        if d.get("repo") == key and d.get("role") == "code" and rung_policy.agent_fixable(d.get("cause")):
            done, total = tally.setdefault((str(d.get("kind")), int(d.get("rung") or 0)), [0, 0])
            tally[(str(d.get("kind")), int(d.get("rung") or 0))] = [done + bool(d.get("ok")), total + 1]
    if not tally:
        return "No earlier runs on this repository."
    return "\n".join(f"- {kind} items on rung {rung}: {done} of {total} done in one session"
                     for (kind, rung), (done, total) in sorted(tally.items()))


def _verify_history_text(repo: str) -> str:
    """How the lead's rulings went for each verifier on this repository: findings fixed of those raised.
    A verifier whose findings this repository keeps rejecting is noise here; the lead skips it."""
    from common import rung_policy
    from common import blackboard as bb
    key = rung_policy.repo_key(repo)
    tally: dict[str, list[int]] = {}
    for f in bb.read_facts(rung_policy.OUTCOME_RUN, kind=rung_policy.OUTCOME_KIND):
        d = _mapping(f.get("data"))
        if d.get("repo") == key and d.get("role") == "verify":
            fixed, total = tally.get(str(d.get("kind")), [0, 0])
            tally[str(d.get("kind"))] = [fixed + bool(d.get("ok")), total + 1]
    if not tally:
        return "No verifier has looked at this repository before."
    return "\n".join(f"- {focus}: {fixed} of {total} standing findings were fixed (the rest deferred or rejected)"
                     for focus, (fixed, total) in sorted(tally.items()))


def _domains(granted: list, work: str = "") -> list[str]:
    """The hosts a session may reach: the harness's defaults, the package hosts of the run's platform packs
    (common/stacks.py) and what an approver granted."""
    from common import stacks
    from common.allowed_domains import DEFAULT_ALLOWED_DOMAINS
    packs = stacks.hosts(stacks.chosen(work)) if work else []
    return sorted(set(DEFAULT_ALLOWED_DOMAINS) | set(packs) | set(granted or []))


def _granted(run: str, work: str = "") -> dict:
    """What approvers and the policy granted the run, for the round review's session."""
    from common import permissions
    g = permissions.grants(run) if run else {"writableRoots": [], "allowedDomains": [], "text": "(none)"}
    return {"writableRoots": g["writableRoots"], "allowedDomains": _domains(g["allowedDomains"], work),
            "permissions": g["text"]}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40] or "work"


def _ref(text: str) -> str:
    """A task-name part for an id: its slug, and when that had to be cut, a short hash of the whole id, so two ids
    sharing their first 40 characters never get one name (Conductor refuses a fork that repeats one: two check
    authors `author_check_primary-dashboard-design-primary-dashboa`)."""
    full = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-") or "work"
    if len(full) <= 40:
        return full
    import hashlib
    return full[:33].rstrip("-") + "-" + hashlib.sha1(str(text).encode()).hexdigest()[:6]


def _restore_harness_files(work: str, repo: str, ref: str, *, keep_qa=False) -> str:
    """A follow-up on a pull request starts from the pull request's head, which carries no harness files
    (publishing leaves them out); bring back the previous run's ``.cc/`` and repository memory from the
    full commit it kept (``restoreHarnessFrom``), so its spec, checks and adapter carry on."""
    if not ref:
        return ""
    git.git(work, "fetch", "--quiet", "--no-tags", repo, ref)
    for path in HARNESS_PATHS:
        if git.git(work, "cat-file", "-e", f"FETCH_HEAD:{path}", check=False).code == 0:
            if keep_qa:
                # QA commits only its tests. Keep build inputs out of its index and preserve newer tests.
                git.git(work, "restore", "--source=FETCH_HEAD", "--overlay", "--worktree", "--", path, ":(exclude).cc/qa")
            else:
                git.git(work, "checkout", "FETCH_HEAD", "--", path)
    return git.git(work, "rev-parse", "FETCH_HEAD").stdout.strip()


# The coding factory's own files in a repository: specs, checks, adapters, the brief, repository memory.
HARNESS_PATHS = git.HARNESS_PATHS


@worker_task(task_definition_name="swarm_setup")
def swarm_setup(task):
    """A private clone of the repository for the run, so agents can commit inside their sandbox."""
    i = task.input_data or {}
    try:
        repo = os.path.abspath(str(i["repoPath"]))
        run_id = str(i.get("runId") or task.workflow_instance_id)
        git.ensure_ready(repo)
        git.exclude_path(repo, f"/{CLONES}/")
        work = os.path.join(repo, CLONES, f"swarm-{run_id}")
        # The console names the branch after the request (branchName); the run id keeps runs apart. A QA run
        # (``flow: "qa"``, common/qa.py) tests this code: its branch is ``qa/…`` and holds only ``.cc/qa``.
        flow = str(i.get("flow") or "").strip().lower()
        named = str(i.get("branchName") or "").strip().strip("/")
        # A product run (``flow: "product"``, common/product.py) keeps its branch as ``product/…``.
        # A deploy run (``flow: "deploy"``, common/deploy.py) keeps its packaging on ``deploy/…``.
        prefix = flow if flow in ("qa", "product", "deploy") else "swarm"
        branch = f"{named}-{run_id[:8]}" if named else f"{prefix}/{_slug(i.get('description') or 'work')}-{run_id[:8]}"
        original_branch = git.git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
        original_head = git.head(repo)
        from swarm import spec as spec_mod
        specs, design = spec_mod.spec_mode(i.get("specs")), spec_mod.design_mode(i.get("design"))
        merging: dict = {}
        if not os.path.isdir(os.path.join(work, ".git")):
            git.git(repo, "clone", "--quiet", "--no-local", repo, work)
            # startFrom names a ref in the repository the run starts from (a base branch's tip or a pull
            # request's head, fetched by intake); without it the run starts from the checkout's HEAD.
            start = str(i.get("startFrom") or "").strip()
            if start:
                git.git(work, "fetch", "--quiet", "--no-tags", repo, start)
                git.git(work, "switch", "-c", branch, "FETCH_HEAD")
            else:
                git.git(work, "switch", "-c", branch)
            if flow != "qa":
                _restore_harness_files(work, repo, str(i.get("restoreHarnessFrom") or "").strip())
            # An integration run (the console's "Resolve and merge"): the branch is merged in now, its conflicts left
            # for the team to resolve, and the run's first commit concludes the merge.
            if str(i.get("mergeBranch") or "").strip():
                merging = git.start_merge(work, repo, str(i["mergeBranch"]).strip(),
                                          keep_ours=str(i.get("mergeStrategy") or "").strip().lower() == "ours")
            if flow == "qa":
                # The tests earlier QA runs kept, so this one runs them first and adds only what is missing.
                from swarm import qa as qa_tasks
                qa_tasks.import_uncommitted(work, repo)
                qa_tasks.restore_kept(work, repo)

        from swarm import fix_targets
        if i.get("repair") is True or i.get("ciFailed") is True or int(i.get("ciRound") or 0) > 0:
            os.makedirs(os.path.dirname(os.path.join(work, fix_targets.REPAIR_MARKER)), exist_ok=True)
            with open(os.path.join(work, fix_targets.REPAIR_MARKER), "w", encoding="utf-8") as fh:
                fh.write("Targeted local verification\n")
        from common import github_attachments
        from common import request_images
        request_images.materialize(work, i.get("descriptionImages"))
        attachments = github_attachments.materialize(work, i.get("attachments"))
        if flow != "qa" and os.path.isfile(os.path.join(work, ".cc", "qa", "app.json")):
            # A build on code a QA run tested (a fix run, started from its report) proves its fixes with QA's own
            # tests, through QA's own runner, against its working tree (`qa-run --tree`).
            from swarm import qa as qa_tasks
            qa_tasks.install_runner(work)
        # Moving a legacy spec folder is a change to the tree: a build run commits it, a QA run changes nothing.
        migrated = False if specs == 'none' or flow in ("qa", "product", "deploy") else spec_mod.migrate_legacy(work)
        # The app template the person chose, or the one the tree already carries (common/app_templates.py): a build
        # writes it in (and, into a tree with no code yet, its scaffold); a product run writes only its rules and
        # design, for the mocks and the build after it; QA and deploy read it and change nothing.
        from common import app_templates, ux_themes
        is_build = flow in ('', 'build', 'swarm')
        auth_enabled = is_build and str(i.get('authentication')).lower() == 'true'
        selected = i.get('template')
        if auth_enabled and not selected and not app_templates.in_tree(work) and not app_templates.has_code(work):
            selected = 'webapp-django'
        template = app_templates.resolve(work, selected)
        if is_build and template and template['type'] == 'library':
            specs = 'none' if specs == 'auto' else specs
            design = 'none' if design == 'auto' else design
        # The UX theme (common/ux_themes.py): the one chosen when the project started, else the one the tree already
        # wears (a product hand-over's), else the template's; a product run with none designs in Material 3.
        chosen = str(i.get("theme") or "").strip()
        theme = ux_themes.resolve(work, chosen or None) if chosen or ux_themes.in_tree(work) else None
        template_applied: dict = {}
        # A template and a theme belong to a NEW project only (the operator's rule, 2026-11-28): for code that exists
        # the console shows no choice, and setup writes nothing into the tree, it only reads the template and theme the
        # tree already carries, for the prompts and the template check. A choice that reaches it anyway is refused.
        new_project = not app_templates.has_code(work)
        if template and not new_project:
            refused = app_templates.refusal(work, template["id"])
            if refused:
                raise ValueError(refused)
        if theme and not new_project:
            refused = ux_themes.refusal(work, theme["id"])
            if refused:
                raise ValueError(refused)
        # The first run on a new project, whatever its kind (build or product), lays down the starter
        # project below: the template's rules and theme here, its scaffold after the run's git identity is set.
        if flow not in ("qa", "deploy") and new_project:
            if template:
                # The rules first; the scaffold is laid down, installed, checked and committed at the end of setup
                # (scaffold_project), without a model.
                template_applied = app_templates.stamp(work, template, checks=flow != "product", theme=theme)
            else:
                # Material 3 is the default design language of a NEW product only: code that exists and wears no theme
                # keeps none. Giving it the default broke product review R130 of blogs/cms: the new-project rule
                # refused it, and setup failed on every retry.
                theme = theme or ux_themes.resolve(work, None, default=ux_themes.DEFAULT if flow == "product" else "")
                if theme:
                    ux_themes.apply(work, theme)
        worn = ux_themes.resolve(work, None) if ux_themes.in_tree(work) else None
        from common import product as product_mod
        review_guide = (product_mod.REVIEW_GUIDE if flow == "product"
                        and str(i.get("review") or "").strip().lower() in ("true", "1", "yes") else "")
        # The run's skills, settled once. A link is fetched and its skills installed here, and the sessions are handed
        # their names. A run can give a role its own skills and require one of it (common/skills.py plan): every name
        # any role is given is settled here, and each session takes its role's. A name nobody installed stops the run
        # here rather than quietly running without it.
        from common import skills as skills_mod
        skill_plan, fetched = skills_mod.requested_plan(i.get("skills"))
        wanted = skills_mod.plan_names(skill_plan)
        found = skills_mod.discover(work)
        chosen, _ = skills_mod.choose(found, wanted)
        named = [e["name"] for es in skill_plan.values() for e in es if e["name"].lower() != "all"]
        have_names = {s.name for s in found}
        missing = [n for n in dict.fromkeys(named) if n not in have_names]
        if missing:
            installed = ", ".join(sorted(have_names)) or "none"
            raise ValueError(f"skill(s) not installed on this worker: {', '.join(missing)} (installed: {installed}). "
                             "To have the harness install one, name the GitHub repository that holds it instead: "
                             "https://github.com/owner/name")
        # A skill the run names that is too large to copy stops it too, under "all" as well: a required one left out
        # was still required, so each try of the session that needed it was refused for not applying it.
        left_out = [s.name for s in chosen if skills_mod.too_large(s)]
        too_big = [n for n in left_out if n in named]
        if too_big:
            raise ValueError(f"skill(s) over {skills_mod.MAX_SKILL_BYTES // 2**20} MB, not copied: {', '.join(too_big)}")
        chosen = [s for s in chosen if s.name not in left_out]
        from swarm import team as team_mod
        from swarm import verify as verify_mod
        architects, verifiers = team_mod.architects_mode(i.get("architects")), verify_mod.verifiers_mode(i.get("verifiers"))
        have = spec_mod.existing_kind(work)
        existing_checks, design_docs = spec_mod.read_checks(work), spec_mod.design_docs(work)
        guide = spec_mod.plan_guide(specs, design, have, existing_checks, design_docs)
        # R053 built the SDK twice in planning despite required design docs.
        # Planning never writes the product, even for a one-item change.
        plan_schema = PLAN_SCHEMA
        if is_build:
            plan_schema = {**PLAN_SCHEMA, "properties": {
                k: v for k, v in PLAN_SCHEMA["properties"].items() if k != "built"}}
            guide["designGuide"] = (
                f"Required settings (design={design}, specs={specs}, verifiers={verifiers}). "
                "Direct build is unavailable. Plan the implementation as an item and leave product code "
                "to its owner. Honor the settings below. " + guide["designGuide"])
        if is_build and existing_checks:
            from common import context_pack
            guide["existingChecks"] += context_pack.check_driver_evidence(work, existing_checks)
        prior_run = str(i.get("continueFrom") or "").strip()
        warmed, previous_measure, resume_brief, earlier = _warm_from(
            prior_run, work, for_qa=flow == "qa", include_requests=is_build or flow == "qa")
        if flow == "qa":
            ref = i.get("restoreHarnessFrom") or earlier.get("pendingQA", {}).get("harness") or ""
            earlier["qaHarness"] = _restore_harness_files(work, repo, str(ref).strip(), keep_qa=True)
        if flow != "qa" and earlier.get("kind") == "qa" and earlier.get("commit"):
            # A run on what a QA run found proves its fixes with THAT run's tests, whatever commit it starts on. The
            # console starts it in the main checkout once QA's branch's changes are there, and QA's branch changes
            # only `.cc/qa/`, a harness folder that check leaves out: fix run R014 started on master without one
            # of QA's tests, and its five checks never ran in six rounds. Here, not at the clone: a retried setup
            # does it again.
            from swarm import qa as qa_tasks
            qa_tasks.restore_kept(work, repo, earlier["commit"])
            qa_tasks.install_runner(work)
        if str(i.get("continueFrom") or "").strip() and str(task.workflow_instance_id or ""):
            seed_from(str(i.get("continueFrom")).strip(), str(task.workflow_instance_id))
        # A run resumes only a build: a fix run started from a QA run, a product hand-over or a deploy plans its own
        # work. Every continuation gets the earlier run in its starting pack (common/context_pack.py since_part).
        resume = _resume_phase(work, i if earlier.get("kind") in ("", "swarm") else {**i, "continueFrom": ""})
        resume_items = _unfinished_items(str(i.get("continueFrom") or "").strip()) if resume == "build" else []
        # One small completion before planning: the plan's effort, whether a team is needed at all, and what the plan
        # is given: the stacks, the spec kind and the skills the request uses (common/plan_effort.py). What a person
        # chose (a spec kind, a named skill) is never trimmed; a failed judgement gives everything, as before.
        from common import plan_effort
        all_skills = skill_plan.get(skills_mod.ANY) and any(e["name"].lower() == "all" for e in skill_plan[skills_mod.ANY])
        judged = (plan_effort.before_planning(i, work, str(i.get("description") or ""), run_id,
                                              skills=[(s.name, s.description) for s in chosen if s.name not in named]
                                              if all_skills else None)
                  if is_build and resume != "build" else {})
        # R001 introduced a new TLA+ proof on a follow-up with no existing
        # model. Effort can increase without changing the prior spec contract.
        spec_reason = str(judged.get("why") or "").strip()
        if is_build and resume == "plan" and existing_checks and specs == "auto" and not have:
            judged["spec"] = "none"
            spec_reason = ("Follow-up on delivered code without a generated spec. Preserve that choice unless the "
                           "current request explicitly asks for a spec.")
        if all_skills and isinstance(judged.get("skills"), list):
            chosen = [s for s in chosen if s.name in named or s.name in judged["skills"]]
        if judged.get("spec") and specs == "auto" and not have:
            guide["specGuide"] = spec_mod.judged_guide(judged["spec"], spec_reason)
            _write_cache(work, spec_mod.SPEC_RULES_REL, spec_mod.CHOICE_GUIDE.format(
                tla=spec_mod.TLA_GUIDE, openspec=spec_mod.OPENSPEC_GUIDE))
        detected = _stacks_mod.detect(work)
        # QA tests code that exists: its stacks are the tree's.
        only = judged.get("stacks") if isinstance(judged.get("stacks"), list) else (detected if flow == "qa" and detected else None)
        if only is not None:
            _write_cache(work, _stacks_mod.RULES_REL, _stacks_mod.guide(detected, i.get("mobilePlatform")))
        if earlier:
            from common import context_pack
            os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
            with open(os.path.join(work, context_pack.EARLIER_REL), "w", encoding="utf-8") as fh:
                json.dump(earlier, fh, indent=1)
        given = context_files(i.get("contextFiles"))
        if given:
            from common import context_pack
            os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
            with open(os.path.join(work, context_pack.CONTEXT_FILES_REL), "w", encoding="utf-8") as fh:
                json.dump(given, fh, indent=1)
        for key in ("user.name", "user.email"):
            value = git.git(repo, "config", key, check=False).stdout.strip()
            git.git(work, "config", key, value or ("conductor-swarm" if key == "user.name" else "swarm@localhost"))
        # The starter project: the first run on a new project with a template copies the template's scaffold (code,
        # styles, theme, tests), runs its own check once and commits it, before any agent works. Every later run then
        # finds it in the tree. Only the build workflow had this step, and a product run was excluded from it: product
        # R044 was started on webapp-nextjs with noir, its hand-over kept only product/, and build R250 made a
        # React and Vite app with 15 lines of its own CSS (UI template RCA, 2026-11-30).
        scaffolded: dict = {}
        if is_build and auth_enabled:
            from common import build_intake
            if not new_project or not template:
                build_intake.enable_auth(work, template)

        if template and new_project and flow not in ("qa", "deploy"):
            scaffolded = scaffold_project(work, new_project=True, project=os.path.basename(repo.rstrip(os.sep)), authentication=auth_enabled)
        if is_build and template and (auth_enabled or os.path.isfile(os.path.join(work, '.app-template/oidc-enabled'))):
            from common import auth_gateway
            auth_gateway.remember(work, run_id, template['id'])
            guide['specGuide'] += ('\nKeep the managed login launcher, gateway and auth_config.md. Never replace them '
                                   'with direct dev servers. Docker is required. Local Dex prompts for the email and '
                                   'password described in auth_config.md. Never log or commit credentials.')
        resolution = i.get("modelResolution") or {}
        route = team_mod.planning_route(architects, design, resume, established=is_build and not new_project
                                        and bool(have and existing_checks) and specs in ("auto", have)
                                        and "design/architecture.md" in design_docs
                                        and os.path.isfile(os.path.join(work, ".cc", "design.md")))
        if route == "team" and architects == "auto" and design == "auto" and judged.get("team") is False:
            route = "solo"
        efforts = plan_effort.stages(judged, new_project=new_project, team=route == "team")
        # A solo architect can still need the initial reasoning pass (R097).
        # Keep the original designer cap even when taking the kickoff branch.
        designers = architects if route == "team" else 1
        if is_build and efforts["initial"]:
            route = "team"
        if not is_build or new_project or route != "team":
            judged.pop("reads", None)
        readers = _reader_tasks(i, work, run_id, judged.get("reads") or [])
        readers["allowReadPlan"] = bool(not have and not attachments and design != "always"
                                        and (specs == "none" or (specs == "auto" and judged.get("spec") == "none")))
        return ok(task, {**readers, "workdir": work, "branch": branch, "base": git.head(work), "merge": merging,
                         "originalBranch": original_branch, "originalHead": original_head,
                         "ladder": _ladder_text(resolution), "maxRung": _ladder_top(resolution),
                         "history": _history_text(repo), "specs": specs, "design": design,
                         "existingSpec": have, "migratedSpec": migrated, **guide,
                         "attachments": attachments,
                         "skills": skills_mod.compact(skill_plan, [s.name for s in chosen]), "skillsLeftOut": left_out,
                         "skillsInstalled": fetched,
                         "architects": architects, "verifiers": verifiers, "teamGuide": team_mod.team_guide(architects), "kickoffGuide": team_mod.kickoff_guide(designers),
                         "stacksGuide": _stacks_mod.guide(detected, i.get("mobilePlatform"), only)
                                        + app_templates.guide(template) + ux_themes.guide(worn)
                                        + str(scaffolded.get("stacksGuide") or ""),
                         "theme": worn["id"] if worn else "",
                         # A product review (common/product.py REVIEW_GUIDE): what the product lead's plan and review read.
                         "reviewGuide": review_guide,
                         "template": {"id": template["id"], **template_applied} if template else {},
                         "scaffold": {k: v for k, v in scaffolded.items() if k != "stacksGuide"},
                         # A resumed build's first round: the earlier run's unfinished items, not an empty round.
                         "resumeItems": resume_items,
                         # A QA run on code an earlier QA run planned: that plan, and no planning session (swarm/qa.py).
                         **_qa_plan_reuse(work, flow, i, earlier),
                         # The kickoff chooses a team run's spec: it is given the judgement the plan is given. Engine
                                         # run R211 was judged tla and its kickoff, told only the general rule, chose none.
                                         "specChoice": ({"tla": 'The person asked for a TLA+ spec: return spec.kind "tla".',
                                         "openspec": 'The person asked for an OpenSpec spec: return spec.kind "openspec".',
                                         "none": 'The person asked for no spec: return spec.kind "none".'}.get(specs)
                                        or (f'Judged from the request before planning: spec.kind "{judged["spec"]}"'
                                            f' ({spec_reason}). Keep it unless what you find in '
                                            'the repository says otherwise.' if judged.get("spec") and not have else "")
                                        or plan_effort.SPEC_CHOICE),
                         "verifyGuide": verify_mod.plan_guide(verifiers), "verifyHistory": _verify_history_text(repo),
                         "precedence": team_mod.PRECEDENCE,
                         # The rules for writing a check, given to everyone who writes one (the lead's plan, its review,
                         # a check author). Only the authors had them when the lead began writing its own checks: run
                         # R121's lead wrote 24, nine of them against a server nobody started (ECONNREFUSED in every
                         # measurement, 2026-12-21), the PORTS rule never in its prompt.
                         "checkRules": _templating.render_default("check_rules", {}), "schemas": {
            "items": ITEMS_SCHEMA, "plan": plan_schema, "work": WORK_SCHEMA, "evaluate": EVALUATE_SCHEMA,
            "rule": _rule_schema(), "kickoff": KICKOFF_SCHEMA, "integrate": INTEGRATE_SCHEMA},
            "team": route, "designArchitects": designers, "efforts": efforts, "judged": judged,
            "resume": resume,
            "resumeNote": (RESUME_NOTE + ("\n\n" + resume_brief if resume_brief else "")) if resume == "build" else "",
            "warmed": warmed, "previousMeasure": previous_measure,
            "allowedTools": SWARM_ALLOWED_TOOLS, "disallowedTools": SWARM_DISALLOWED_TOOLS},
            [f"[swarm_setup] {work} on {branch}; architects: {architects}; verifiers: {verifiers}; "
             f"skills: {', '.join(s.name for s in chosen) or 'none'}"
             + "".join(f"; installed from {f['link']} at {f['commit'][:8]}: {', '.join(f['names'])}" for f in fetched)
             + (f"; left out (over {skills_mod.MAX_SKILL_BYTES // 2**20} MB): {', '.join(left_out)}" if left_out else "")])
    except Exception as e:  # noqa: BLE001
        from swarm.qa_scope import ScopeError
        return fail(task, "swarm_setup", e, terminal=isinstance(e, ScopeError))


_CC_PATH = re.compile(r"(?<![\w$/.-])((?:[\w.-]+/)*\.cc/[\w./-]+\.[A-Za-z0-9]+)")


def _tree_files(work: str) -> list[str]:
    """The project's files, tracked or not (the lead's new scenarios are not committed yet)."""
    from common import git
    listed = git.git(work, "ls-files", "-co", "--exclude-standard", check=False)
    if listed.code == 0:
        return [f for f in listed.stdout.splitlines() if f]
    skip = {".git", "node_modules", ".cc-cache", ".cc-worktrees"}
    out = []
    for root, dirs, files in os.walk(work):
        dirs[:] = [d for d in dirs if d not in skip]
        out += [os.path.relpath(os.path.join(root, f), work).replace(os.sep, "/") for f in files]
    return out


def missing_parts(work: str, script: str, tree: list[str]) -> list[str]:
    """The `.cc/` files a check's script runs that are not in the tree. A lead writes only `.cc/` and `design/` while it
    plans, so a script that runs a scenario it did not write is not written: run R300's lead marked ten wrappers
    written whose `.cc/scenarios/*.ts` did not exist, no author was started, nine checks were red with "Cannot find
    module", and a second round of seven items wrote them."""
    try:
        with open(os.path.join(work, script), encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    names = {m.group(1) for m in _CC_PATH.finditer(text)} - {script}
    return sorted(n for n in names if not n.startswith(".cc-cache") and n.split("/")[-1] != os.path.basename(script)
                  and not any(f == n or f.endswith("/" + n) for f in tree))


def _write_cache(work: str, rel: str, text: str) -> None:
    """A reference a session reads only when it needs it (the rules of what it was not given), kept out of git."""
    path = os.path.join(work, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _start_order(items: list[dict], deps: dict, team_mod) -> list[dict]:
    """The order items take free slots in: design items, then the items most others wait on (directly or not), then
    the plan's order."""
    waiting_on: dict[str, int] = {}
    for iid in deps:
        seen, frontier = set(), set(deps[iid])
        while frontier:
            seen |= frontier
            frontier = {d for f in frontier for d in deps.get(f, [])} - seen
        for d in seen:
            waiting_on[d] = waiting_on.get(d, 0) + 1
    rank = {it["id"]: n for n, it in enumerate(items)}
    return sorted(items, key=lambda x: (not team_mod.is_design(x), -waiting_on.get(x["id"], 0), rank[x["id"]]))


def _graph(items: list[dict], board_items: dict) -> tuple[dict, dict]:
    """``(deps, loosened)``: each item's dependencies inside the round, and the dependencies that were dropped, with
    why. A dependency is an order to start in, never a reason to wait forever: one that nothing in this round will
    satisfy is dropped and the item starts. That is an item from an earlier round that is not done (no one is working
    on it), an id that is no item, and every edge of a cycle. Blocking on them only guaranteed that nothing moved: in
    run R120 the lead handed out `sales-durable-idempotency-closure` to finish the reopened
    `sales-acceptance-closure` and made it depend on it, and it sat blocked for the whole round. A dependency on an
    earlier item that is done counts as met."""
    ids = {it["id"] for it in items}
    deps: dict[str, list[str]] = {}
    loosened: dict[str, list[str]] = {}
    for it in items:
        mine = []
        for d in (str(x).strip() for x in _list(it.get("dependsOn"))):
            if not d or d == it["id"]:
                continue
            if d in ids:
                mine.append(d)
            elif d not in board_items:
                loosened.setdefault(it["id"], []).append(f"'{d}' is not an item of this run")
            elif board_items[d].get("state") != "done":
                loosened.setdefault(it["id"], []).append(
                    f"'{d}' (from an earlier round, {board_items[d].get('state') or 'not done'}) is not being worked "
                    "this round: this item does its work")
        deps[it["id"]] = list(dict.fromkeys(mine))
    # A cycle never resolves (Kahn's algorithm leaves its members behind): its members start side by side, in one
    # shared tree, where each sees the others' edits.
    indegree = {i: len(d) for i, d in deps.items()}
    order = [i for i, n in indegree.items() if n == 0]
    for i in order:
        for j, d in deps.items():
            if i in d:
                indegree[j] -= 1
                if indegree[j] == 0:
                    order.append(j)
    left = {i for i, n in indegree.items() if n > 0}

    def reaches_itself(start: str) -> bool:
        seen, stack = set(), list(deps[start])
        while stack:
            x = stack.pop()
            if x == start:
                return True
            if x in left and x not in seen:
                seen.add(x)
                stack.extend(deps[x])
        return False
    cycle = {i for i in left if reaches_itself(i)}
    for i in sorted(cycle):
        gone = [d for d in deps[i] if d in cycle]
        if gone:
            deps[i] = [d for d in deps[i] if d not in cycle]
            loosened.setdefault(i, []).append("a dependency cycle (" + ", ".join(sorted(cycle)) + "): they start side by side")
    _flatten(deps, loosened)
    return deps, loosened


# A round runs in at most three waves: what waits for nothing, what waits only for that, and the final consumers. A
# deeper chain runs one agent at a time while the rest of the team waits: product run R190 chained research, the
# bar's data, the mocks and the persona walk, four agents for 5 minutes and then one at a time for 30.
MAX_WAVES = 3


def _flatten(deps: dict[str, list[str]], loosened: dict[str, list[str]]) -> None:
    """Keep every chain within ``MAX_WAVES`` (in place). A middle link is cut, never the last: an item in the last
    allowed wave that others wait for stops waiting on its middle-wave dependencies and waits on what they wait on,
    so it runs beside them. The final consumer keeps its wait (the persona walk still waits for the mocks; the
    mocks stop waiting for the bar's data and run beside it, both after the research). Items share one tree, and
    the item told it runs beside its former dependency reads that one's work as it lands."""
    def levels() -> dict[str, int]:
        memo: dict[str, int] = {}

        def level(i: str, path: frozenset = frozenset()) -> int:
            if i not in memo:
                memo[i] = 1 + max((level(d, path | {i}) for d in deps.get(i, []) if d not in path), default=0)
            return memo[i]
        for i in deps:
            level(i)
        return memo
    while True:
        lv = levels()
        if max(lv.values(), default=0) <= MAX_WAVES:
            return
        waited_on = {d for ds in deps.values() for d in ds}
        cut = sorted(i for i in deps if lv[i] >= MAX_WAVES and i in waited_on
                     and any(lv[d] > 1 for d in deps[i]))
        if not cut:
            return
        for i in cut:
            middle = [d for d in deps[i] if lv[d] > 1]
            inherited = [g for d in middle for g in deps.get(d, [])]
            deps[i] = list(dict.fromkeys([d for d in deps[i] if lv[d] == 1] + inherited))
            loosened.setdefault(i, []).append(
                "runs beside " + ", ".join(middle) + " instead of after: a round runs in at most "
                f"{MAX_WAVES} waves, so read their work as it lands in the shared tree")


def _miss_cause(out: dict) -> str:
    """Why an item's attempt was not accepted, in rung_policy's terms: ``interrupted`` (the run stopped),
    ``needs_permission`` (the sandbox refused something the item needs: an approver decides, not a stronger
    model), ``agent_unavailable`` (the session never ran or its stream broke) or ``cap_reached`` (its share of the
    ceiling ran out) do not move the ladder; ``not_accepted`` (a rejected review, an item its agent did not
    finish, the turn limit) is the agent's, and the next attempt runs a rung up."""
    status = str(_mapping(out).get("status") or "")
    if status == "interrupted":
        return "interrupted"
    # Older sessions could report a check defect as a notice. That skipped the repair in R121.
    if any(_mapping(p).get("kind") != "harness"
           for p in _list(_mapping(_mapping(out).get("structured")).get("permissions"))):
        return "needs_permission"
    if not _mapping(out) or status in ("sdk_error", "bad_worktree", "unsupported_context_paths", "no_result"):
        return "agent_unavailable"
    if status == "error_max_budget_usd":
        return "cap_reached"
    return "not_accepted"


def _depends_on(deps: dict, item: str, target: str) -> bool:
    """Whether ``item`` depends on ``target`` in the round's graph (``deps``: item -> its dependencies), directly or
    through other items."""
    seen, todo = set(), list(deps.get(item) or [])
    while todo:
        d = todo.pop()
        if d == target:
            return True
        if d not in seen:
            seen.add(d)
            todo.extend(deps.get(d) or [])
    return False


def _waits_on(it: dict, s: dict, items, accepted_ids: set) -> list[str]:
    """The items of the round, not accepted yet, that an unfinished item's agent names as what it is waiting for."""
    text = " ".join([str(b) for b in _list(s.get("blockers"))] + [str(s.get("summary") or "")])
    return sorted(x for x in items if x and x != it.get("id") and x not in accepted_ids
                  and re.search(rf"(?<![\w-]){re.escape(str(x))}(?![\w-])", text))


def _item_flow(it: dict, ctx: dict) -> tuple[dict, dict]:
    """The dynamic-fork entry starting one item's sub-workflow, and its input."""
    ref = f"item_{_ref(it['id'])}_r{ctx['round']}"
    return ({"name": "swarm_item", "taskReferenceName": ref, "type": "SUB_WORKFLOW", "optional": True,
             "subWorkflowParam": {"name": "swarm_item"}},
            {**ctx, "item": it})


# `target` (a run from a link: the repository on GitHub) names where a standing grant applies; an item's permission
# requests carry it like the run's own (the input audit of 2026-12-04 found it never reached swarm_item_release).
_CTX_KEYS = ("round", "runId", "workdir", "branch", "description", "repoPath", "target", "ceilingUsd", "specBrief", "skills",
             "modelProfile", "modelPolicy", "modelPolicySource", "modelPolicySha256", "modelsConfig", "modelOverrides")


@worker_task(task_definition_name="swarm_dispatch")
def swarm_dispatch(task):
    """Start a round: record its item graph, mark which items wait on which, and start every item with
    nothing to wait for as its own ``swarm_item`` sub-workflow. Each item, once reviewed, starts the
    items that were waiting on it (``swarm_item_release``): dependency chains of any depth run as nested
    sub-workflows, every item starting the moment its last dependency is accepted."""
    i = task.input_data or {}
    try:
        out, line = _dispatch(i, [_mapping(x) for x in _list(i.get("items"))], int(i.get("round") or 0), protect=True)
        return ok(task, out, [f"[swarm_dispatch] {line}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_dispatch", e)


def _reader_tasks(i, work, run, jobs):
    """Independent source questions can start before kickoff makes any design decisions (R306)."""
    from common import budget_gate, context_pack, permissions, prompt_files
    tasks, inputs = [], {}
    plan = {"readerTasks": tasks, "readerInputs": inputs}
    if not jobs:
        return plan
    ceiling = permissions.ceiling(run, i.get("ceilingUsd"))
    remaining = ceiling - budget_gate.read_spend(run)["usd"]
    if ceiling > 0 and remaining <= 0:
        return plan
    for n, (job, source) in enumerate(zip(jobs, context_pack.read_batches(work, jobs)), 1):
        if not source:
            continue
        ref = f"inspect_{n}"
        path = prompt_files.stash(work, ref, source, {
            "question": job["question"], "request": i.get("description")})
        tasks.append({"name": "coding_agent", "taskReferenceName": ref, "type": "SIMPLE", "optional": True})
        inputs[ref] = {
            "worktreePath": work, "templateKey": "swarm_inspect", "promptPath": path,
            "modelRole": "code", "modelTier": 0, "modelResolution": i.get("modelResolution"),
            "effort": "medium", "sharedTree": True, "includeRepoGuide": False, "skills": [],
            "feedbackRunId": run, "feedbackItem": ref, "spendRunId": run, "spendAuthor": ref,
            **({"maxBudgetUsd": remaining / (4 * len(jobs))} if ceiling > 0 else {}),
            "schema": {"type": "object", "additionalProperties": False, "required": ["findings", "missing"],
                       "properties": {"findings": {"type": "string"},
                                      "missing": {"type": "array", "items": {"type": "string"}}}}}
    return plan


def _reader_reports(i):
    jobs = _list(i.get("reads"))
    readers = _mapping(i.get("readers"))
    if not jobs:
        return {}
    parts = ["Independent repository findings. Reuse this evidence. Read only unresolved facts needed to "
             "decide the plan, grouping related reads together. Leave implementation details to the items."]
    complete = True
    for n, job in enumerate(jobs, 1):
        answer = _mapping(_mapping(readers.get(f"inspect_{n}")).get("structured"))
        findings = str(answer.get("findings") or "").strip()
        gaps = _list(answer.get("missing"))
        if not findings or gaps:
            complete = False
        parts.append(job["question"] + "\n" + (findings or "Unresolved. Inspect this area directly.")
                     + ("\nStill needed " + ", ".join(map(str, gaps)) if gaps else ""))
    return {"repository": "\n\n".join(parts), "readComplete": complete}


@worker_task(task_definition_name="swarm_design_dispatch")
def swarm_design_dispatch(task):
    """The design team, right after the lead's plan: every design item starts at once as its own swarm_item
    (an architect designing one part, then its review), beside the check authors. The build items wait for
    round 1, where each starts the moment its part's design is accepted (its `dependsOn` is met on the board).
    The lead's files are not snapshotted here: the check authors are writing them at the same time."""
    i = task.input_data or {}
    try:
        from swarm import team as team_mod
        kick = _mapping(_mapping(i.get("kickoff")).get("structured"))
        from swarm import spec as spec_mod
        mode = spec_mod.spec_mode(i.get("specs"))
        kind = mode if mode in ("tla", "openspec", "none") else str(_mapping(kick.get("spec")).get("kind") or "none")
        design = team_mod.design_items(kick, team_mod.architects_mode(i.get("architects")), spec_kind=kind)
        out, line = _dispatch(i, design, 0, protect=False, graph="design_graph")
        return ok(task, {**out, "designers": [x.get("id") for x in design]},
                  [f"[swarm_design_dispatch] {len(design)} architect(s) designing together: "
                   f"{', '.join(str(x.get('id')) for x in design) or 'none'} ({line})"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_design_dispatch", e)


def round_flow(i: dict, items: list[dict]) -> str:
    """The kind of run a round belongs to: the step's `flow` input, else the flow its items carry (a QA charter, a product
    lens each say theirs). No workflow passes `flow` to swarm_dispatch, so a product round was
    taken for a build's, and its `screens-contract` item was dropped as QA's work for the word "screens": product run
    R214 handed it out in rounds 2 and 3, started nothing, and ended INCOMPLETE (2026-12-04)."""
    given = str(i.get("flow") or "").strip().lower()
    if given:
        return given
    flows = {str(_mapping(x).get("flow") or "").strip().lower() for x in items}
    flows.discard("")
    return flows.pop() if len(flows) == 1 else ""


def _dispatch(i: dict, items: list[dict], rnd: int, *, protect: bool, graph: str = "graph") -> tuple[dict, str]:
    """Record a round's item graph on the board and the dynamic-fork entries of the items that start now."""
    from common import team_board
    items = [{**x, "id": str(x["id"]).strip()} for x in items if str(x.get("id") or "").strip()]
    from swarm import team as team_mod
    # `maxWidth` is how many items run AT ONCE, never how many the round has: the rest wait for a free slot and
    # start as items finish (swarm_item_release). Cutting the list instead silently dropped 24 of a plan's 35 items,
    # the foundation that builds `check.sh` among them, and round 1 ended with 1 of 31 checks green (run R008).
    width = max(int(i.get("maxWidth") or 10), 1)
    run = str(i.get("runId") or "")
    board_items = team_board.fold_board(run)["items"] if run else {}
    # In a compiled language nothing builds before the module file and the shared core types exist: the plan's core
    # item goes first and every other build item of the round waits for it (run R156: 9 of 42 items started
    # with no go.mod or internal/core, could not compile, and were reported unfinished).
    cores = [x["id"] for x in items if x.get("core") is True and not team_mod.is_design(x)]
    repo = str(i.get("repoPath") or "")
    tree = os.path.join(repo, CLONES, f"swarm-{run}") if repo and run else ""   # the run's shared tree (swarm_setup)
    if cores and os.path.isdir(tree) and _stacks_mod.detect(tree):
        # The core gate is for a new project, where nothing compiles yet. A tree that already has its project files
        # builds: a lead's `core` item there is only a first item, and making the round wait for it serialised run
        # face0176's round 5 behind two items for half an hour, eight slots idle (2026-12-03).
        cores = []
    if cores:
        items = [x if x["id"] in cores or team_mod.is_design(x)
                 else {**x, "dependsOn": list(dict.fromkeys([str(d) for d in _list(x.get("dependsOn"))] + cores))}
                 for x in items]
    flow = round_flow(i, items)
    if flow not in ("qa", "product"):
        items = [x for x in items if not qa_only_item(x)]   # QA's work is not built (swarm/spec.py QA_NAMED)
    if run and release_held(run, board_items):   # holds whose dependency got done since: those items are ready now
        board_items = team_board.fold_board(run)["items"]
    if run and rnd >= 1 and flow not in ("qa", "product"):
        # The round's room goes to items the lead planned in earlier rounds that are ready now (all they wait for is
        # done, nothing later replaces them). Run face0016's round 9 ran 2 items in a width of 10 for an hour while 61
        # planned items waited; started inside the running items instead, they nested 89 runs ten deep and the round
        # could not end for three hours (2026-12-03). Here they join the round, which ends when its items do.
        named = {str(x.get("id")) for x in items}
        items = items + open_planned(run, rnd, named)
    work = str(i.get("workdir") or "")
    if work and flow in ("", "swarm", "build"):
        from swarm import fix_targets
        prior = {r["id"]: r for r in _last_reds(work) if verification.blocked(r)}
        for index, item in enumerate(items):
            if not fix_targets.is_fix(item):
                continue
            checks = fix_targets.for_items(work, [item], run)
            blockers = []
            for check in checks:
                problem = verification.preflight(work, check)
                if problem:
                    blockers.append(verification.annotate({**check, "invalidCheck": True,
                                                          "exitCode": 2, "output": problem}))
                elif check["id"] in prior:
                    blockers.append(prior[check["id"]])
            items[index] = verification.recovery_item(item, blockers, checks)
    deps, loosened = _graph(items, board_items)
    items = _start_order(items, deps, team_mod)
    ctx = {k: i.get(k) for k in _CTX_KEYS}
    ctx["round"] = rnd
    # What the run's required review skill found in earlier rounds, read once for the round: every item's reviewer is
    # shown it (swarm_item_prep), and each prep reading the board itself read it once per item.
    if run:
        from common import skill_review
        ctx["skillHistory"] = skill_review.history(skill_review.facts(run))
    # The lead's files as the round starts: what an item changes in them is put back when the round's
    # work ends (swarm_round), unless the lead handed that file to the item in its `owns`.
    work = str(i.get("workdir") or "")
    protected = team_mod.snapshot(work, rnd) if protect and work and os.path.isdir(work) else {}
    if work and os.path.isdir(work) and flow not in ("qa", "product", "deploy"):
        from pathlib import Path
        from swarm import fix_targets
        marker = Path(work, ".cc-cache", "targeted-round")
        if items and all(fix_targets.is_fix(item) for item in items):
            marker.parent.mkdir(exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)
    # Every round runs as its dependency graph, compiled into one workflow (_compile_round).
    return _compile_round(run, rnd, i, items, deps, loosened, width, ctx, team_mod, protected, graph)

HELD = re.compile(r"held: it waits for (\S+), which its review did not accept")
STILL_OPEN_SHOWN = 80   # earlier rounds' open items named one by one to the lead; past that, a count


def release_held(run: str, items: dict) -> list[str]:
    """Lift the hold on items held for a dependency that is done now. An item is held when an item it waits for is not
    accepted; that item can still get done later (the architect completes it in review), and nothing lifted the hold:
    run face0016 had 42 items "held" behind cp-schema-core, compose-stack and two more, all four done (2026-12-03)."""
    from common import team_board
    done = {iid for iid, it in items.items() if it.get("state") == team_board.DONE}
    out = []
    for iid, it in items.items():
        m = HELD.match(str(it.get("reason") or ""))
        if it.get("state") != team_board.BLOCKED or not m or m.group(1) not in done:
            continue
        waiting = [str(d) for d in _list(it.get("dependsOn")) if str(d) not in done]
        if waiting:
            team_board.set_state(run, "harness", iid, team_board.BACKLOG,
                                 reason=f"{m.group(1)} is done now; it still waits for " + ", ".join(waiting))
        else:
            team_board.set_state(run, "harness", iid, team_board.BACKLOG,
                                 reason=f"ready: {m.group(1)}, which it was held for, is done; not started yet")
        out.append(iid)
    return out


def ask_for_budget(run: str, rnd: int, i: dict, waiting: list[str], need_usd: float | None = None,
                   ahead: int = 0) -> dict:
    """Ask an approver for more budget now, when work waits for it, instead of at the round's end: the request is on
    the run's page (Add budget and continue) and the supervisor tells the people following. Run face0176 ran out
    mid-round and kept starting sessions it could not pay for; nobody was asked (2026-12-03). One request per ceiling."""
    from common import budget_gate, permissions as perm_mod
    ceiling = perm_mod.ceiling(run, i.get("ceilingUsd"))
    spent = float(budget_gate.read_spend(run).get("usd") or 0)
    return perm_mod.ask_budget(run, rnd, spent=spent, limit=ceiling, need_usd=need_usd,
                               why=f"{len(waiting)} item(s) wait for budget: " + ", ".join(waiting[:8])
                               + (" …" if len(waiting) > 8 else "")
                               + (f". With the round's other items not yet started ({ahead} in all) they need about "
                                  f"${math.ceil(need_usd)} more" if need_usd and ahead > len(waiting) else
                                  f". They need about ${math.ceil(need_usd)} more" if need_usd else "")
                               + ("; the rest of the run carries on meanwhile, and each starts the moment the money is "
                                  "there." if need_usd else ""))


def open_planned(run: str, rnd: int, exclude: set, *, mark: bool = True) -> list[dict]:
    """Every item the lead planned in an earlier round that is not done and not replaced by a later item: never
    started, waiting, held, or reopened in an earlier round and not handed out again. They join the round's graph with
    their dependencies (the board's and the plan's), and the graph orders them; a dependency on an earlier item that is
    done is met, and one nothing will satisfy is dropped (_graph). Only ready items, and only as many as the round had
    free slots, joined before, and the rest waited, some held for good: run face0176's round 5 ran 2 items in a width
    of 10 while ten waited (2026-12-03). ``mark=False`` only reads (the round's decision asks what the next round will
    take up)."""
    if not run:
        return []
    from common import blackboard as bb, team_board
    from swarm import team as team_mod
    board = team_board.fold_board(run)["items"]
    this_round = {str(c.get("item")) for c in _round_facts(run, rnd, CLAIM_KIND)} | \
        {str(x.get("item")) for x in _round_facts(run, rnd, REPORT_KIND)}
    planned, at = {}, {}
    for f in bb.read_facts(run, kind=ROUND_KIND):
        g = _mapping(f.get("data"))
        if int(g.get("round") or 0) >= rnd:
            continue
        for x in _list(g.get("items")):
            x = _mapping(x)
            if x.get("id"):
                planned[str(x["id"])] = x                 # the latest round that planned it wins
                at[str(x["id"])] = int(g.get("round") or 0)
    # An item is replaced by another planned in the same round or later, never by itself: a lead that hands an item
    # out again lists it in its own `replaces`, and run face0176's sample-data-seed, re-planned that way, was taken for
    # replaced and never started; repair-console-theme-rendering, replaced in round 3, was planned again in round 5.
    replaced = {}
    for xid, x in planned.items():
        for r in (str(r) for r in _list(x.get("replaces"))):
            if r != xid and at.get(xid, 0) >= at.get(r, 0):
                replaced[r] = xid
    out = []
    for iid, entry in planned.items():
        state = (board.get(iid) or {}).get("state")
        if iid in replaced and state in (*team_board.WAITING_STATES, team_board.REOPENED):
            # Its work is the replacing item's: closed on the board, so it never reads as queued work.
            if mark:
                team_board.set_state(run, "harness", iid, team_board.DONE,
                                     reason=f"replaced: {replaced[iid]} does this work (the lead's plan)")
            continue
        reopened_before = state == team_board.REOPENED and iid not in this_round
        if mark and qa_only_item(entry) and state in team_board.WAITING_STATES \
                and not team_board.for_qa(board.get(iid) or {}):
            # Not built: a journey, load or screen check is QA's (swarm/spec.py QA_NAMED). Said on the board, so it
            # does not read as queued work that never starts.
            team_board.set_state(run, "harness", iid, team_board.BACKLOG, reason=team_board.QA_HANDOFF + " a journey, load or screen check "
                                 "runs in the QA workflow, not in a build round")
        if iid in exclude or iid in replaced or (state not in team_board.WAITING_STATES
                                                 and not reopened_before) \
                or team_mod.is_design(entry) or qa_only_item(entry):
            continue
        if reopened_before:
            # Rejected or unfinished in an earlier round and not handed out again: it restarts here, with what its
            # review said. Seven of run face0176's items sat reopened while two ran (2026-12-03).
            why = str((board.get(iid) or {}).get("reason") or "")[:1500]
            entry = {**entry, "brief": str(entry.get("brief") or "").split("\n\nYOUR LAST ATTEMPT WAS NOT ACCEPTED")[0]
                     + f"\n\nYOUR LAST ATTEMPT WAS NOT ACCEPTED: {why}\n\nFix what it says, on the shared tree, and "
                     "finish the item.", "attempt": int((board.get(iid) or {}).get("attempt") or 1) + 1}
        deps = list(dict.fromkeys(str(d) for d in _list((board.get(iid) or {}).get("dependsOn"))
                                  + _list(entry.get("dependsOn"))))
        out.append({**entry, "dependsOn": deps})
    return out


def stages(deps: dict[str, list[str]], order: list[str]) -> list[list[dict]]:
    """The round's graph as nested branches (pure): each stage a list of trees ``{"id", "then": [trees]}``. An item
    whose only dependency not met before the stage is an item of the stage runs in that item's branch, right after it
    (beside its siblings in a fork of their own); only an item needing different branches starts a new tree in a later
    group. Groups describe nesting only. _compile_round joins the specific edges between them. ``deps`` has no cycle (_graph broke them); ``order`` is the start
    order."""
    placed: set[str] = set()
    left = [x for x in order if x in deps]
    out: list[list[dict]] = []
    while left:
        node: dict[str, dict] = {}
        parent: dict[str, str] = {}
        roots = []
        for x in left:
            if all(d in placed for d in deps.get(x, [])):
                node[x] = {"id": x, "then": []}
                roots.append(node[x])
        changed = True
        while changed:
            changed = False
            for x in left:
                if x in node:
                    continue
                unmet = [d for d in deps.get(x, []) if d not in placed]
                if not unmet or not all(d in node for d in unmet):
                    continue
                # The deepest of them, when every other one runs before it in its own branch: x goes right after it.
                for y in unmet:
                    above, p = set(), parent.get(y)
                    while p:
                        above.add(p)
                        p = parent.get(p)
                    if all(d == y or d in above for d in unmet):
                        node[x] = {"id": x, "then": []}
                        node[y]["then"].append(node[x])
                        parent[x] = y
                        changed = True
                        break
        if not roots:   # cannot happen without a cycle; never loop forever on one
            roots = [{"id": x, "then": []} for x in left]
            node = {x: r for x, r in zip(left, roots)}
        out.append(roots)
        placed |= set(node)
        left = [x for x in left if x not in node]
    return out


def item_build_workflow() -> dict:
    """An item's first build as a workflow of its own (inline): swarm_item's model policy, prep and build steps, as
    swarm_item.json has them, with the item from its input. Its output (``prep``, ``work``) starts the item's own loop at
    the review (swarm_item ``given``), while what waits on the item starts beside it."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workflows", "swarm_item.json")
    with open(path, encoding="utf-8") as fh:
        item = json.load(fh)
    top = {t["taskReferenceName"]: t for t in item["tasks"]}
    start = next(t for t in top["attempts"]["loopOver"] if t["taskReferenceName"] == "start_switch")
    steps = {t["taskReferenceName"]: t for t in start["defaultCase"]}
    prep = {**steps["prep"], "inputParameters": {**steps["prep"]["inputParameters"], "item": "${workflow.input.item}"}}
    return {"name": "swarm_item_build", "version": 1, "schemaVersion": 2,
            "description": "an item's first build, so what waits on it starts while it is reviewed",
            "tasks": [top["model_policy"], prep, steps["work"]],
            "outputParameters": {"prep": "${prep.output}", "work": "${work.output}"}}


def round_workflow(rnd: int, flows: dict[str, dict], inputs: dict[str, dict], plan: list[list[dict]],
                   shared: tuple = ()) -> dict:
    """The round as a workflow. Each branch joins its external prerequisites, builds, then releases
    dependent branches beside review. A chain within one branch needs no cross-branch joins. An item's input is read from
    the workflow's input, so the definition holds no item text: what every item shares (``shared`` keys: the request,
    the model policy, the skills) from ``ctx``, once, and the rest from the item's own ``e<n>``. With each item
    carrying its own copy, the 23 charters of QA run R028 made a 238 KB input, 92% of it the same 9.5 KB 23 times:
    about 300 items would have passed this server's 3 MB task limit (2026-12-03)."""
    keys = {x: f"e{n}" for n, x in enumerate(flows)}

    def refs(x: str) -> dict:
        return {k: (f"${{workflow.input.ctx.{k}}}" if k in shared else f"${{workflow.input.{keys[x]}.{k}}}")
                for k in inputs[x]}

    def item_task(x: str) -> dict:
        return {**flows[x], "inputParameters": refs(x)}

    def fork(ref: str, branches: list[list[dict]]) -> list[dict]:
        if len(branches) == 1:
            return branches[0]
        return [{"name": "fork", "taskReferenceName": ref, "type": "FORK_JOIN", "forkTasks": branches},
                # joinMode SYNC: the join is evaluated on every system-task poll. An asynchronous one that has waited long
                # is looked at every 30 s: run R147's round 1 ended 29 s after its last item (2026-12-03).
                {"name": "join", "taskReferenceName": f"{ref}_join", "type": "JOIN", "joinMode": "SYNC",
                 "joinOn": [br[-1]["taskReferenceName"] for br in branches]}]

    def branch(tree: dict) -> list[dict]:
        x = tree["id"]
        needs = tree.get("needs")
        start = [{"name": "join", "type": "JOIN", "taskReferenceName": f"needs_{_ref(x)}_r{rnd}",
                  "joinMode": "SYNC", "joinOn": [f"ready_{_ref(p)}_r{rnd}" for p in needs]}] if needs else []
        if not tree["then"] and not tree.get("signal"):
            return start + [item_task(x)]
        # What waits on this item starts when its first build is done, while it is reviewed: the build is a task of
        # its own (swarm_item_build), then one fork holds the item's own loop, starting at the review with that build,
        # beside what waits on it. Waiting for the review as well held each dependent a review longer (the person's
        # rule, 2026-12-03: "it should start immediately while the review is in progress").
        build_ref = f"build_{_ref(x)}_r{rnd}"
        build = {"name": "swarm_item_build", "taskReferenceName": build_ref, "type": "SUB_WORKFLOW", "optional": True,
                 "inputParameters": refs(x),
                 "subWorkflowParam": {"name": "swarm_item_build", "workflowDefinition": item_build_workflow()}}
        review = item_task(x)
        # ``given`` is "yes" only when the build got as far as its prep: after a build that failed outright, the item
        # runs its whole loop itself.
        review["inputParameters"] = {**review["inputParameters"], "given": f"${{{build_ref}.output.prep.prepared}}",
                                     "givenPrep": f"${{{build_ref}.output.prep}}",
                                     "givenWork": f"${{{build_ref}.output.work}}"}
        own = review["taskReferenceName"]

        def gated(y: str, go: list) -> dict:
            # An unfinished first session (product R183) needs its own loop before anyone builds on it.
            return {"name": "when_built", "taskReferenceName": f"when_{y}_r{rnd}", "type": "SWITCH",
                    "evaluatorType": "value-param", "expression": "built",
                    "inputParameters": {"built": f"${{{build_ref}.output.work.structured.done}}"},
                    "decisionCases": {"true": go},
                    "defaultCase": [{"name": "join", "taskReferenceName": f"wait_{y}_r{rnd}", "type": "JOIN",
                                     "joinMode": "SYNC", "joinOn": [own]}]}

        branches = [[review]]
        for child in tree["then"]:
            y = _ref(child["id"])
            go = {"name": "go", "taskReferenceName": f"go_{y}_r{rnd}",
                  "type": "SET_VARIABLE", "inputParameters": {"started": child["id"]}}
            branches.append([gated(y, [go])] + branch(child))
        if tree.get("signal"):
            # A switch can finish as soon as it chooses a case. Put the small join target AFTER
            # either case, so an unfinished build waits for rework and no join copies a session.
            ready = {"name": "ready", "taskReferenceName": f"ready_{_ref(x)}_r{rnd}",
                     "type": "SET_VARIABLE", "inputParameters": {"started": x}}
            branches.append([gated(f"parent_{_ref(x)}", []), ready])
        return start + [build] + fork(f"after_{_ref(x)}", branches)

    tasks = []
    for n, trees in enumerate(plan):
        tasks += fork(f"stage{n + 1}", [branch(t) for t in trees])
    return {"name": "swarm_round_graph", "description": f"round {rnd}: the round's items as their dependency graph",
            "version": 1, "schemaVersion": 2, "tasks": tasks, "outputParameters": {}}


def _compile_round(run: str, rnd: int, i: dict, items: list[dict], deps: dict, loosened: dict, width: int, ctx: dict,
                   team_mod, protected: dict, graph: str = "graph") -> tuple[dict, str]:
    """Compile the round as one fork. Nested chains stay local, cross-branch joins name only
    the prerequisites of that item. Each item's budget is reserved when the item actually starts."""
    from common import team_board
    order = [it["id"] for it in items]
    by_id = {it["id"]: it for it in items}
    # Every item joins the graph, whatever the money left: an attempt the money does not pay for waits in its round,
    # at its first step (swarm_item_prep, _budget_gate), and starts the moment money comes, while an approver is asked.
    # Choosing here what the room paid for left run R015's 13 other items out until the round ended, with the $75
    # its person added during the round unused; QA and product rounds left a charter out "for a later round or the
    # report" the same way (2026-12-04).
    graph_deps = {x: [d for d in deps.get(x, []) if d in order] for x in order}
    # The graph as nested fork/join (stages): what does not depend on each other runs side by side, and an item starts
    # as soon as what it depends on is done, not when a whole wave is. A fork is as wide as its items: Conductor queues
    # what the fleets cannot take yet. What bounds a swarm is the budget (above) and the fleets' sessions.
    plan = stages(graph_deps, order)
    stage_of, nodes = {}, {}

    def walk(t: dict, n: int) -> None:
        stage_of[t["id"]] = n
        nodes[t["id"]] = t
        for c in t["then"]:
            walk(c, n)
    for n, trees in enumerate(plan):
        for t in trees:
            walk(t, n + 1)
    batches = [[x for x in order if stage_of.get(x) == n + 1] for n in range(len(plan))]
    # CodeGraph R019: bindings waited for unrelated work after all their inputs were
    # built. Join only edges that nesting did not already express, including a later tree's
    # descendants that also need an earlier branch. Share one readiness signal per producer.
    for x, parents in graph_deps.items():
        for parent in parents:
            if stage_of[parent] != stage_of[x]:
                nodes[x].setdefault("needs", []).append(parent)
                nodes[parent]["signal"] = True
    plan = [[t for group in plan for t in group]]
    flows, inputs = {}, {}
    for x in order:
        flows[x], inputs[x] = _item_flow(by_id[x], ctx)
    # The check authors of the run's planning, beside round 1's items (swarm_authoring): each a branch of the first
    # stage, read by nothing in the graph, done before the round's measurement as the items are.
    authors = _authors(run) if run and graph == "graph" and rnd == 1 else []
    for t, given in authors:
        x = t["taskReferenceName"]
        flows[x], inputs[x] = {k: v for k, v in t.items() if k != "inputParameters"}, given
    if authors:
        plan = [(plan[0] if plan else []) + [{"id": t["taskReferenceName"], "then": []} for t, _ in authors]] + plan[1:]
    if run:
        from common import blackboard as bb
        import time as _time
        # Every item of the round is on record, the ones left out for budget too (``waitingForBudget``): the round's
        # review hears of them, and the next round's graph takes them up (open_planned). With only the graph's own
        # items recorded, an item left out for budget was in no plan at all.
        bb.post_fact(run, "harness", ROUND_KIND, {
            "round": rnd, "items": [by_id[x] for x in order], "width": width, "loosened": loosened,
            "deps": graph_deps,
            "startedAt": _time.time(), "compiled": True, "batches": batches,
            "waitingForBudget": []})
        for iid, why in loosened.items():
            team_board.post_lesson(run, "harness", f"`{iid}` started without waiting on: " + "; ".join(why)
                                   + ". A dependency is an order to start in: name only items of the same round.")
        board_items = team_board.fold_board(run)["items"]
        for x in order:
            it = by_id[x]
            if x not in board_items:
                team_board.post_item(run, "architect", {"id": x, "title": it.get("title") or x,
                                                        "description": it.get("brief") or "",
                                                        "kind": it.get("kind") or "feature", "dependsOn": graph_deps[x]})
            bb.post_fact(run, "harness", CLAIM_KIND, {"round": rnd, "item": x})
            if graph_deps[x]:
                team_board.set_state(run, "harness", x, team_board.BACKLOG, attempt=rnd,
                                     reason=f"in round {rnd}'s graph: starts when {', '.join(graph_deps[x])} "
                                            f"{'is' if len(graph_deps[x]) == 1 else 'are'} done")
    if not order and not authors:
        return ({"dynamicTasks": [], "dynamicTasksInput": {}, "count": 0, "waiting": {}, "loosened": loosened},
                f"round {rnd}: no item")
    ref = f"{graph}_r{rnd}"   # graph_r<n> for a round; the design and gap rounds have their own, both round 0
    task = {"name": "swarm_round_graph", "taskReferenceName": ref, "type": "SUB_WORKFLOW", "optional": True,
            "subWorkflowParam": {"name": "swarm_round_graph",
                                 "workflowDefinition": round_workflow(rnd, flows, inputs, plan, shared=tuple(ctx))}}
    # What every item shares goes in once (``ctx``); each item adds only itself (round_workflow).
    graph_input = {"ctx": ctx, **{f"e{n}": {k: v for k, v in inputs[x].items() if k not in ctx}
                                  for n, x in enumerate(flows)}}
    return ({"dynamicTasks": [task], "dynamicTasksInput": {ref: graph_input},
             "count": len(order), "waiting": {k: v for k, v in graph_deps.items() if v}, "loosened": loosened,
             "batches": batches},
            f"round {rnd}: {len(order)} item(s) in one graph "
            + (f"and {len(authors)} check author(s) beside them " if authors else "") +
            f"({len(batches)} dependency group(s)); "
            f"{len(protected)} lead file(s) kept; {len(loosened)} dependency(ies) dropped")


def _authors(run: str) -> list[tuple[dict, dict]]:
    """The check authors the run's planning recorded: (task, input) each."""
    from common import blackboard as bb
    facts = bb.read_facts(run, kind=AUTHORS_KIND)
    if not facts:
        return []
    d = _mapping(facts[-1].get("data"))
    given = _mapping(d.get("inputs"))
    return [(t, _mapping(given.get(t.get("taskReferenceName")))) for t in _list(d.get("tasks")) if isinstance(t, dict)]


def author_files(run: str, work: str) -> list[str]:
    """What round 1's check authors write: each check's script, and the conformance adapter's folder."""
    out = []
    for t, given in _authors(run):
        check = _mapping(_mapping(given.get("promptContext")).get("check"))
        if not check and isinstance(_mapping(given.get("promptContext")).get("check"), str):
            try:
                check = _mapping(json.loads(given["promptContext"]["check"]))
            except ValueError:
                check = {}
        if check.get("file"):
            out.append(os.path.normpath(str(check["file"])).replace(os.sep, "/"))
        if given.get("templateKey") == "swarm_author_adapter":
            out.append(".cc/conformance")
    return out


def still_open(items: dict, reported: set) -> list[dict]:
    """Every item planned in an earlier round and not started or not finished since, for the round's review. Only this
    round's items were reported, so run face0016's lead never saw again the 104 planned items earlier rounds had left
    waiting or held, and each round handed out two to four repairs while they stood still (2026-12-03)."""
    from common import team_board
    from swarm import spec as _spec
    open_ = [(iid, it) for iid, it in items.items()
             if iid not in reported and it.get("state") in (*team_board.WAITING_STATES, team_board.REOPENED)
             and not team_board.for_qa(it)]   # QA's work is not the build's to hand out again (never judged by its id)
    rows = [{"item": iid, "notStarted": True, "earlierRound": True,
             "reason": f"planned in an earlier round, {str(it.get('state') or '')}: {str(it.get('reason') or 'not started')[:200]}"}
            for iid, it in open_[:STILL_OPEN_SHOWN]]
    if len(open_) > STILL_OPEN_SHOWN:
        rows.append({"item": "harness", "notStarted": True,
                     "reason": f"{len(open_) - STILL_OPEN_SHOWN} more planned items are still open on the board "
                               "(`.cc-cache/bin/board show`)"})
    return rows


def _round_facts(run: str, rnd: int, kind: str) -> list[dict]:
    from common import blackboard as bb
    # Round 0 (the design team) is a round like any other: `round or -1` once read it as -1, and the integrating
    # lead got none of the team's work (run R032).
    def round_of(d: dict) -> int:
        try:
            return int(d.get("round"))
        except (TypeError, ValueError):
            return -1
    return [_mapping(f.get("data")) for f in bb.read_facts(run, kind=kind) if round_of(_mapping(f.get("data"))) == int(rnd)]


def _wait_for_budget(task, run: str, rnd: int, i: dict, it: dict, gate: dict, ceiling: float):
    """The attempt waits in its round for money: on the board ("Waits for budget", with what it needs), in Conductor
    (this task in progress, looked at again every BUDGET_RECHECK_S), and with an approver asked for what all the waiting
    work lacks."""
    from common import blackboard as bb, team_board
    board = team_board.fold_board(run)["items"]
    waiting = sorted({k for k, x in board.items() if x.get("state") == team_board.BUDGET} | {str(it["id"])})
    # What is asked for is what the round's work not yet started lacks, the items behind the waiting ones too: asked
    # for the waiting item alone, proof run R289 asked for $1 with five more of its round's items to come, each of
    # which would have asked again.
    graph = (_round_facts(run, rnd, ROUND_KIND) or [{}])[-1]
    started = {str(_mapping(f.get("data")).get("item")) for f in bb.read_facts(run, kind="dispatch")
               if _mapping(f.get("data")).get("round") == rnd}
    # ...and the waiting ones themselves, a rework among them (it started once, so it is no longer "not started").
    ahead = [_mapping(x) for x in _list(graph.get("items"))
             if str(_mapping(x).get("id")) not in started or str(_mapping(x).get("id")) in waiting] or [it]
    # What the waiting work lacks is counted against what is not yet SPENT: money the attempts now running hold comes
    # back as each finishes (an attempt spends far less than the two caps it holds), and asks nobody. Counted against
    # the room, the six-architect design round of run R020 asked its person for $6 at 14 s, with $0.28 of $15 spent:
    # three attempts held $12.40 and finished having spent about $0.55 each, and the rest started on their own.
    from common import budget_gate
    unspent = float(ceiling) - float(budget_gate.read_spend(run).get("usd") or 0)
    lacks = sum(_session_need(run, x) for x in ahead) - unspent
    first = not _mapping(task.output_data).get("waitingForBudget")
    if first or (board.get(str(it["id"])) or {}).get("state") != team_board.BUDGET:
        team_board.set_state(run, "harness", str(it["id"]), team_board.BUDGET, attempt=rnd,
                             reason=f"waits for budget: needs ${gate['need']:.2f} for its sessions, ${max(gate['room'], 0):.2f} "
                                    + ("is left; an approver is asked, and it starts the moment the money is there"
                                       if lacks > 0 else "is left; the work running now holds the rest, and it starts as "
                                                         "that work finishes"))
    if lacks <= 0:
        return wait(task, BUDGET_RECHECK_S, {"waitingForBudget": True, "needUsd": gate["need"], "roomUsd": gate["room"],
                                             "ceilingUsd": ceiling, "request": None, "itemId": it["id"]},
                    [f"[swarm_item_prep] {it['id']} waits for the money running work holds: needs ${gate['need']:.2f}, "
                     f"${gate['room']:.2f} free, ${unspent:.2f} unspent"] if first else None)
    short = max(lacks, 1.0)
    req = ask_for_budget(run, rnd, i, waiting, need_usd=short, ahead=len(ahead))
    return wait(task, BUDGET_RECHECK_S, {"waitingForBudget": True, "needUsd": gate["need"], "roomUsd": gate["room"],
                                         "ceilingUsd": ceiling, "request": req.get("id"), "itemId": it["id"]},
                [f"[swarm_item_prep] {it['id']} waits for budget: needs ${gate['need']:.2f}, ${gate['room']:.2f} left; "
                 f"asked for ${short:.0f} (request {req.get('id')})"] if first else None)


GIVEN_FILES = 24


def given_files(work: str, run: str, it: dict, graph_items: list[dict]) -> list[str]:
    """What an item's session reads before its first edit, handed to it instead: the files the items it depends on
    (and the round's `core` item) reported writing, and the scripts of the checks it fixes. In run R020 the core
    item's `internal/model/model.go` was read by 13 sessions, each on its own; implementers spent 86 s before their
    first edit (25 builds on this host). The files the item already names come first, then the scripts of the
    checks it fixes or drives."""
    own = [str(f) for f in _list(it.get("files")) if isinstance(f, str)]
    deps = {str(d) for d in _list(it.get("dependsOn"))}
    deps |= {str(x.get("id")) for x in graph_items if x.get("core") is True and str(x.get("id")) != str(it.get("id"))}
    reported: list[str] = []
    if run and deps:
        from common import blackboard as bb
        latest: dict = {}
        for f in bb.read_facts(run, kind=REPORT_KIND):
            d = _mapping(f.get("data"))
            if str(d.get("item")) in deps:
                latest[str(d.get("item"))] = [str(x) for x in _list(d.get("files")) if isinstance(x, str)]
        reported = [x for files in latest.values() for x in files]
    scripts: list[str] = []
    fixes = {str(x) for key in ("fixes", "checks") for x in _list(it.get(key))}
    if work and fixes:
        from swarm import spec as spec_mod
        scripts = [str(c.get("file")) for c in spec_mod.read_checks(work) if str(c.get("id")) in fixes and c.get("file")]
    root = os.path.realpath(work) if work else ""
    out = []
    for f in own + scripts + reported:
        if root and os.path.isabs(f) and os.path.realpath(f).startswith(root + os.sep):
            f = os.path.relpath(os.path.realpath(f), root)
        out.append(f)
    return list(dict.fromkeys(out))[:GIVEN_FILES]


@worker_task(task_definition_name="swarm_item_prep", thread_count=_polling.item_step_threads())
def swarm_item_prep(task):
    """Everything one item's two sessions need: its implementer on the rung the architect chose, its
    reviewer on the review ladder's rung that history says gets this kind of item reviewed, and each
    session's share of what is left of the ceiling."""
    i = task.input_data or {}
    try:
        from common import budget_gate, rung_policy, team_board
        from common import blackboard as bb
        from swarm import team as team_mod
        it = _mapping(i.get("item"))
        run, rnd = str(i.get("runId") or ""), int(i.get("round") or 0)
        resolution = i.get("modelResolution")
        design = team_mod.is_design(it)
        # A QA charter (``flow: "qa"``, common/qa.py): a tester and a challenger instead of an implementer and a
        # reviewer, on the same ladders, spend caps and board.
        qa_flow = str(it.get("flow") or "") == "qa"
        # A product lens (``flow: "product"``, common/product.py): a lens and a skeptic, with web search.
        product_flow = str(it.get("flow") or "") == "product"
        # A design item runs on the designer's rung (team.DESIGNER_ROLE/RUNG), not the cheapest code rung.
        role = team_mod.DESIGNER_ROLE if design else "code"
        top = _ladder_top(resolution, role)
        rung = min(max(int(it.get("rung") or 0), 0), top)
        rung_reason = "chosen by the architect"
        if not design:
            # Hill climbing over the code ladder (common/rung_policy): an item starts at least on the cheapest rung
            # that has got this kind of item done here. The architect may start it higher, never lower.
            floor, why = rung_policy.start_rung(rung_policy.repo_key(str(i.get("repoPath") or "")), role="code",
                                                kind=str(it.get("kind") or "item"), top=top)
            if (qa_flow or product_flow) and int(it.get("attempt") or 1) <= 1:
                # A QA tester or a product lens starts where the outcomes of its kind say: its lead put QA run
                # R077's testers on Opus at high effort (56 of 87 sessions), whatever their kind had needed.
                rung, rung_reason = floor, why
            elif floor > rung:
                rung, rung_reason = floor, f"raised from the architect's rung {rung}: {why}"
            elif int(it.get("attempt") or 1) > 1:
                rung_reason = f"attempt {it.get('attempt')}: one rung up from the attempt its review did not accept"
            else:
                rung_reason = f"chosen by the architect ({why})"
        review_rung, review_reason = rung_policy.start_rung(
            rung_policy.repo_key(str(i.get("repoPath") or "")), role="review", kind=str(it.get("kind") or "item"),
            top=_ladder_top(resolution, "review"))
        from common import product as product_mod
        deep = product_flow and str(it.get("lens") or "") in product_mod.DEEP_LENSES
        if deep:
            # Product thinking (research, the landscape, first principles, the bar, the experience) is the product's
            # heart and brain, and on the cheapest rung it was shallow: product run R012's research lenses ran on
            # Sonnet at medium effort, three minutes and $0.60 each, and handed over a roadmap of what already exists
            # with minor work on top. They and their skeptics start on the top rung.
            rung, rung_reason = top, "a product thinking lens: the top rung"
            review_rung, review_reason = _ladder_top(resolution, "review"), "the skeptic of a product thinking lens"
        # A rejecting reviewer owns the existing rework attempt. Resume on its original model
        # and worktree, then let the usual own checks and a fresh review judge the change.
        repair = _mapping(i.get("reviewRepair"))
        if repair.get("sessionId"):
            role, rung, rung_reason = "review", int(repair["rung"]), "reviewer fixing its own objection"
        # Every session gets its share of what is left of the ceiling: the items of the round not yet
        # started, each with an implementer and a reviewer (a round with nothing between its sessions
        # and the ceiling once spent $23.67, run R212).
        cap = None
        from common import permissions as perm_mod
        ceiling = perm_mod.ceiling(run, i.get("ceilingUsd"))
        # The budget step (_budget_gate): the money left must pay for this attempt's sessions before it starts, decided
        # and reserved under one lock (the dispatch record below is the reservation, counted by _room). Otherwise it
        # waits here, in its round, visible as this task in progress, and starts when money comes; an approver is
        # asked at once for what the waiting work lacks.
        with _budget_lock(str(i.get("workdir") or "")):
            gate = _budget_gate(run, rnd, ceiling, it)
            if gate["state"] == "no":
                team_board.set_state(run, "harness", it["id"], team_board.BLOCKED, attempt=rnd,
                                     reason="not started: an approver said no to more budget; the run ends with what it has")
                return fail(task, "swarm_item_prep", f"{it['id']} not started: an approver said no to more budget at "
                            f"${ceiling:.2f}", terminal=True)
            if gate["state"] == "wait":
                return _wait_for_budget(task, run, rnd, i, it, gate, ceiling)
            if ceiling > 0 and run:
                graph = (_round_facts(run, rnd, ROUND_KIND) or [{}])[-1]
                started = {str(_mapping(f.get("data")).get("item")) for f in bb.read_facts(run, kind="dispatch")
                           if _mapping(f.get("data")).get("round") == rnd}
                waiting = ({str(_mapping(x).get("id")) for x in _list(graph.get("items"))} - started
                           - {str(x) for x in _list(graph.get("waitingForBudget"))}) | {str(it["id"])}
                # What is left is the ceiling less what is spent AND less what the sessions now running may still
                # spend. Sharing out only what was not yet spent gave six reworks, started while their neighbours
                # were mid-session, $2 to $4.50 each on a round with $7 left: $43 on a $26 share (QA run R051).
                cap = round(max(_room(run, rnd, ceiling) / (2 * max(len(waiting), 1)),
                                product_mod.DEEP_SESSION_USD if deep else _session_floor(run, it)), 2)
            if run:
                team_board.set_state(run, "harness", it["id"], team_board.IN_PROGRESS, attempt=rnd,
                                     reason=f"round {rnd}, rung {rung}")
                # The same record the old dispatch wrote, so the board shows the item's rung and why.
                bb.post_fact(run, "harness", "dispatch", {"item": it["id"], "round": rnd, "rung": rung,
                                                           "kind": it.get("kind") or "item", "flow": it.get("flow") or "",
                                                           "rungReason": rung_reason, "attempt": int(it.get("attempt") or 1),
                                                           "reviewRung": review_rung, "reviewRungReason": review_reason,
                                                           "capUsd": cap})
            if (_mapping(task.output_data).get("waitingForBudget") and run
                    and not any(x.get("state") == team_board.BUDGET for k, x in team_board.fold_board(run)["items"].items()
                                if k != it["id"])):
                perm_mod.withdraw_budget(run, note=f"the money came: {it['id']}, the last item waiting for it, started")
        from common import permissions
        granted = permissions.grants(run) if run else {"writableRoots": [], "allowedDomains": [], "text": "(none)"}
        graph = (_round_facts(run, rnd, ROUND_KIND) or [{}])[-1] if run else {}
        # The files the item's session would otherwise read first, in its starting pack (context_pack.item_part).
        item_text = json.dumps({**it, "files": given_files(str(i.get("workdir") or ""), run, it,
                                                           [_mapping(x) for x in _list(graph.get("items"))])}, indent=1)
        guide, review_focus = _item_guides(it, [_mapping(x) for x in _list(graph.get("items"))] or [it], team_mod)
        # The screens this item builds, from the lead's screen table: no UI builder of build R250 opened a mock.
        mine = [_mapping(e) for e in _list(_read_json_file(os.path.join(str(i.get("workdir") or ""), SCREENS_FILE)))
                if it.get("id") in _list(_mapping(e).get("items")) and not _mapping(e).get("skip")]
        if mine:
            guide = (guide + "\n\nYOUR SCREENS (port each screen's HTML into the template's components: the same "
                     "`ui-` components, order, nesting and text; the harness compares the page with it by code):\n"
                     + "\n".join(f"- `{os.path.join(MOCKS_DIR, os.path.splitext(os.path.basename(str(e.get('mock'))))[0])}.html`"
                                  f" at route `{e.get('route')}` ({e.get('viewport') or 'desktop'}; "
                                  f"{e.get('state') or 'signed in'})" for e in mine)).strip()
        # What earlier runs learned on this repository, this machine and its languages: the item's agent and its
        # reviewer each read those for their role and this item.
        got = retrospective.handouts(str(i.get("repoPath") or ""), str(i.get("workdir") or ""),
                                     roles=("implementer", "reviewer"), tasks=[item_text], context=f"run {run}")[0]
        learnings, review_learnings = got["implementer"]["text"], got["reviewer"]["text"]
        over = {}
        if qa_flow or product_flow:
            if qa_flow:
                from swarm import qa as flow_tasks
            else:
                from swarm import product as flow_tasks
            over = flow_tasks.item_prep(it, str(i.get("workdir") or ""), review_top=_ladder_top(resolution, "review"))
            guide, review_focus = over.pop("itemGuide"), over.pop("reviewFocus")
        return ok(task, {
            "modelRole": role,
            "writeRoots": ([*team_mod.owns(it), team_mod.CHECKS_ROOT] if design else
                           (team_mod.owns(it) or [team_mod.CHECKS_ROOT]) if it.get("verificationOnly") else []),
            # A designer has its own prompt: it designs one part and builds nothing, and the run page shows it as
            # an architect of the design team.
            "templateKey": "swarm_design" if design else "swarm_work",
            # The reviewer's prompt: a QA charter's reviewer is its challenger.
            "reviewTemplateKey": "swarm_review_item",
            "writableRoots": granted["writableRoots"], "allowedDomains": _domains(granted["allowedDomains"], str(i.get("workdir") or "")),
            "itemId": it["id"], "prepared": "yes",   # read by the item's loop when the round's graph built the first attempt
            # The checks this item fixes, as the tasks its loop forks before its review (swarm/measure.py): none for a
            # designer, a QA charter, a product lens, or an item that names no check.
            "ownChecks": _own_check_tasks(str(i.get("workdir") or ""), it, rnd, run)
            if not (design or qa_flow or product_flow) else {"tasks": [], "inputs": {}, "ids": []},
            "rung": rung, "maxRung": top, "rungReason": rung_reason, "reviewRung": review_rung, "reviewRungReason": review_reason,
            "capUsd": cap, "agentAuthor": f"agent:{it['id']}", "reviewAuthor": f"review:{it['id']}",
            # What the item's agent and its reviewer are handed, declared to their sessions (``learningsGiven``).
            "learningsGiven": got["implementer"]["given"], "reviewLearningsGiven": got["reviewer"]["given"],
            "workSchema": DESIGN_SCHEMA if design else WORK_SCHEMA,
            "reviewSchema": REVIEW_SCHEMA if design or qa_flow or product_flow else build_review_schema(it),
            "allowedTools": SWARM_ALLOWED_TOOLS, "disallowedTools": SWARM_DISALLOWED_TOOLS,
            # Web search and fetch: off for builders and testers; a product lens turns it on (product.prep).
            "web": False,
            "promptContext": {"request": i.get("description") or "", "branch": i.get("branch") or "",
                              "round": str(rnd), "item": item_text, "permissions": granted["text"],
                              "spec": i.get("specBrief") or "", "itemGuide": guide, "learnings": learnings,
                              "precedence": team_mod.PRECEDENCE,
                              "team": team_mod.team_roster([_mapping(x) for x in _list(graph.get("items"))], it)
                              if design else "",
                              "specTask": team_mod.spec_task(it) if design else ""},
            "reviewContext": {"request": i.get("description") or "", "branch": i.get("branch") or "",
                              "round": str(rnd), "item": item_text, "spec": i.get("specBrief") or "",
                              "reviewFocus": review_focus, "precedence": team_mod.PRECEDENCE,
                              "learnings": review_learnings,
                              # What the run's required review skill found in earlier rounds, with the lead's
                              # rulings: a reviewer names a finding it sees again (`sameAs`) instead of a new one.
                              "skillHistory": str(i.get("skillHistory") or "")},
            **over,
        }, [f"[swarm_item_prep] {it['id']}: {'designer (design role)' if design else 'tester' if qa_flow else 'product lens' if product_flow else 'implementer'} rung {rung} ({rung_reason}), "
            f"reviewer rung {review_rung} ({review_reason}), "
            f"cap ${cap}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_item_prep", e)


def _item_guides(it: dict, round_items: list[dict], team_mod) -> tuple[str, str]:
    """``(itemGuide, reviewFocus)``: what the item's agent and its reviewer are told about who owns what.
    A designer writes its part's document and nothing of the lead's; a build item reads its own part's
    document, the architecture and the seams, not every other part's."""
    by_id = {str(x.get("id")): x for x in round_items}
    if team_mod.is_design(it):
        mine = ", ".join(f"`{p}`" for p in team_mod.owns(it)) or "(none listed)"
        waiting = [x.get("id") for x in round_items if it.get("id") in (x.get("dependsOn") or [])]
        guide = (f"Your document: {mine}. You may write only that." + (
            f" Build items already waiting for your design: {', '.join(map(str, waiting))}; each must be buildable "
            "from your document alone." if waiting else ""))
        focus = ("THIS IS A DESIGN ITEM of a design team: judge this ONE document, not code and not the other parts. "
                 "Accept it if (1) it agrees with `design/architecture.md`, (2) its proposed items could each be built "
                 f"from it alone, and (3) it changed only the files it owns ({mine}). Do NOT reject it for what is not "
                 "this architect's to settle: a conflict or gap with another part's document (post it with `board "
                 "decide`; the lead settles every seam right after the design), or `.cc/design.md` and `.cc/checks/` "
                 "being absent (the lead writes them after the design). Do not run anything.")
        return guide, focus
    docs = []
    for d in (str(x) for x in it.get("dependsOn") or []):
        dep = by_id.get(d) or {}
        if team_mod.is_design(dep):
            docs += [p for p in team_mod.owns(dep) if p.startswith("design/") and p.endswith(".md")]
    granted = [p for p in team_mod.owns(it) if team_mod.is_protected(p)]
    guide = ""
    if docs:
        guide = ("YOUR PART'S DESIGN: " + ", ".join(f"`{p}`" for p in docs) + ", with `design/architecture.md` and "
                 "the seams in `.cc/design.md`. Other parts' design documents are not yours to read or follow; their "
                 "seams are in `.cc/design.md`.")
    if granted:
        guide += ("\nThe lead architect handed you its file(s) " + ", ".join(f"`{p}`" for p in granted)
                  + " for this item; change them only as the brief says.")
    guide += ("\nThe lead architect's files (`design/architecture.md`, `.cc/design.md`, the spec, `.cc/checks*`) are "
              "not yours" + (" beyond what it handed you" if granted else "")
              + ": the harness puts back any change to them when the round's work ends. When one is wrong, post "
              "`board decide` with the evidence.")
    return guide.strip(), ""


def _team_reports(run: str) -> list[dict]:
    """Each part's last design report, with its proposals' ids prefixed by the part (two architects naming an
    item `parser` must not collide) and its own dependencies renamed to match."""
    latest: dict = {}
    for r in (_round_facts(run, 0, REPORT_KIND) if run else []):
        latest[r.get("item")] = {**r, "attempts": (latest.get(r.get("item")) or {}).get("attempts", 0) + 1}
    out = []
    for r in latest.values():
        part = str(r.get("item") or "").removeprefix("design-")
        def norm(x: str) -> str:
            x = _slug(x) or "x"
            return x if x.startswith(part) else f"{part}-{x}"
        # In R118 two designers proposed their own assignment as a build item.
        # The design review already owns any unfinished part of that assignment.
        proposals = [_mapping(x) for x in _list(r.get("proposedItems")) if str(_mapping(x).get("id") or "").strip()]
        items = [x for x in proposals if not (x.get("kind") == "design" and x["id"] == r.get("item"))]
        names = {str(x["id"]).strip(): norm(str(x["id"])) for x in items}
        repeated = {str(x["id"]).strip() for x in proposals} - names.keys()
        r["proposedItems"] = [{**x, "id": names[str(x["id"]).strip()], "kind": x.get("kind") or "feature",
                               "rung": int(x.get("rung") or 0), "title": x.get("title") or x["id"],
                               "brief": x.get("brief") or "",
                               "dependsOn": [names.get(str(d).strip(), str(d).strip()) for d in _list(x.get("dependsOn"))
                                             if str(d).strip() not in repeated],
                               # its checks are this part's, renamed as they are below
                               "checks": [norm(str(c)) for c in _list(x.get("checks")) if str(c).strip()]}
                              for x in items]
        r["proposedChecks"] = [{**_mapping(c), "id": norm(str(_mapping(c).get("id"))),
                                "covers": _list(_mapping(c).get("covers"))}
                               for c in _list(r.get("proposedChecks")) if _mapping(c).get("id") and _mapping(c).get("command")]
        out.append(r)
    return out


def assemble_plan(reports: list[dict], integ: dict, *, existing=(), operations=None) -> dict:
    """The run's plan from the design team's proposals and the lead's changes to them: the lead drops, adds and
    replaces (same id); it never re-types what it keeps."""
    drop_items = {str(x).strip() for x in _list(integ.get("dropItems"))}
    drop_checks = {str(x).strip() for x in _list(integ.get("dropChecks"))}
    items: dict = {}
    checks: dict = {}
    for r in reports:
        for x in r.get("proposedItems") or []:
            if x["id"] not in drop_items:
                items[x["id"]] = x
        for c in r.get("proposedChecks") or []:
            if c["id"] not in drop_checks:
                checks[c["id"]] = c
    for x in (_mapping(v) for v in _list(integ.get("items"))):
        if str(x.get("id") or "").strip():
            items[str(x["id"]).strip()] = {**items.get(str(x["id"]).strip(), {}), **x, "id": str(x["id"]).strip()}
    for c in (_mapping(v) for v in _list(integ.get("checks"))):
        if str(c.get("id") or "").strip():
            checks[str(c["id"]).strip()] = {**checks.get(str(c["id"]).strip(), {}), **c, "id": str(c["id"]).strip()}
    # Keep one writer per file. Bind aliases to the surviving script before
    # attaching the client requirements, or deduplication drops those requirements.
    clients = _list(integ.get("publicClients"))
    selected = {str(_mapping(c).get("check") or "").strip() for c in clients}
    for check in existing:
        if check["id"] in selected and check["id"] not in _list(integ.get("retireChecks")):
            checks.setdefault(check["id"], dict(check))
    by_file = {}
    kept_checks = []
    for key, check in checks.items():
        path = check.get("file")
        if path and path in by_file:
            checks[key] = by_file[path]
            continue
        by_file[path] = check
        kept_checks.append(check)
    # Group by the caller. Per-operation assignments in R108 sent the Python
    # contract comparison back to a Rust example that never selected a view.
    # With several interfaces only the lead knows which calls belong to each.
    if len(selected) != 1:
        operations = None
    for client in clients:
        calls = [f"- {c['example']} Control: {c.get('control', '')}"
                 for c in _list(_mapping(client).get("calls")) if _mapping(c).get("example")]
        if not calls and not operations:
            continue
        scenario = "\nExercise through the same public entry point:\n" + "\n".join(calls)
        if operations:
            scenario += "\nSupplied declarations for this interface (respect the requested scope):\n"
            scenario += "\n".join(f"- {call} {detail}".rstrip() for call, detail in operations.items())
        item = items.get(str(client.get("item") or "").strip())
        check = checks.get(str(client.get("check") or "").strip())
        if item is not None:
            item["brief"] = str(item.get("brief") or "") + scenario
            if check and check["id"] not in _list(item.get("checks")):
                item["checks"] = [*_list(item.get("checks")), check["id"]]
        if check is not None:
            prior = str(check.get("scenario") or "")
            if operations:
                names = list(dict.fromkeys(call.partition("(")[0] for call in operations))
                check["operations"] = names
                # R030 treated the earlier, shorter coverage list as an exclusion.
                # OpenSpec reserves covers for exact scenario names.
                if check.get("covers") and _mapping(integ.get("spec")).get("kind") != "openspec":
                    check["covers"] = list(dict.fromkeys([*check["covers"], *(f"Public client: {n}" for n in names)]))
                scope = ("Exercise all assigned public operations in this script, including those with separate "
                         "component checks. Use real changed and unchanged inputs, including a breaking change "
                         "for a contract comparison.\n")
                if not prior.startswith(scope):
                    prior = scope + prior
            check["scenario"] = prior if prior.endswith(scenario) else prior + scenario
            check["written"] = False  # one author extends the client while the items build
    known = set(items)
    for x in items.values():  # a dependency on something dropped or never proposed is not a dependency
        x["dependsOn"] = [d for d in _list(x.get("dependsOn")) if d in known and d != x["id"]]
    return {"items": list(items.values()), "checks": kept_checks, "retireChecks": _list(integ.get("retireChecks")),
            "experience": _mapping(integ.get("experience")), "appType": integ.get("appType"),
            "checkLevels": _list(integ.get("checkLevels")), "screens": _list(integ.get("screens")),
            "stacks": _list(integ.get("stacks")),
            "spec": _mapping(integ.get("spec")), "design": _mapping(integ.get("design")),
            "verification": _mapping(integ.get("verification")), "projectTests": _mapping(integ.get("projectTests")),
            "decisions": str(integ.get("decisions") or ""), "domain": str(integ.get("domain") or "")}


@worker_task(task_definition_name="swarm_gap_dispatch")
def swarm_gap_dispatch(task):
    """The lead's review found pieces missing: one gap-filler architect each, all at once, like the design team
    (none, and nothing to wait for, when the review found no gap)."""
    i = task.input_data or {}
    try:
        from swarm import team as team_mod
        review = _mapping(_mapping(i.get("review")).get("structured"))
        from swarm import spec as spec_mod
        kind = str(_mapping(review.get("spec")).get("kind") or spec_mod.spec_mode(i.get("specs")) or "none")
        # Only OpenSpec has a capability per new part. In R118 a documentation
        # gap started a second designer for the shared TLA+ model the lead had just fixed.
        gaps = team_mod.design_items({"team": True, "parts": [{**_mapping(g), "id": "gap-" + str(_mapping(g).get("id") or "")}
                                                              for g in _list(review.get("gaps"))]},
                                     "auto", spec_kind="openspec" if kind == "openspec" else "none")
        out, line = _dispatch(i, gaps, 0, protect=False, graph="gap_graph")
        return ok(task, {**out, "gaps": [g["id"] for g in gaps]},
                  [f"[swarm_gap_dispatch] {len(gaps)} gap-filler(s): {', '.join(g['id'] for g in gaps) or 'none'}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_gap_dispatch", e)


@worker_task(task_definition_name="swarm_assemble")
def swarm_assemble(task):
    """The plan of a design team's run: the architects' proposals with the integrating lead's changes."""
    i = task.input_data or {}
    try:
        reports = _team_reports(str(i.get("runId") or ""))
        integ = _mapping(_mapping(i.get("integrate")).get("structured"))
        from swarm import spec as spec_mod
        work = str(i.get("workdir") or "")
        plan = assemble_plan(reports, integ, existing=spec_mod.read_checks(work) if work else (),
                             operations=experience.public_operations(work, i.get("description"))
                             if work and integ.get("publicClients") else None)
        proposed = sum(len(r.get("proposedItems") or []) for r in reports)
        return ok(task, {"structured": plan},
                  [f"[swarm_assemble] {len(plan['items'])} item(s) and {len(plan['checks'])} check(s) from {len(reports)} "
                   f"part design(s) ({proposed} item(s) proposed; the lead dropped {len(_list(integ.get('dropItems')))}, "
                   f"added or replaced {len(_list(integ.get('items')))})"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_assemble", e)


@worker_task(task_definition_name="swarm_design_fold")
def swarm_design_fold(task):
    """After the design team: what each part's architect designed, provides, requires and proposes, with its
    review's verdict and the board's open questions and conflicts, as the text the integrating lead reads."""
    i = task.input_data or {}
    try:
        from common import team_board
        run = str(i.get("runId") or "")
        evidence = _reader_reports(i)
        kickoff = _mapping(_mapping(i.get("kickoff")).get("structured"))
        kind = str(_mapping(kickoff.get("spec")).get("kind") or "none")
        if evidence and (not i.get("allowReadPlan") or _mapping(kickoff.get("spec")).get("kind") != "none"):
            evidence["readComplete"] = False
        reports = _team_reports(run)
        if not reports:
            # The lead's kickoff chose no team (a hello-world): the lead plans alone. Reviewing zero designs called the
            # whole program a gap and an architect designed it (run R204).
            return ok(task, {**evidence, "text": "", "parts": 0, "specTask": "", "team": "solo"}, ["[swarm_design_fold] no design team"])
        # In R118 the last design-spec attempt still exceeded the TLC bound. Finishing
        # the design graph does not establish that the model passed.
        spec_task = {"openspec": "THE SPEC (OpenSpec): each architect wrote its part's capability in "
                                 "`.cc/openspec/specs/<part>/spec.md`. Fix only conflicts between them; every scenario "
                                 "must stay proven by a check (`covers`). Return spec.kind \"openspec\".",
                     "tla": "THE SPEC (TLA+): use the design-spec report and latest TLC feedback. "
                            'Return spec.kind "tla".',
                     "none": "THE SPEC: none for this run; return spec.kind \"none\"."}.get(kind, "")
        board = team_board.fold_board(run)
        parts = []
        for r in reports:
            parts.append(
                f"### {r.get('item')} ({'accepted' if r.get('accepted') else 'STILL NOT ACCEPTED after its reworks: you must settle it'} "
                f"by its review after {r['attempts']} attempt(s): {r.get('reviewNotes')})\nDocument(s): {', '.join(_list(r.get('files'))) or 'none'}\n"
                f"Summary: {r.get('summary')}\nProvides: {r.get('provides') or '-'}\nRequires: {r.get('requires') or '-'}\n"
                f"Blockers (seams it could not satisfy): {json.dumps(_list(r.get('blockers'))) if r.get('blockers') else 'none'}\n"
                f"Proposed items: {json.dumps(_list(r.get('proposedItems')))}\n"
                f"Proposed checks: {json.dumps(_list(r.get('proposedChecks')))}")
        lessons = [x.get("text") for x in board.get("lessons") or []][-40:]
        open_q = [x.get("text") for x in board.get("directives") or []][-40:]
        text = ("THE ARCHITECTS have designed the subsystems you split the system into, each on its own. Their work:\n\n"
                + "\n\n".join(parts)
                + ("\n\nWhat they agreed on the board:\n" + "\n".join(f"- {x}" for x in lessons) if lessons else "")
                + ("\n\nQuestions and conflicts still open for you:\n" + "\n".join(f"- {x}" for x in open_q) if open_q else ""))
        return ok(task, {**evidence, "text": text, "parts": len(reports), "specTask": spec_task, "specKind": kind, "team": "team",
                         "accepted": sum(1 for r in reports if r.get("accepted"))},
                  [f"[swarm_design_fold] {len(reports)} part design(s), "
                   f"{sum(1 for r in reports if r.get('accepted'))} accepted; {len(lessons)} lesson(s), {len(open_q)} open"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_design_fold", e)


def _own_check_tasks(work: str, it: dict, rnd: int, run: str = "") -> dict:
    from swarm import measure
    try:
        return measure.own_check_tasks(work, it, rnd, run) if work and rnd >= 1 else dict(measure.OWN_NONE)
    except Exception:  # noqa: BLE001 - a check list the harness cannot read stops no item: its checks prove nothing
        logging.getLogger("coding-harness.workers").warning("no own checks for %s", it.get("id"), exc_info=True)
        return dict(measure.OWN_NONE)


def _own_results(joined) -> list[dict]:
    from swarm import measure
    return measure.own_results(joined)


def _verification_blockers(item, own, work, run):
    from swarm import fix_targets
    if not fix_targets.is_fix(item) or item.get("flow") in ("qa", "product", "deploy"):
        return []
    expected = fix_targets.for_items(work, [item], run)
    matched = [r for r in own if any((r.get("id"), r.get("command"), bool(r.get("fixTarget"))) ==
                                      (c.get("id"), c.get("command"), bool(c.get("fixTarget"))) for c in expected)]
    return [r for r in own if verification.blocked(r)] + verification.missing(expected, matched)


def _own_reds(own: list | None) -> str:
    """What the item's own checks said when one is still red ("" when none is): each with its command, exit code and
    the end of its output, for the agent that takes the item up again."""
    from swarm import measure
    red = [_mapping(r) for r in _list(own) if measure.own_red(_mapping(r))]
    if not red:
        return ""
    return ("not accepted by the harness: " + ("the check this item fixes is" if len(red) == 1
                                               else f"{len(red)} of the checks this item fixes are")
            + " still red. The harness ran " + ("it" if len(red) == 1 else "them")
            + " on the tree as you left it:\n"
            + "\n".join(f"- {r.get('id')} (`{r.get('command')}`) exit {r.get('exitCode')} in "
                        f"{float(r.get('seconds') or 0):.0f} s:\n{str(r.get('output') or '')[-700:]}" for r in red[:3])
            + ("\n… and " + ", ".join(str(r.get("id")) for r in red[3:]) if len(red) > 3 else ""))


def _harness_rejection(it: dict, s: dict, out: dict, work: str, own: list | None = None, run: str = "") -> str:
    """Why the harness rejects an item whatever its review says ("" when it does not): a designer writing outside what
    it owns or with an unsound spec, a stage's own release rule (product, QA), an agent that ended
    before reporting, one that reports its item unfinished, or a fix whose own check (``own``: the results of the
    item's check_run tasks) is still red. Computed before the review (``swarm_item_reviewing`` skips the review when
    it is not "") and applied by ``swarm_item_release``."""
    from swarm import team as team_mod
    design = team_mod.is_design(it)
    flow = str(it.get("flow") or "")
    if design:
        strays = team_mod.outside_owns(it, _list(s.get("files")), work)
        if strays:
            return (f"not accepted by the harness: a designer writes only what it owns "
                    f"({', '.join(team_mod.owns(it)) or 'nothing listed'}), and it reported {', '.join(strays[:8])}.")
        # The spec is checked by the step that wrote it: an architect's own capability (or the TLA+ model) must be sound
        # and covered by its own checks before the plan is made; a defect goes back to that architect.
        spec_problems = team_mod.lint_part(work, it, s) if work else []
        if spec_problems:
            return "not accepted by the harness: your spec is not ready:\n" + "\n".join(f"- {p}" for p in spec_problems[:30])
    if flow == "product" and s:
        from common import product as product_mod
        problem = product_mod.release_problem(s)
        if problem:
            return f"not accepted by the harness: {problem}"
    if flow == "qa" and s:
        from common import qa as qa_mod
        # Its tests are the ones on disk, whatever its last message said.
        listed = qa_mod.read_manifest(work, it["id"]) if work else []
        problem = qa_mod.release_problem({**s, "tests": _list(s.get("tests")) or listed})
        if problem:
            return f"not accepted by the harness: {problem}"
    # An item whose own agent reported nothing (it ran out of budget or turns before its report) is not done: fix run
    # R286 recorded items accepted whose implementer and reviewer had both run out with no file changed.
    if flow not in ("qa", "product") and not s and str(out.get("status") or "").startswith("error"):
        return f"not accepted by the harness: its agent ended ({out.get('status') or 'no status'}) before reporting anything"
    # An item its own agent says is not finished is not done, whatever its review says (run R169: report-render was
    # accepted with nothing rendered and its imports missing). It goes back to an agent like a rejected one.
    if not design and s and s.get("done") is False:
        return ("not accepted by the harness: its agent reported it is not finished"
                + (": " + "; ".join(str(b) for b in _list(s.get("blockers"))[:5]) if _list(s.get("blockers")) else ""))
    # A fix is accepted on proof: a check it names that is still red sends it back, with what the check said.
    blockers = _verification_blockers(it, own or [], work, run)
    if blockers:
        return "Verification blocked. " + " ".join(map(verification.describe, blockers))
    rejection = _own_reds(own)
    if rejection:
        return rejection
    from swarm import fix_targets
    if not design and flow in ("", "build", "swarm") and fix_targets.is_fix(it):
        def proof_key(check):
            return check.get("id"), check.get("command"), bool(check.get("fixTarget"))
        passed = {proof_key(r) for r in own or [] if r.get("exitCode") == 0 and not r.get("stoppedBy")}
        missing = [c["id"] for c in fix_targets.for_items(work, [it], run) if proof_key(c) not in passed]
        if missing:
            return "Targeted verification has no passing result for " + ", ".join(missing)
    return ""


@worker_task(task_definition_name="swarm_item_reviewing", thread_count=_polling.item_step_threads())
def swarm_item_reviewing(task):
    """Mark an item "in review" on the board for the time its reviewer is at work."""
    i = task.input_data or {}
    try:
        from common import team_board
        from swarm import team as team_mod
        run, item = str(i.get("runId") or ""), str(i.get("itemId") or "")
        summary = str(_mapping(_mapping(i.get("work")).get("structured")).get("summary") or "")
        # An item the harness will reject whatever a review says is not reviewed: the review session was pure cost (the
        # workflow's review switch reads this; release applies the same rejection).
        work_out = _mapping(i.get("work"))
        own = _own_results(i.get("ownChecks"))
        rejection = _harness_rejection(_mapping(i.get("item")), _mapping(work_out.get("structured")), work_out,
                                       str(i.get("workdir") or ""), own, run)
        # Round zero's design parts are integrated by the lead (team.lead_reviews).
        from common import skills as skills_mod
        try:
            required = skills_mod.for_role(i.get("skills"), "review")[1]
        except ValueError:
            required = []
        by_lead = not rejection and team_mod.lead_reviews(_mapping(i.get("item")), required)
        why = rejection or (team_mod.lead_reviews_note(_mapping(i.get("item"))) if by_lead else "")
        if run and item and not by_lead:
            team_board.set_state(run, "harness", item, team_board.REVIEW, attempt=int(i.get("round") or 0),
                                 reason=("its reviewer is checking it" + (f"; the agent reported: {summary}" if summary else ""))[:400])
        skip = bool(rejection) or by_lead
        # What the reviewer is told of the item's own checks: it cannot run them, and need not guess.
        from swarm import measure as _measure
        ran = "; ".join(f"`{r.get('id')}` " + ("passed" if r.get("exitCode") == 0 else
                                               f"failed (exit {r.get('exitCode')})" if _measure.own_red(r) else
                                               f"gave no answer (exit {r.get('exitCode')}: stopped or not run)")
                        + f" in {float(r.get('seconds') or 0):.1f} s" for r in own)
        return ok(task, {"item": item, "review": "skip" if skip else "run", "why": why[:600],
                         "checksRan": (f"THE HARNESS RAN THE CHECKS THIS ITEM FIXES, on the tree as its agent left it: {ran}."
                                       if own else ""),
                         "ownChecks": [{k: r.get(k) for k in ("id", "exitCode", "seconds", "outcome", "owner", "recovery")} for r in own]},
                  [f"[swarm_item_reviewing] {item} " + (f"is not reviewed: {why[:300]}" if skip else "is in review")
                   + (f" (its own checks: {ran})" if own else "")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_item_reviewing", e)


# What a build session needs to do real work, before any share of the room: twice the average session of its rung
# (rung 0 averages $0.50 a session, rung_policy.RUNG_COST over 1,286 work sessions). Below it a session reads and runs
# out: fix run R286 started 55 items with $0.50 to $0.59 a session, and every implementer and reviewer, in both its
# rounds, hit its cap after 2 or 3 turns with no file changed ($113 for nothing). QA rounds have had this rule since
# run R051 (common/qa.py MIN_SESSION_USD).
SESSION_USD = 0.50


def _granted_since(run: str, work: str) -> bool:
    """Was a permission granted on the run (a network host, a write root, a decision; not money) since this clone's
    last measurement? Then a check that failed on this tree for want of it runs again (measure_plan rule 3b)."""
    from common import blackboard as bb, measure_plan
    try:
        # When the clone was last measured: the file's own time moves with every pass an item's own check records
        # between two measurements (measure_plan.checkpoint), and a grant made before such a pass would be missed.
        since = float(measure_plan.last_measurement(work).get("at") or 0) \
            or os.path.getmtime(os.path.join(work, measure_plan.LAST_MEASUREMENT))
    except (OSError, TypeError, ValueError):
        return False
    return bool(run) and any(_mapping(f.get("data")).get("decision") == "grant"
                             and _mapping(f.get("data")).get("kind") != "budget" and float(f.get("ts") or 0) > since
                             for f in bb.read_facts(run, kind="permission_decision"))


def run_session_floor(run: str) -> float:
    """One and a half times the median cost of this run's finished build sessions (at least three of them), else 0."""
    import statistics
    from common import blackboard as bb
    costs = [float(_mapping(f.get("data")).get("costUsd") or 0) for f in bb.read_facts(run, kind=REPORT_KIND)
             if _mapping(f.get("data")).get("status") == "success" and float(_mapping(f.get("data")).get("costUsd") or 0) > 0]
    return round(1.5 * statistics.median(costs), 2) if len(costs) >= 3 else 0.0


def _session_floor(run: str, it: dict) -> float:
    """The least a session of this item may start with: twice its rung's average session, and, when the item (or the
    one it replaces) last ran out of budget, twice the cap it ran out of. The same item is never started again on the
    cap it already could not finish on."""
    from common import blackboard as bb, rung_policy
    # QA charters and product lenses carry a nominal top rung (99, clipped later): the floor uses a real one.
    floor = 2 * SESSION_USD * rung_policy.rung_cost(min(max(int(it.get("rung") or 0), 0), len(rung_policy.RUNG_COST) - 1))
    if run:
        # What this run's finished build sessions really cost: a floor below it starts sessions that cannot finish.
        # Run face0176's sessions cost $3 to $5 while the floor was $1: 17 of 94 ran out of their cap (2026-12-03).
        floor = max(floor, run_session_floor(run))
        names = {str(it.get("id"))} | {str(x) for x in _list(it.get("replaces"))}
        ran_out = any(str(_mapping(f.get("data")).get("item")) in names
                      and _mapping(f.get("data")).get("status") == "error_max_budget_usd"
                      for f in bb.read_facts(run, kind=REPORT_KIND))
        if ran_out:
            caps = [float(_mapping(f.get("data")).get("capUsd") or 0) for f in bb.read_facts(run, kind="dispatch")
                    if str(_mapping(f.get("data")).get("item")) in names]
            floor = max(floor, 2 * max(caps or [0.0]))
    return round(floor, 2)


# What a review session needs: twice the median review session of the run (three at least), and never less than
# REVIEW_FLOOR_USD. Reviews read and judge; they cost a fraction of a build: across 833 reviews on this host the
# median was $0.47 and the 90th percentile $0.94 (2026-12-04). Each reviewer was reserved its implementer's floor, so
# run R134's round 1 reserved about $47 for 15 items that spent $18.66, and left console-migrate and console-gitlab
# out for "budget" with $28 of its $60 unspent: they waited a round for money the run had.
REVIEW_FLOOR_USD = 2 * SESSION_USD


def _review_floor(run: str) -> float:
    import statistics
    from common import blackboard as bb, budget_gate
    if not run:
        return REVIEW_FLOOR_USD
    by: dict[str, float] = {}
    for f in bb.read_facts(run, kind=budget_gate.SPEND_KIND):
        a = str(f.get("author") or "")
        if a.startswith("review:"):
            by[a] = by.get(a, 0.0) + float(_mapping(f.get("data")).get("usd") or 0)
    costs = [v for v in by.values() if v > 0]
    return round(max(REVIEW_FLOOR_USD, 2 * statistics.median(costs) if len(costs) >= 3 else 0.0), 2)


def _affordable(run: str, rnd: int, ceiling: float, items: list[dict]) -> tuple[list[dict], list[dict], float]:
    """``(start, wait, room)``: the items the room pays for, an implementer at its session floor and a reviewer at a
    review's (``_review_floor``), in the order given; the rest wait for budget. With no ceiling everything starts. A
    round never starts sessions it cannot pay for: when none fits, nothing starts and the round's review asks for
    budget (swarm_round)."""
    if not run or ceiling <= 0:
        return list(items), [], 0.0
    room = _room(run, rnd, ceiling)
    review = _review_floor(run)
    start, wait = [], []
    for it in items:
        if str(it.get("flow") or "") in ("qa", "product"):
            start.append(it)  # their own budget rules (common/qa.py plan_round, product.DEEP_SESSION_USD) apply
            continue
        need = _session_floor(run, it) + review
        if room >= need:
            start.append(it)
            room -= need
        else:
            wait.append(it)
    return start, wait, room


def _room(run: str, rnd: int, ceiling: float) -> float:
    """What a session that starts now may count on: the ceiling, less what the run has spent, less what the
    attempts now running may still spend (its agent's cap, and its reviewer's when the attempt is reviewed in its own
    loop, a rework (team.lead_reviews), less what those have spent since the attempt started)."""
    from common import blackboard as bb, budget_gate
    spend = [f for f in bb.read_facts(run, kind=budget_gate.SPEND_KIND)]
    reported = {(str(r.get("item")), int(r.get("attempt") or 1)) for r in _round_facts(run, rnd, REPORT_KIND)}
    held = 0.0
    for f in bb.read_facts(run, kind="dispatch"):
        d = _mapping(f.get("data"))
        key = (str(d.get("item")), int(d.get("attempt") or 1))
        if d.get("round") != rnd or key in reported or not d.get("capUsd"):
            continue
        authors = (f"agent:{key[0]}", f"review:{key[0]}")
        used = sum(float(_mapping(s.get("data")).get("usd") or 0) for s in spend
                   if s.get("author") in authors and float(s.get("ts") or 0) >= float(f.get("ts") or 0))
        from swarm import team as team_mod
        sessions = 1 if team_mod.lead_reviews(d) else 2
        held += max(sessions * float(d["capUsd"]) - used, 0.0)
    return float(ceiling) - budget_gate.read_spend(run)["usd"] - held


# How often an item that waits for money looks again: a grant, or a reservation given back by an item that finished
# under it, starts the item within this (when to poll again, never a deadline).
BUDGET_RECHECK_S = 10
_BUDGET_LOCK = threading.Lock()


@contextlib.contextmanager
def _budget_lock(work: str):
    """One item at a time decides whether the money left pays for it and reserves it: items that start side by side
    would each see the same dollars. A run's items run on one machine (its worker domain), so a lock in its tree is
    enough; the thread lock covers the threads of one worker process."""
    with _BUDGET_LOCK:
        if not work or not os.path.isdir(work):
            yield
            return
        os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
        with open(os.path.join(work, ".cc-cache", "budget.lock"), "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield


def _session_need(run: str, it: dict) -> float:
    """Reserve the builder and reviewer together. A first design attempt uses the design lead."""
    flow = str(it.get("flow") or "")
    if flow in ("qa", "product"):
        from common import product as product_mod, qa as qa_mod
        deep = flow == "product" and str(it.get("lens") or "") in product_mod.DEEP_LENSES
        return 2 * (product_mod.DEEP_SESSION_USD if deep else qa_mod.MIN_SESSION_USD)
    from swarm import team as team_mod
    return _session_floor(run, it) + (0.0 if team_mod.lead_reviews(it) else _review_floor(run))


def _budget_gate(run: str, rnd: int, ceiling: float, it: dict) -> dict:
    """Whether an attempt of ``it`` may start now: ``{"state": "go" | "wait" | "no", "need", "room"}``. ``go``: the
    money left pays for its sessions. ``wait``: it does not; the item waits in its round, and starts the moment money
    comes (an approver's grant, or what an item that finished under its reservation gives back). ``no``: an approver
    said no to more money at this ceiling. The person's rule (2026-12-04): nobody is ever stuck because of funding, and
    when more is needed a person is asked at once. Run R015 left 13 items "waiting for budget" until its round
    ended, with $75 its person had added during the round unused: the round chose what it could pay for when it
    began, and read the ceiling again only at the next round."""
    if not run or ceiling <= 0:
        return {"state": "go", "need": 0.0, "room": 0.0}
    from common import permissions as perm_mod
    if perm_mod.budget_denied(run, ceiling):
        return {"state": "no", "need": 0.0, "room": 0.0}
    need, room = _session_need(run, it), _room(run, rnd, ceiling)
    return {"state": "go" if room >= need else "wait", "need": round(need, 2), "room": round(room, 2)}


def _ceiling_reached(run: str, ceiling, rnd: int = 0) -> bool:
    """Whether a QA round has no room for another charter: a tester and a challenger at what a session needs
    (qa.MIN_SESSION_USD), counting what the sessions now running may still spend. Then no charter starts and none
    is sent back to a tester: its report stands as it is and the lead's review sees it. A check on what was
    already spent let a round of sixteen charters, each reworked, run 30% past a $30 ceiling (QA run R023)."""
    from common import qa as qa_mod
    from common import permissions as perm_mod
    try:
        limit = perm_mod.ceiling(run, ceiling)
    except (TypeError, ValueError):
        return False
    return bool(run) and limit > 0 and _room(run, rnd, limit) < 2 * qa_mod.MIN_SESSION_USD


def _file_changes(session_output: dict) -> list[dict]:
    """A session's per-file changes (the coding_agent task's ``fileChanges``), without the harness's own folders."""
    return [{"path": str(c.get("path")), "status": str(c.get("status") or "M")}
            for c in map(_mapping, _list(_mapping(session_output).get("fileChanges")))
            if c.get("path") and not str(c.get("path")).startswith((".cc-cache/", ".cc-worktrees/"))][:400]


# Releases are mostly waiting (the board): one per item of a wide round at once, not four.
@worker_task(task_definition_name="swarm_item_release", thread_count=_polling.item_step_threads())
def swarm_item_release(task):
    """Record one attempt of an item (build, then review) and decide whether its loop runs again: a rework when its
    review did not accept it (once; a rung up when the miss was the agent's), or more of a session that did not
    finish. What waits on the item is its round's graph's business: the next wave starts when this one ends."""
    i = task.input_data or {}
    try:
        from common import team_board
        from common import blackboard as bb
        it = _mapping(i.get("item"))
        run, rnd, work = str(i.get("runId") or ""), int(i.get("round") or 0), str(i.get("workdir") or "")
        out, rev = _mapping(i.get("work")), _mapping(i.get("review"))
        if str(i.get("reviewing") or "") == "skip":
            # In the item's loop, a review skipped this attempt would read as the last attempt's review.
            rev = {}
        s, r = _mapping(out.get("structured")), _mapping(rev.get("structured"))
        # A review that never answered (or was skipped) decides nothing: the agent's own report does. It defaulted to
        # accepted, and items whose agent and reviewer had both run out were recorded done (fix run R286).
        accepted = bool(r.get("accepted")) if r else (s.get("done") is True)
        review_said = (r.get("accepted") is True) if r else None  # the reviewer's own verdict, for its ladder
        from swarm import team as team_mod
        qa_flow = str(it.get("flow") or "") == "qa"
        product_flow = str(it.get("flow") or "") == "product"
        # A QA charter and a product lens report: never sent back, done when reported.
        reporting = qa_flow or product_flow
        from common import product as product_mod, qa as qa_mod  # their report extras, below
        # The harness's own reasons to reject (``_harness_rejection``), the same ones that skipped this item's review.
        own = _own_results(i.get("ownChecks"))
        rejection = _harness_rejection(it, s, out, work, own, run)
        if rejection:
            accepted = False
            r = {**r, "notes": (rejection + "\n" + str(r.get("notes") or "")).strip()}
        # A skill the run requires of its reviewers is a step of the review (common/skills.py): a review whose answer
        # reports nothing for it accepts nothing, whatever it says.
        unapplied = [str(x) for x in _list(rev.get("skillsUnapplied"))]
        if unapplied:
            accepted = False
            r = {**r, "notes": (f"Its review did not apply the required skill(s) {', '.join(unapplied)}, so it accepts "
                                "nothing.\n" + str(r.get("notes") or "")).strip()}
        # What the required skills found, for the lead's round review (common/skill_review.py): in the notes it reads,
        # and kept whole beside them. The skill's own report goes to the run page's fact, not to the lead's prompt.
        skill_found = [{k: v for k, v in _mapping(x).items() if k != "report"} for x in _list(rev.get("skillFindings"))]
        if skill_found:
            from common import skill_review
            listed = skill_review.pass_of(rnd, skill_found)["findings"]
            r = {**r, "notes": (str(r.get("notes") or "") + f"\n\nWhat the required skill(s) "
                                f"{', '.join(_list(rev.get('skillsRequired')))} found ({len(listed)} finding(s)):\n"
                                + (skill_review.text(listed) or "nothing")).strip()}
        # Nothing is run as an item lands but the checks a fix names (its own_checks tasks, before this step): the
        # round's measurement measures what the round did, once. The smoke check each release used to run started the
        # program again and again inside the round (person's rule, 2026-11-30).
        blockers = _verification_blockers(it, own, work, run) if not reporting else []
        cause = "verification_blocked" if blockers else ("" if accepted else _miss_cause(out))
        waits_on: list[str] = []
        if cause == "not_accepted" and run and rnd >= 1 and not team_mod.is_design(it) and s.get("done") is False:
            g = (_round_facts(run, rnd, ROUND_KIND) or [{}])[-1]
            acc = {x.get("item") for x in _round_facts(run, rnd, REPORT_KIND) if x.get("accepted")}
            # Not on an item that depends on this one in the round's graph, directly or through others: it can only
            # start once this one lands (run R124 held json-api-core and json-api-routes on each other).
            graph_deps = {str(k): [str(d) for d in _list(v)] for k, v in _mapping(g.get("deps")).items()}
            waits_on = [x for x in _waits_on(it, s, [_mapping(x).get("id") for x in _list(g.get("items"))], acc)
                        if not _depends_on(graph_deps, x, str(it["id"]))]
            if waits_on:
                cause = "waiting"  # not the agent's: no climb, and the ladder does not count it
        # Preserve the reason on design reports and attempts dispatched by an older worker.
        by_lead = not rejection and not r and str(i.get("reviewing") or "") == "skip" and int(it.get("attempt") or 1) == 1
        if by_lead:
            r = {"notes": team_mod.lead_reviews_note(it)}
        report = {"round": rnd, "item": it["id"], "kind": it.get("kind") or "item", "rung": int(i.get("rung") or 0),
                  "attempt": int(it.get("attempt") or 1), "cause": cause, "reviewAccepted": review_said,
                  **({"reviewBy": "lead"} if by_lead else {}),
                  "reviewRung": int(i.get("reviewRung") or 0), "status": out.get("status"),
                  "summary": s.get("summary") or out.get("error") or "no report", "done": s.get("done") is True,
                  "files": _list(s.get("files")), "blockers": _list(s.get("blockers")), "lessons": _list(s.get("lessons")),
                  "disputes": [{"id": str(_mapping(d).get("id") or ""), "reason": str(_mapping(d).get("reason") or "")[:1200]}
                               for d in _list(s.get("disputes")) if str(_mapping(d).get("id") or "").strip()],
                  "accepted": accepted, "reviewNotes": r.get("notes") or ("" if r else "the review did not answer"),
                  # The item's own checks as the harness ran them before its review (a fix's `fixes`).
                  "ownChecks": [{k: x.get(k) for k in ("id", "exitCode", "seconds", "outcome", "owner", "recovery")} for x in own],
                  "reviewFixed": _list(r.get("fixed")),
                  # The skills its reviewer had to apply and what they found (the round's pass, common/skill_review.py),
                  # each persona's findings, and the backend the review ran on when its profile's could not.
                  **({"reviewSkills": _list(rev.get("skillsRequired")), "skillFindings": skill_found,
                      "skillPersonas": _list(rev.get("skillPersonas")),
                      "reviewBackendOverride": str(rev.get("backendOverride") or "")}
                     if _list(rev.get("skillsRequired")) and not unapplied else {}),
                  # What each session did to the tree while it ran (created, updated, deleted), for the item's
                  # page: the agent's own list (`files`) says nothing of deletions and is only what it remembered.
                  "changes": _file_changes(out), "reviewChanges": _file_changes(rev),
                  # What the build session cost: the floor of the run's later sessions is set from it (_session_floor).
                  "costUsd": round(float(out.get("costUsd") or 0), 4),
                  **({"provides": s.get("provides") or "", "requires": s.get("requires") or "",
                      "proposedItems": _list(s.get("proposedItems")), "proposedChecks": _list(s.get("proposedChecks"))}
                     if team_mod.is_design(it) else {}),
                  **(qa_mod.report_extras(s, r, qa_mod.read_manifest(work, it["id"]) if work else []) if qa_flow else {}),
                  **(product_mod.report_extras(s, r, str(it.get("lens") or "")) if product_flow else {})}
        if not reporting and not team_mod.is_design(it):
            from swarm import verify as verify_mod
            coverage = {name: {k: str(_mapping(c).get(k) or "")[:500] for k in ("assertion", "counterexample")}
                        for name, c in _mapping(r.get("coverage")).items()}
            proof, gap = verify_mod.check_review(work, it, coverage) if review_said else ({}, "No accepting review")
            report.update(coverage=coverage, reviewedChecks=proof, reviewGap=gap, risks=_list(r.get("risks")))
        # What the item's agent was refused and needs (a write, a host, a tool, a decision) goes to the permission system
        # now, not with the round's review: the policy settles what it can, the rest reaches an approver at once (the
        # run's page, the supervisor's message). Run face0176's agents reported a refused Go cache five times in item
        # reports nobody read until the round ended (2026-12-03).
        asked = [x for x in _list(s.get("permissions")) if isinstance(x, dict) and x.get("target")]
        if run and asked and not reporting:
            from common import permissions as perm_mod
            from swarm import approval
            perm_mod.submit(run, rnd, asked, workdir=work or ".",
                            repo_key=approval.repo_key(i.get("target"), str(i.get("repoPath") or work)),
                            by=f"implementer:{it['id']}")
        nxt_item = None   # the item's next attempt in its loop, if it gets one
        # A report is done when it is in, but only when its session finished it: a lens whose session ran out of its
        # cap (or never ran) carries on from the tree on a fresh share. Product run R183's `character-bible` and
        # `scene-frames` stopped at their $4 cap with `done: false`, were marked done, and the person had to reopen them.
        continues = bool(run) and reporting and s.get("done") is not True and cause in ("cap_reached", "agent_unavailable") \
            and len([x for x in _round_facts(run, rnd, REPORT_KIND) if x.get("item") == it["id"]]) < MAX_ITEM_REWORKS
        report["continues"] = continues
        if run:
            bb.post_fact(run, "harness", REPORT_KIND, report)
            # Accepted by its review means done for now (the round's review can still hand it back);
            # "review" is only the time its reviewer is at work. Accepted items sat in "In review" until
            # the round ended and the board read as if nobody was reviewing them (run R131).
            if not continues:  # one that carries on goes back to in progress below
                team_board.set_state(run, "review", it["id"], team_board.DONE if accepted or reporting else team_board.REOPENED,
                                 reason=(verification.describe(blockers[0]) if blockers else f"its agent reports it done. {report['reviewNotes']}" if accepted and by_lead
                                         else f"accepted by its review: {report['reviewNotes']}" if accepted
                                         else f"reported; its challenger: {report['reviewNotes']}" if reporting
                                         else f"not accepted by its review: {report['reviewNotes']}")[:400])
            with git._repo_lock(work):
                attempts = [x for x in _round_facts(run, rnd, REPORT_KIND) if x.get("item") == it["id"]]
                if not accepted and team_mod.is_design(it) and rnd == 0 and len(attempts) <= team_mod.MAX_DESIGN_REWORKS:
                    # The design team's rework loop, like the build items': a design its review rejects goes back to
                    # its own architect now, with the review's notes, while its teammates' documents are there to
                    # align with; the second rework runs a rung higher. Nobody sits on a reopened design.
                    n = len(attempts)
                    again = {**it, "rung": int(it.get("rung") or 0) + 1, "attempt": n + 1,
                             "brief": str(it.get("brief") or "").split("\n\nYOUR REVIEW DID NOT ACCEPT")[0]
                             + f"\n\nYOUR REVIEW DID NOT ACCEPT YOUR DESIGN (attempt {n} of "
                             f"{team_mod.MAX_DESIGN_REWORKS + 1}). Its notes:\n{report['reviewNotes']}\n\nRework your document "
                             "now: read your teammates' current documents and the board again, make what your part "
                             "REQUIRES match what theirs PROVIDE (or raise the gap with `board decide`), and fix every "
                             "point the review made."}
                    team_board.set_state(run, "harness", it["id"], team_board.IN_PROGRESS, attempt=n + 1,
                                         reason=f"back to its architect (rework {n} of {team_mod.MAX_DESIGN_REWORKS}): "
                                                f"{report['reviewNotes']}"[:400])
                    nxt_item = again
                elif (not accepted and not team_mod.is_design(it) and rnd >= 1
                      and cause not in ("interrupted", "needs_permission", "verification_blocked")
                      and len([a for a in attempts if a.get("cause") != "waiting"]) <= MAX_ITEM_REWORKS
                      # An item that keeps saying it waits on a sibling loops at most MAX_ITEM_WAITS times more: with
                      # its waits uncounted, a probe of six such releases ran it to a seventh paid attempt.
                      and len([a for a in attempts if a.get("cause") == "waiting"]) <= MAX_ITEM_WAITS
                      # A QA charter is never sent back to a tester. What it is worth is its tests, each judged by
                      # the harness's own runs and each with its challenger's verdict; what its challenger asked
                      # for goes to the lead, who charters it. Sending whole charters back cost a session each for
                      # every objection: 13 sessions and $43 for six charters and one test (QA run R051).
                      and not reporting):
                    # Climbing when stuck: the item goes back to an agent now, one rung up when the miss was the
                    # agent's (the same rung when the session never ran or its cap ran out), with the reasons, and
                    # its dependents keep waiting for it. The round review sees it only if every attempt misses.
                    from common import rung_policy
                    n = len(attempts)
                    rung_now = int(i.get("rung") or 0)
                    climb = rung_policy.agent_fixable(cause) and cause != "waiting"
                    nxt = min(rung_now + (1 if climb else 0), max(int(i.get("maxRung") or 0), rung_now))
                    why = (report["reviewNotes"] if cause == "not_accepted" else
                           f"it said it waits for {', '.join(waits_on)}: build against their contract in the design and read their "
                           "work as it lands in the shared tree; do not wait" if cause == "waiting" else
                           f"the session did not finish ({cause}: {out.get('error') or out.get('status') or 'no output'})")
                    again = {**it, "rung": nxt, "attempt": n + 1,
                             "brief": str(it.get("brief") or "").split("\n\nYOUR LAST ATTEMPT WAS NOT ACCEPTED")[0]
                             + f"\n\nYOUR LAST ATTEMPT WAS NOT ACCEPTED (attempt {n} of {MAX_ITEM_REWORKS + 1}; this one "
                             f"runs on rung {nxt}). Why:\n{why[-2500:]}\n\nThe earlier attempt's work is on the shared "
                             "tree: start from it, fix every point above, and finish the item."}
                    team_board.set_state(run, "harness", it["id"], team_board.IN_PROGRESS, attempt=n + 1,
                                         reason=(f"attempt {n + 1} on rung {nxt}"
                                                 + (f" (up from {rung_now})" if nxt > rung_now else "")
                                                 + f": {why}")[:400])
                    nxt_item = again   # money for it: its next attempt's first step (_budget_gate)
                elif continues:
                    n = len(attempts)
                    why = f"the session did not finish ({cause}: {out.get('error') or out.get('status') or 'no output'})"
                    again = {**it, "attempt": n + 1,
                             "brief": str(it.get("brief") or "").split("\n\nYOUR LAST SESSION DID NOT FINISH")[0]
                             + f"\n\nYOUR LAST SESSION DID NOT FINISH ({why}). What it did is on the shared tree and in "
                             f"its report: {str(report['summary'])[-1500:]}\n\nCarry on from there and finish the charter."}
                    team_board.set_state(run, "harness", it["id"], team_board.IN_PROGRESS, attempt=n + 1,
                                         reason=f"attempt {n + 1}: {why}"[:400])
                    nxt_item = again   # money for it: its next attempt's first step (_budget_gate)
                # Nothing else starts from here: the round is its compiled graph (_compile_round), whose next wave
                # starts when this one ends, whatever this item's review said. An item behind a rejected one used to be
                # held until the round ended (run face0176, 2026-12-03).
        # The item's loop (swarm_item.json `attempts`) runs again with ``next`` when ``again``: a rework, a rung up when
        # the miss was the agent's, or a session that carries on. It ran as a new nested swarm_item before.
        repair = {"sessionId": ""}
        if (nxt_item and review_said is False and rev.get("sessionId") and not rejection
                and not reporting and not unapplied and cause == "not_accepted"):
            repair = {"sessionId": rev["sessionId"], "rung": int(i.get("reviewRung") or 0)}
            nxt_item["brief"] += ("\nYou rejected this item. You now own the repair. Apply the correction yourself "
                                  "in this tree and return the work report. A fresh reviewer will check your change.")
        return ok(task, {"accepted": accepted, "again": nxt_item is not None, "next": nxt_item or it,
                         "reviewRepair": repair},
                  [f"[swarm_item_release] {it['id']}: {'accepted' if accepted else 'not accepted'}"
                   + (f"; attempt {nxt_item.get('attempt')} on rung {nxt_item.get('rung')} next" if nxt_item else "")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_item_release", e)


@worker_task(task_definition_name="swarm_formal")
def swarm_formal(task):
    """The gate after planning (docs/FORMAL_SPEC_DESIGN.md): the plan gives the spec and design documents
    this run asks for (the person's choice, or the architect's), and the spec is proven before anyone
    builds from it. A TLA+ spec: TLC checks every invariant in every reachable state of the bounded model,
    every mutant must break its invariant, and the state graph becomes the trace suite the code is
    replayed against. An OpenSpec spec: well formed, and every scenario proven by an acceptance check."""
    i = task.input_data or {}
    try:
        from swarm import spec as spec_mod
        plan = _mapping(_mapping(i.get("plan")).get("structured"))
        from swarm import fix_targets
        work = str(i["workdir"])
        repair_run = os.path.isfile(os.path.join(work, fix_targets.REPAIR_MARKER))
        items = _list(plan.get("items"))
        out = spec_mod.gate(work, plan, spec_mod.spec_mode(i.get("specs")), spec_mod.design_mode(i.get("design")),
                            str(i.get("existingSpec") or ""),
                            repair=repair_run or bool(items and all(fix_targets.is_fix(it) for it in items)))
        # The team rules are part of what the plan must give: too many designers, a designer for a part
        # nothing builds on, or one that would own the lead's files goes back to the lead like a bad spec.
        from swarm import team as team_mod
        problems = team_mod.design_problems(plan, team_mod.architects_mode(i.get("architects")))
        registered = spec_mod.merge_checks(spec_mod.read_checks(work), plan)
        for item in items:
            # Only a repair run's items need single-test targets: a build's fix runs its checks as themselves.
            if repair_run:
                if not item.get("fixes"):
                    problems.append(f"Test target unresolved for {item.get('id')}: list its check IDs in fixes.")
                for name in [n for n in item.get("fixes") or []
                             if n not in fix_targets.HARNESS_COMPUTED | fix_targets.SPEC_CHECKS]:
                    check = next((c for c in registered if c["id"] == name), {})
                    if not fix_targets.target(check):
                        problems.append(f"Test target unresolved for {name}. Name the check in fixes and give it a "
                                        "fixCommand selecting the specific failing test, or the check's own script "
                                        "under .cc/checks/.")
        problems += team_mod.chain_problems(_list(plan.get("items")))
        problems += team_mod.core_problems(_list(plan.get("items")),
                                           _stacks_mod.needs_core(str(i["workdir"]), _list(plan.get("stacks"))))
        problems += team_mod.tests_problems(plan)
        problems += screen_problems(str(i["workdir"]), plan)
        # What planning changed outside `design/` and `.cc/` the harness puts back itself: a lockfile, a build cache or
        # a generated file the lead's commands rewrote while it looked around (`npm install`, `uv run`, gradle, protoc)
        # is no defect in the plan. Rejecting the plan for it cost 16 of 30 rejected first plans a whole second
        # planning session, on the most expensive model, to delete files (package-lock.json, uv.lock, a .pbxproj,
        # .gradle caches, gen/*.pb.go; runs 2026-11-10 to 2026-11-25). Only what cannot be put back is a problem.
        if plan.get("built"):
            problems.append("Plan at least one implementation item. Leave built empty.")
        put_back = team_mod.non_planning_changes(str(i["workdir"]))
        for path in put_back:
            git.restore_path(str(i["workdir"]), path)
        if put_back:
            out["putBack"] = put_back[:40]
        coded = team_mod.non_planning_changes(str(i["workdir"]))
        if coded:
            problems.append("Planning is not coding: you changed files outside `design/` and `.cc/` ("
                            + ", ".join(coded[:20]) + (" ..." if len(coded) > 20 else "")
                            + "). Delete them; whatever they were for is an item that builds it in round 1.")
        if problems:
            out.update(ok=False, summary=("the plan's design items break the team rules"
                                          if out.get("ok") else str(out.get("summary") or "")),
                       feedback="\n".join(x for x in (str(out.get("feedback") or "") if not out.get("ok") else "",
                                                       *problems) if x))
        # OpenSpec distinguishes coverage from conflicting scenarios. TLC gives the lead
        # the specific model correction directly, including any counterexample.
        text = str(out.get("feedback") or out.get("summary") or "")
        if not out.get("ok") and out.get("kind") == "openspec" and str(i.get("team") or "") == "team":
            lines = text.splitlines()
            coverage = [x for x in lines if "no check proves" in x or "which is not a scenario" in x]
            spec = [x for x in lines if x.startswith("- ") and x not in coverage]
            text = "\n".join(
                (["THE PLAN DOES NOT COVER THE SPEC (add or fix checks; do not edit the spec):"] + coverage if coverage else [])
                + (["A SPEC DEFECT reached the plan (the architects' specs were checked during design; one was changed "
                    "since). Record which subsystem's spec stands as a binding decision; do not rewrite their specs:"]
                   + spec if spec else []) + [x for x in lines if not x.startswith("- ") and x not in coverage])
        out["feedback"] = ("" if out.get("ok") else
                           "THE HARNESS REJECTED YOUR LAST PLAN; fix it (your files are still in the tree):\n" + text)
        return ok(task, out,
                  [f"[swarm_formal] spec {out.get('kind') or '?'}: {'ready' if out.get('ok') else 'not ready'}: "
                   f"{out.get('summary')}"]
                  + ([f"[swarm_formal] put back what planning changed outside design/ and .cc/: {', '.join(put_back[:10])}"]
                     if put_back else []))
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_formal", e)


AUTHOR_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}, "files": {"type": "array", "items": {"type": "string"}}},
    "required": ["summary", "files"],
}
AUTHORS_KIND = "authors"


def _author_schema(check):
    # R251 summarized a smoke as complete after adding only its setup calls.
    # Make omissions visible in this same author's result. Measurement decides the pass.
    names = check.get("operations")
    if not names:
        return AUTHOR_SCHEMA
    assertions = {"type": "object", "required": names,
                  "properties": {name: {"type": "string"} for name in names}}
    return {"type": "object", "properties": {**AUTHOR_SCHEMA["properties"], "assertions": assertions},
            "required": [*AUTHOR_SCHEMA["required"], "assertions"]}


@worker_task(task_definition_name="swarm_authoring")
def swarm_authoring(task):
    """After the architect decided: write ``.cc/checks.json`` from its list, and start one author session
    per check, plus one for the conformance adapter when there is a formal spec, all at once on the code
    role's cheapest rung. Authoring is execution, not design: it needs neither the architect's model nor
    its turn, and in one session it made planning the longest phase of a run."""
    i = task.input_data or {}
    try:
        from common import budget_gate
        work = str(i["workdir"])
        from common import formal
        from swarm import spec as spec_mod
        from swarm import fix_targets
        plan = _mapping(_mapping(i.get("plan")).get("structured"))
        checks = [_mapping(c) for c in _list(plan.get("checks")) if _mapping(c).get("id") and _mapping(c).get("command")]
        # The repository's existing checks stay (they prove what earlier runs built); the plan's new or
        # changed ones are written by an author each, the retired ones dropped.
        existing = spec_mod.read_checks(work)
        merged = spec_mod.merge_checks(existing, plan)
        os.makedirs(os.path.join(work, ".cc"), exist_ok=True)
        # The kind of product, for the learnings: a tree a product team shaped keeps the word it chose.
        from common import product as product_mod
        domain = product_mod.write_domain(work, plan.get("domain"), keep=True)
        with open(os.path.join(work, spec_mod.CHECKS_FILE), "w", encoding="utf-8") as fh:
            json.dump(merged, fh, indent=1)
        if plan.get("appType"):
            with open(os.path.join(work, ".cc", "app.json"), "w", encoding="utf-8") as fh:
                json.dump({"type": plan["appType"]}, fh, indent=1)
        if plan.get("experience"):
            experience.save(work, plan)
        write_screens(work, plan)  # each mock, its route and its items (the plan gate required them)
        run = str(i.get("runId") or "")
        # A check the repository already has, with the same command and its script in place, is not written again:
        # the plan re-listing it (a follow-up) re-authored all 30 existing checks (run R010).
        # No author for a check this build will not run (a journey, a load test, a screen: QA writes and runs its
        # own tests). Run R147 started 43 authors, 35 of them for checks its measurement was going to leave out.
        runnable = {c['id'] for c in merged if spec_mod.build_runs(work, c)}
        checks = [c for c in checks if str(c['id']) in runnable]
        if os.path.isfile(os.path.join(work, fix_targets.REPAIR_MARKER)) or (
                plan.get("items") and all(fix_targets.is_fix(item) for item in plan["items"])):
            checks = []
        have = {str(c["id"]): c for c in spec_mod.read_checks(work, indexed=True)} if checks else {}
        # A new scenario can require different assertions in the same script (CodeGraph R019).
        # Keep historical re-listings cheap. An explicitly unwritten replacement needs its author.
        def retained(c):
            previous = have.get(str(c["id"]), {})
            if not spec_mod.retains_check(previous, c):
                return False
            if c.get("written") is False and c.get("scenario") != previous.get("scenario"):
                return False
            return c.get("file") and os.path.isfile(os.path.join(work, str(c["file"])))

        checks = [c for c in checks if not retained(c)]
        # A check the lead wrote itself, a few lines that run one command and compare what it prints, has its script: no
        # author session writes it again. The author of a hello world's one check took 290 s and 77,409 tokens to
        # write 70 lines with a watchdog of their own (run R049). Marked but not written: an author, as before.
        tree = _tree_files(work)
        by_lead = [str(c["id"]) for c in checks if c.get("written") is True and c.get("file")
                   and os.path.isfile(os.path.join(work, str(c["file"])))
                   and not missing_parts(work, str(c["file"]), tree)]
        checks = [c for c in checks if str(c["id"]) not in by_lead]
        # The run's size, read once from the plan (swarm/team.py `size`): round 1's dispatch reads it.
        from swarm import team as team_mod, verify as verify_mod
        verification_plan = _mapping(plan.get("verification"))
        sized = team_mod.size(plan, spec_kind=str(i.get("specKind") or ""),
                              focuses=verify_mod.plan_focuses(verify_mod.verifiers_mode(i.get("verifiers")),
                                                              _list(verification_plan.get("focuses")),
                                                              verify_mod.risks(verification_plan.get("risks"))),
                              # The kickoff's design team, dispatched before the plan as round 0's graph.
                              designed=bool(run) and any(team_mod.is_design(_mapping(x)) for g in
                                                         _round_facts(run, 0, ROUND_KIND) for x in _list(g.get("items"))))
        if run:
            from common import blackboard as _bb
            _bb.post_fact(run, "harness", team_mod.SIZE_KIND, sized)
        # A kickoff can uncover coupling that the initial inventory missed.
        check_effort = "xhigh" if i.get("kickoffEffort") == "xhigh" else i.get("checkEffort")
        jobs = [("swarm_author_check", f"check_{_ref(c['id'])}", {"check": json.dumps(c, indent=1)},
                 f"check:{c['id']}", _author_schema(c))
                for c in checks]
        # The adapter maps the TLA+ spec onto the program: written when there is none yet, and again when
        # this run changed the spec (its actions or its state may have changed).
        adapter = os.path.join(work, ".cc", "conformance", "adapter.mjs")
        spec_changed = bool(git.git(work, "status", "--porcelain", "--", formal.SPEC_DIR, check=False).stdout.strip())
        if str(i.get("specKind") or "") == "tla" and (not os.path.isfile(adapter) or spec_changed):
            jobs.append(("swarm_author_adapter", "adapter", {}, "adapter", AUTHOR_SCHEMA))
        from common import permissions as perm_mod
        spent = budget_gate.read_spend(run)["usd"] if run else 0.0
        ceiling = perm_mod.ceiling(run, i.get("ceilingUsd"))
        # At least AUTHOR_MIN_USD each: at $0.50 a third of a run's authors ran out mid-write (run R010).
        cap = round(max((ceiling - spent) / max(4 * len(jobs), 1), AUTHOR_MIN_USD), 2) if ceiling > 0 else None
        base = {"request": i.get("description") or "", "branch": i.get("branch") or "",
                "checkRules": _templating.render_default("check_rules", {})}
        tasks, inputs = [], {}
        # Each author reads the learnings for check authors on the check (or the adapter) it writes: the run's lists
        # read once and every check ranked in one request, not once per author.
        handouts = retrospective.handouts(str(i.get("repoPath") or ""), work, roles=("check-author",),
                                          tasks=[str(ctx.get("check") or "the conformance adapter")
                                                 for _, _, ctx, _, _ in jobs], context=f"run {run}")
        for (key, ref, ctx, author, schema), handout in zip(jobs, handouts):
            handed = handout["check-author"]
            ctx = {**ctx, "learnings": handed["text"]}
            tasks.append({"name": "coding_agent", "taskReferenceName": f"author_{ref}", "type": "SIMPLE", "optional": True})
            inputs[f"author_{ref}"] = {
                "worktreePath": work, "templateKey": key, "modelRole": "code", "modelTier": 0,
                **({"effort": check_effort} if key == "swarm_author_check" else {}),
                "promptContext": {**base, **ctx}, "learningsGiven": handed["given"],
                "schema": schema, "sharedTree": True, "allowedWriteRoots": [],
                "allowedTools": SWARM_ALLOWED_TOOLS, "disallowedTools": SWARM_DISALLOWED_TOOLS,
                "feedbackCorrelationId": run, "feedbackRunId": run, "feedbackItem": author,
                **{k: i.get(k) for k in ("modelProfile", "modelPolicy", "modelPolicySource", "modelPolicySha256",
                                         "modelsConfig", "modelOverrides", "modelResolution", "skills")},
                "promptTemplate": "", "promptTemplateSource": "",
                **({"maxBudgetUsd": cap} if cap is not None else {}),
                "spendRunId": run, "spendAuthor": f"author:{author}",
            }
        # What the planned work will cost at the least, told to the people watching now when the ceiling will not
        # cover it (a notice; nothing waits on it). Run R020 asked at minute 50 and waited 263 minutes for the
        # answer; seen at the start, the ceiling can be raised while round 1 runs.
        estimate = round(sum(_session_need(run, _mapping(x)) for x in _list(plan.get("items")))
                         + (cap or 0.0) * len(jobs), 2) if run else 0.0
        if run and ceiling > 0 and estimate > ceiling - spent:
            from common import team_board
            team_board.post_exception(run, "harness", "budget", "estimate",
                                      f"the planned work needs about ${estimate:.2f} at the least (each item's first "
                                      f"session at its floor, and the check authors); ${ceiling - spent:.2f} of the "
                                      f"${ceiling:.2f} ceiling is left. Raise the ceiling now and no item waits for it.")
        # The authors write beside round 1's items, as branches of its graph (_compile_round), not before it: round 1
        # waited 9.3 min for its authors in run R020 and 10.2 min in R259, and the scripts are needed only by
        # the measurement after it (1 or 2 of ~14 implementers read one first; they build to the contract).
        if run and tasks:
            from common import blackboard as _bb
            _bb.post_fact(run, "harness", AUTHORS_KIND, {"tasks": tasks, "inputs": inputs})
        return ok(task, {"checks": len(merged), "obligations": sorted(runnable), "authorRefs": [t["taskReferenceName"] for t in tasks], "estimateUsd": estimate,
                         "newChecks": len(checks), "authors": len(tasks), "writtenByLead": by_lead,
                         "size": sized["size"], "sizeWhy": sized["why"]},
                  [f"[swarm_authoring] {len(merged)} check(s) in .cc/checks.json ({len(checks)} new or changed); "
                   f"{len(tasks)} author session(s), beside round 1's items"
                   + (f"; written by the lead: {', '.join(by_lead)}" if by_lead else "")
                   + f"; a {sized['size']} build ({sized['why']})"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_authoring", e)


def scaffold_project(work: str, *, new_project: bool, project: str, stacks_guide: str = "", authentication=False) -> dict:
    """Make a NEW project from its template without a model: lay down the scaffold and its design, run the
    generators, name it, run the template's own check once (it installs and locks the dependencies, builds and tests),
    commit it, and record the check's pass on that tree so the baseline keeps it instead of running it again
    (measure_plan rule 3). Agents bootstrapped a project themselves before, in their first and most expensive turns.
    For existing code, or a run with no template, nothing at all is done (the operator's rule, 2026-11-28)."""
    from common import app_templates, check_execution, measure_plan, ux_themes
    from common.coding_agent import _tool_cache_env
    carried = app_templates.in_tree(work)
    if not new_project or not carried:
        return {"scaffolded": False, "reason": "the tree has code: nothing is laid down or changed" if not new_project
                else "no template was chosen and the tree carries none", "stacksGuide": stacks_guide}
    template = app_templates.resolve(work, carried["id"])
    theme = ux_themes.resolve(work, None) if ux_themes.in_tree(work) else None
    laid = app_templates.lay_down(work, template, theme)
    named = app_templates.name_project(work, project)
    if authentication:
        from common import build_intake
        build_intake.enable_auth(work, template)
    env = {**check_execution.inherited_environment(_tool_cache_env(work)), "CONDUCTOR_HARNESS_RUN": "1"}
    results = []
    for c in template.get("checks") or []:
        # The progress rule only: a first install downloads for minutes and is not stuck (no deadline, AGENTS.md).
        r = check_execution.execute(check_execution.check_argv(str(c["command"])), cwd=work, env=env,
                                    stall_after_s=STALL_AFTER_S)
        results.append({"id": c["id"], "command": c["command"], "exitCode": r.exit_code,
                        "seconds": round(r.duration_seconds, 1), "stalled": r.stalled,
                        "output": ((r.stdout or "") + (r.stderr or ""))[-3000:]})
    message = f"Scaffold {template['id']} for {project}"
    app_templates.scaffold_note(work, {"template": template["id"], "message": message, "project": project,
                                       "named": named, "generated": laid["generated"],
                                       "checks": [{k: v for k, v in r.items() if k != "output"} | {"output": r["output"][-1500:]}
                                                  for r in results]})
    git.stage_all(work)
    if git.git(work, "diff", "--cached", "--quiet", check=False).code != 0:
        git.git(work, "commit", "--quiet", "--no-verify", "-m", message)
    commit = git.head(work)
    tree = git.git(work, "rev-parse", "HEAD^{tree}").stdout.strip()
    for r in results:
        if measure_plan.passed(r):
            measure_plan.checkpoint(work, tree, r)
    green = bool(results) and all(measure_plan.passed(r) for r in results)
    return {"scaffolded": True, "template": template["id"], "project": project, "commit": commit, "tree": tree,
            "files": len(laid["added"]), "named": named, "generated": laid["generated"], "checkGreen": green,
            "checks": [{k: v for k, v in r.items() if k != "output"} | {"outputTail": r["output"][-800:]} for r in results],
            "stacksGuide": stacks_guide + "\n" + app_templates.scaffold_text(work, commit, prompt=True)}


# The last measurement of this tree's clone: its tree and every check's result (common/measure_plan.py).
LAST_MEASUREMENT = os.path.join(".cc-cache", "last-measurement.json")  # = measure_plan.LAST_MEASUREMENT


def _measurements_dir() -> str:
    return os.path.expanduser(os.environ.get("SWARM_MEASUREMENTS_DIR") or str(csf_home.home() / "measurements"))


def _measured_tree(tree: str) -> list[dict]:
    """What ran on exactly this tree, in any run on this host. A git tree hash names the content, so a result for it
    holds for every run that has it: run R181 (started from Conductor, so linked to no earlier run) began by
    measuring for 30 minutes a tree run R152 had measured an hour before, 65 of 65 green."""
    try:
        with open(os.path.join(_measurements_dir(), f"{tree}.json"), encoding="utf-8") as fh:
            return [r for r in map(_mapping, _list(_mapping(json.load(fh)).get("results"))) if r.get("ranOn") == tree]
    except (OSError, ValueError):
        return []


def _last_measurement(work: str) -> dict:
    try:
        with open(os.path.join(work, LAST_MEASUREMENT), encoding="utf-8") as fh:
            return _mapping(json.load(fh))
    except (OSError, ValueError):
        return {}


def _checkpoint(work: str, tree: str, result: dict) -> None:
    from common import measure_plan
    measure_plan.checkpoint(work, tree, result)


def _remember_measurement(work: str, tree: str, results: list) -> None:
    try:
        os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
        tmp = os.path.join(work, LAST_MEASUREMENT + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"tree": tree, "results": results, "at": time.time()}, fh)
        os.replace(tmp, os.path.join(work, LAST_MEASUREMENT))
        _record_on_tree(tree, [r for r in results if r.get("ranOn") == tree and not r.get("carried")])
    except OSError as e:  # without it the next measurement of this tree runs every check, as before
        log.warning("could not record the measurement of %s: %s", tree[:12], e)


SCREENS_FILE = os.path.join(".cc", "screens.json")   # each mock, its route, the items that build it (the lead's plan)
SHOTS_DIR = os.path.join(".cc-cache", "screens")     # where the `screens-render` check saves each screen, by mock name
SCREENS_CHECK = "screens-render"
MOCKS_DIR = os.path.join("product", "ux", "screens")


def _mocks(work: str) -> list[str]:
    """The product's screens, by file: the HTML of each (its contract), or, in a hand-over made before screens were
    HTML, its PNG."""
    try:
        names = os.listdir(os.path.join(work, MOCKS_DIR))
    except OSError:
        return []
    html = sorted(n for n in names if n.endswith(".html"))
    return html or sorted(n for n in names if n.lower().endswith(".png") and ".contract." not in n)


def screen_problems(work: str, plan: dict) -> list[str]:
    """What a plan must give when the tree holds a product team's mocks: every mock in its screen table (with a route,
    or `skip` and why), and the `screens-render` check that shoots each one."""
    mocks = _mocks(work)
    if not mocks:
        return []
    stem = lambda n: os.path.splitext(os.path.basename(str(n or "")))[0]  # noqa: E731 - a screen by name, whatever its extension
    given = {stem(_mapping(e).get("mock")): _mapping(e) for e in _list(plan.get("screens"))}
    if not given:
        given = {stem(_mapping(e).get("mock")): _mapping(e) for e in _list(_read_json_file(os.path.join(work, SCREENS_FILE)))}
    mocks = [stem(m) for m in mocks]
    problems = []
    missing = [m for m in mocks if m not in given]
    if missing:
        problems.append(f"`screens`: give every mock in `{MOCKS_DIR}/` its route, state, viewport and items (or `skip` and "
                        "why, for a mock this request does not build); missing: " + ", ".join(missing[:20]))
    unrouted = [m for m, e in given.items() if m in mocks and not str(e.get("route") or "").strip() and not e.get("skip")]
    if unrouted:
        problems.append("`screens`: these mocks have no route and no `skip`: " + ", ".join(unrouted[:20]))
    from swarm import spec as spec_mod
    ids = {str(_mapping(c).get("id")) for c in [*spec_mod.read_checks(work), *_list(plan.get("checks"))]}
    if SCREENS_CHECK not in ids:
        problems.append(f"add the check `{SCREENS_CHECK}`: it starts the app as the browser checks do, signs in with the "
                        f"test session, opens every route of `{SCREENS_FILE}` at its viewport and saves each page with "
                        "`(await import(process.env.SCREEN_CONTRACT)).snapshot(page, '.cc-cache/screens/<screen name>')`; "
                        "it fails when a screen does not load or logs an error")
    # The seed is the first build's work: once a build has committed the screen table, it planned the screens and
    # seeded the app, and asking every later run for another seed item made a run with nothing to do build one (run
    # R153, continuing delivered build R124, rebuilt `store-sample`).
    seeded = git.git(work, "cat-file", "-e", f"HEAD:{SCREENS_FILE}", check=False).code == 0
    if not seeded and os.path.isdir(os.path.join(work, "product", "ux", "data")) and not any(
            "seed" in str(_mapping(x).get("id") or "") or "product/ux/data" in str(_mapping(x).get("brief") or "")
            for x in _list(plan.get("items"))):
        problems.append("add an item that seeds the app from `product/ux/data/`: the screens show that data, and the "
                        "harness compares each page's text with its screen's")
    return problems



def write_screens(work: str, plan: dict) -> None:
    rows = [_mapping(e) for e in _list(plan.get("screens")) if str(_mapping(e).get("mock") or "").strip()]
    if rows:
        os.makedirs(os.path.join(work, ".cc"), exist_ok=True)
        with open(os.path.join(work, SCREENS_FILE), "w", encoding="utf-8") as fh:
            json.dump(rows, fh, indent=1)


def _read_json_file(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def screen_results(work: str) -> list[dict]:
    """One harness result per screen of the table, decided by code (common/screen_match.py): the live page's contract,
    saved by the `screens-render` check, against the product's mock contract. Computed in-process in milliseconds, so
    it is recomputed at every measurement like `design-matches-product`. A model asked to compare the images never
    opened them, and build R177 handed the same 8 screens back for six rounds (UI template RCA, 2026-11-30)."""
    from common import screen_match
    rows = [_mapping(e) for e in _list(_read_json_file(os.path.join(work, SCREENS_FILE)))]
    return screen_match.results(work, rows, mocks_dir=MOCKS_DIR, shots_dir=SHOTS_DIR) if rows else []


def _qa_plan_reuse(work: str, flow: str, i: dict, earlier: dict) -> dict:
    if flow != "qa":
        return {}
    from swarm import qa as qa_tasks
    from swarm import qa_scope
    inputs = _mapping(i.get("qaPlanInputs"))
    scope = qa_scope.resolve(work, str(i["repoPath"]), inputs.get("scope"), earlier, _mapping(inputs.get("source")),
                             continuation=bool(i.get("continueFrom")))
    if earlier.get("qaHarness"):
        scope["harness"] = earlier["qaHarness"]
    git.exclude_path(work, "/.cc-cache/")
    qa_tasks._write_json(os.path.join(work, qa_scope.MANIFEST), scope)
    if scope.get("files") == []:
        plan = {"summary": "No changed files to test."}
    else:
        plan = qa_tasks.reusable_plan(work, request=i.get("description"), inputs=inputs)
    return {"qaPlan": plan, "qaPlanReuse": "reuse" if plan else "plan",
            "qaRequest": qa_scope.guide(scope) + "\n\n" + str(i.get("description") or "")}


def _unfinished_items(prior_run: str) -> list[dict]:
    """The work the earlier run had lined up and never did, as the resumed run's first items: its last round
    decision's items, else the items its board left unfinished. A resumed build's first round had no item: it paid for
    a measurement and a lead review only to learn what the earlier run already knew (R177 ended with 10 items
    lined up for a round it never ran, every board item marked done)."""
    if not prior_run:
        return []
    try:
        decides = [t for t in _run_tasks(prior_run) if str(_mapping(t).get("referenceTaskName") or "").startswith("decide__")
                   and _mapping(t).get("status") == "COMPLETED"]
    except Exception:  # noqa: BLE001 - the earlier run cannot be read: its board is the next best record
        decides = []
    if decides:
        last = _list(_mapping(_mapping(decides[-1]).get("outputData")).get("items"))
        if last:
            return [_mapping(x) for x in last]
    from common import team_board
    from swarm import team as team_mod
    try:
        board = team_board.fold_board(prior_run)["items"]
    except Exception:  # noqa: BLE001 - an unreadable board resumes as before, with the lead's first review
        return []
    left = {iid: it for iid, it in board.items() if it.get("state") != team_board.DONE and not team_mod.is_design(it)}
    return [{"id": iid, "title": str(it.get("title") or iid)[:120],
             "brief": "\n".join([str(it.get("description") or it.get("title") or iid)]
                                + [f"Done when: {c}" for c in it.get("acceptanceCriteria") or []]),
             "kind": str(it.get("kind") or "feature"), "rung": 0,
             "dependsOn": [d for d in it.get("dependsOn") or [] if d in left]} for iid, it in left.items()]


def _record_on_tree(tree: str, real: list) -> None:
    """Add results that ran on exactly ``tree`` to the host's record of it (``_measured_tree``), for every run."""
    if not (tree and real):
        return
    shared = _measurements_dir()
    os.makedirs(shared, exist_ok=True)
    # R222 and R029 measured the same tree concurrently in one poller. One rename
    # consumed the other's temp file. Serialize only this tree's read/merge/write, never the checks.
    with open(os.path.join(shared, f"{tree}.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        known = {str(r.get("id")): r for r in _measured_tree(tree)}
        known.update({str(r.get("id")): r for r in real})
        tmp = os.path.join(shared, f"{tree}.json.{os.getpid()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"tree": tree, "results": list(known.values())}, fh)
        os.replace(tmp, os.path.join(shared, f"{tree}.json"))


# How long each check took when it PASSED, its last five passes. The file was check-times.json until failures stopped
# being recorded (run R276); that file mixed in fast failures and is no longer read.
CHECK_TIMES = os.path.join(".cc-cache", "check-pass-times.json")
# Half the cores: at a third (6 of 18), run R085's 176 checks took 541 s; replayed from their own times, 9 at once
# and the slowest first finish in about 320 s. A check that fails beside others still runs again alone.
CHECKS_AT_ONCE = max(1, min((os.cpu_count() or 2) // 2, 12))
# The checks (``id|command``) of this clone that failed beside others and passed alone: they run alone from the start.
RUNS_ALONE = os.path.join(".cc-cache", "checks-run-alone.json")
CHECK_BUDGET_FACTOR, CHECK_BUDGET_MARGIN_S = 3, 60


def _read_check_times(work: str) -> dict:
    try:
        with open(os.path.join(work, CHECK_TIMES), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _check_budget(times: dict, c: dict) -> tuple[float | None, float | None]:
    """``(expected_s, typical_s)`` for one check from its earlier runs in this tree (None without any).

    A check stopped for running past its budget runs the next time with none (the progress rule still stops one that
    is blocked): stopped, it recorded no pass, so its budget never grew, and the same check was stopped at the same
    point every measurement. Run R276's iOS check was stopped at 70 s in seven measurements in a row and the run
    ended INCOMPLETE, while its lead ran it to a pass in 78 s; run R122's was stopped at 62 s three times and
    passed in 488 s once it was let run."""
    k = f"{c.get('id')}|{c.get('command')}"
    seen = [float(x) for x in times.get(k) or []]
    if not seen or times.get(f"{k}|overran"):
        return None, (max(seen) if seen else None)
    typical = max(seen)
    return CHECK_BUDGET_FACTOR * typical + CHECK_BUDGET_MARGIN_S, typical



def _isolated(command: str) -> bool:
    """A check that runs in its own fresh copy of the tree, with its own state and ports (``qa-run`` without
    ``--shared``, common/qa_run.py): nothing beside it can be what made it fail."""
    words = str(command or "").split()
    return any(w.endswith("qa-run") for w in words) and "--shared" not in words


_BUILD_TOOLS = (("gradle", re.compile(r"(?<![\w.-])(gradlew|gradle)(?![\w.-])")),
                ("maven", re.compile(r"(?<![\w.-])(mvnw|mvn)(?![\w.-])")))


def _build_tool(work: str, command: str) -> str:
    """The JVM build tool a check runs (``gradle``, ``maven``) or "": named in its command, or in the script it runs."""
    text = command
    try:
        argv = shlex.split(command)
    except ValueError:
        argv = []
    for a in argv:  # every script the command names, through a wrapper too (`with-docker bash .cc/checks/x.sh`)
        path = os.path.join(work, a)
        if os.path.isfile(path) and not a.startswith(".cc-cache/"):
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    text += "\n" + fh.read()
            except OSError:
                pass
    text = "\n".join(line.split("#", 1)[0] for line in text.splitlines())  # a comment names a tool it does not run
    return next((tool for tool, pattern in _BUILD_TOOLS if pattern.search(text)), "")


def _runs_again_alone(check: dict, result: dict, red_before: set | None = None) -> bool:
    """A check that failed beside others runs again alone, unless its failure cannot be a clash with them: it hung or
    overran, it was QA's, it ran in its own copy (qa-run), or its same command already failed alone before."""
    return (result.get("exitCode") != 0 and not result.get("stalled") and not result.get("overran")
            and not result.get("qaOnly") and not _isolated(str(check.get("command")))
            and (str(check.get("id")), str(check.get("command"))) not in (red_before or set()))


def _check_output(out: str, failed: bool, keep: int = 3000) -> str:
    from common import check_execution
    return check_execution.failure_output(out, failed, keep)


BUILD_FILE = os.path.join(".cc", "build.json")            # how the app is built, once, for every check (the lead's)
BUILD_DONE = os.path.join(".cc-cache", "shared-build.json")  # the tree and command the last shared build succeeded on
BUILT_ENV = "APP_BUILT"


def _build_plan(work: str) -> dict:
    """Validate the optional shared build before checks start, including after a lead edit."""
    from common import check_execution
    command = ""
    try:
        with open(os.path.join(work, BUILD_FILE), encoding="utf-8") as fh:
            spec = _mapping(json.load(fh))
        if not isinstance(spec.get("command"), str):
            raise ValueError("expected a command string")
        command = spec["command"].strip()
        argv = check_execution.check_argv(command)
        if not isinstance(spec.get("env", {}), dict):
            raise ValueError("expected an env object")
        extra = {k: str(v) for k, v in spec.get("env", {}).items()}
        return {"command": command, "argv": argv, "env": extra}
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        # R167 retried a rejected && for over an hour. No process started.
        return {"command": command, "error": f"{BUILD_FILE}: {exc}"}


def _shared_build(work: str, tree: str, env: dict, check_execution, *, plan=None) -> tuple[dict, dict | None]:
    """Build the app once for the whole measurement, when ``.cc/build.json`` says how; return the variables every check
    then runs with (``APP_BUILT=1`` and the build's own, such as its output folder) and what the build did.

    Each check that started the app built it first, into a folder of its own so checks could run side by side: run
    R065 built the same Next.js tree eight times per measurement, eight builds fighting for the CPU (about 200 s
    each against 130 s alone), and a full measurement took eight to ten minutes. A tree the last shared build succeeded
    on is not built again. A failed build is reported and the checks run as before, each building for itself, so a
    wrong build command never turns a check red on its own."""
    if plan is None:  # Measurements prepared before the worker upgrade.
        plan = _build_plan(work)
    if not plan:
        return {}, None
    command = plan["command"]
    if plan.get("error"):
        return {}, {"command": command, "ok": False, "seconds": 0, "exitCode": None, "output": plan["error"]}
    extra = plan["env"]
    built = {**extra, BUILT_ENV: "1"}
    done = _mapping(_read_json_file(os.path.join(work, BUILD_DONE)))
    if tree and done.get("tree") == tree and done.get("command") == command and done.get("env") == extra:
        return built, {"command": command, "kept": True, "seconds": 0, "ok": True}
    try:
        r = check_execution.execute(plan["argv"], cwd=work, env={**env, **extra}, stall_after_s=STALL_AFTER_S)
    except (OSError, ValueError) as exc:
        return {}, {"command": command, "ok": False, "seconds": 0, "exitCode": None, "output": str(exc)}
    ok = r.exit_code == 0 and not r.stalled
    outcome = {"command": command, "ok": ok, "seconds": round(r.duration_seconds, 1), "exitCode": r.exit_code,
               **({} if ok else {"output": (r.stdout + r.stderr)[-1500:]})}
    if not ok:
        return {}, outcome
    os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
    with open(os.path.join(work, BUILD_DONE), "w", encoding="utf-8") as fh:
        json.dump({"tree": tree, "command": command, "env": extra}, fh)
    return built, outcome


def _spec_checks(kind: str, work: str) -> list[dict]:
    """The spec's checks that run a program, named by what they prove (the spec's hash): the measurement plan keeps and
    carries them by the same rules as every other check (common/measure_plan.py). OpenSpec coverage is computed from
    the other checks' results in no time and is always recomputed."""
    if kind != "tla":
        return []
    from common import formal
    if not os.path.isfile(os.path.join(work, formal.SPEC_DIR, "abstraction.json")):
        return []  # gone: _run_formal reports the red check
    h = formal.spec_digest(work)[:12]
    return [{"id": "spec-proof", "command": f"TLC model check of {formal.SPEC_DIR} (spec {h})"},
            {"id": "spec-conformance", "command": f"replay the spec's traces through the adapter (spec {h})"}]


def _run_spec(kind: str, results, current, work, env, decided: dict | None = None) -> None:
    """The run's spec, of the kind its plan settled (``specKind``), checked on the committed tree. The kind
    comes from the run, not from what the tree holds: a spec removed after planning is a red check, never
    a check that silently stops existing."""
    if kind == "tla":
        _run_formal(results, current, work, env, decided or {})
    elif kind == "openspec":
        _run_openspec(results, current, work)


def _run_openspec(results, current, work) -> None:
    """The OpenSpec spec: still well formed, every scenario still proven by a check, and which requirements
    hold on this tree (a scenario holds when every check covering it passed, measured just before)."""
    import time as _time
    from common import openspec_spec
    from swarm import spec as spec_mod
    current.update(n=len(results) + 1, check={"id": "spec-coverage", "command": "OpenSpec coverage"}, since=_time.monotonic())
    proof = openspec_spec.prove(work, spec_mod.read_checks(work))
    held = openspec_spec.status(proof, results) if proof.get("requirements") else ""
    if proof.get("missing"):
        proof["feedback"] = (f"The run's OpenSpec spec is gone from {openspec_spec.SPECS}/: it was there after planning. "
                             "Restore it.")
    results.append({"id": "spec-coverage", "command": f"validate {openspec_spec.SPECS} and its coverage by the checks",
                    "exitCode": 0 if proof.get("ok") else 1, "seconds": 0, "stalled": False,
                    "output": "\n".join(x for x in (proof.get("summary"), proof.get("feedback"), held) if x)})


def _run_formal(results, current, work, env, decided: dict | None = None) -> None:
    """The TLA+ spec: the proof (cached by the spec's hash, so it re-runs only when the spec changed) and,
    once proven, the conformance of the program to every transition of the bounded model. Each runs only when the
    measurement plan says so (``decided``, common/measure_plan.py); otherwise its kept or carried result stands."""
    import time as _time
    from common import conformance, formal, measure_plan
    if not os.path.isfile(os.path.join(work, formal.SPEC_DIR, "abstraction.json")):
        results.append({"id": "spec-proof", "command": f"TLC model check of {formal.SPEC_DIR}", "exitCode": 1,
                        "seconds": 0, "stalled": False,
                        "output": f"The run's TLA+ spec is gone from {formal.SPEC_DIR}/ (no abstraction.json): it was "
                                  "there after planning. Restore it; the program is checked against it."})
        return
    names = {c["id"]: c["command"] for c in _spec_checks("tla", work)}
    decided = decided or {}

    def standing(cid: str) -> dict | None:
        d = decided.get(cid) or {}
        if d.get("action") in (measure_plan.KEEP, measure_plan.CARRY) and d.get("result"):
            return {**d["result"], "note": d.get("note") or "", "planned": True}
        return None

    kept = standing("spec-proof")
    if kept:
        results.append(kept)
        proof_ok = kept.get("exitCode") == 0
    else:
        current.update(n=len(results) + 1, check={"id": "spec-proof", "command": "TLC model check"}, since=_time.monotonic())
        started = _time.monotonic()
        proof = formal.prove(work)
        proof_ok = bool(proof.get("ok"))
        results.append({"id": "spec-proof", "command": names["spec-proof"], "exitCode": 0 if proof_ok else 1,
                        "seconds": round(_time.monotonic() - started, 1), "stalled": False,
                        "output": (proof.get("summary") or "") + ("\n" + proof["feedback"] if proof.get("feedback") else "")})
    if not proof_ok:
        return
    kept = standing("spec-conformance")
    if kept:
        results.append(kept)
        return
    current.update(n=len(results) + 1, check={"id": "spec-conformance", "command": "replay every trace"}, since=_time.monotonic())
    r = conformance.run(work, env=env, should_stop=current.get("stop_if"), progress=current.get("progress"),
                        resume=f"{current.get('tree') or ''}:{names['spec-conformance']}")
    results.append({"id": "spec-conformance", "command": names["spec-conformance"],
                    "exitCode": 0 if r.get("ok") else 1, "seconds": r.get("seconds") or 0, "stalled": bool(r.get("stalled")),
                    **({"stoppedBy": r["stopped"], "unmeasured": True} if r.get("interrupted") else {}),
                    "output": conformance.report(r)[-3000:]})


RESUME_NOTE = ("THIS RUN CONTINUES AN EARLIER RUN, from where it stopped: its design, plan, checks and code are in this "
               "tree, and this first round built nothing. DO NOT RE-PLAN, RE-DESIGN OR RE-AUDIT THE REQUEST: the earlier run "
               "did that, and where it stopped is below, measured. This review is short: hand out the work that is left, "
               "one item per red check or per cause several red checks share, and nothing for what passes. Where the "
               "earlier lead had planned items it never started, hand them out as they are (same ids) unless a result "
               "below shows one is done or wrong. A red check its own lead found defective: repair the check yourself, "
               "now. Add an item for something the request asks for that no check covers only when it is plainly "
               "missing, not after searching for it. Then stop: the agents do the reading and the building.")


# What a working tree holds that git does not: installed dependencies and build output. A follow-up's fresh checkout
# has none of it, and every check installed it again for itself.
WARM_DIRS = ("node_modules", ".venv", "venv", ".gradle", "target", "dist", "build", ".next", ".turbo", "vendor")
WARM_FILES = (experience.PLAN, CHECK_TIMES, os.path.join(".cc-cache", "test-times.json"))


def qa_only_item(item: dict) -> bool:
    """An item that only serves QA's checks: every check it names in `fixes` is QA's (swarm/spec.py QA_NAMED). Never
    by its own id: of 3,136 build items on record, 210 have an id the QA pattern matches, and dozens are build work
    (`android-screens-home`, `buyer-screens-browse`, `j2-lead-api`, `fix-j02-tables-not-found`); judged by their ids
    they would never be built, as product run R214's `screens-contract` was not (2026-12-04)."""
    from swarm import spec as _spec
    fixes = [str(f) for f in _list(item.get("fixes")) if str(f).strip()]
    return bool(fixes) and all(_spec.qa_named({"id": f}) for f in fixes)


def seed_from(prior_run: str, run: str) -> list[str]:
    """Put on a follow-up's board the items the earlier run planned and left open, as round 0, so a round's top-up
    (``open_planned``) puts them in its graph. Their dependencies on items the earlier run finished are dropped (those are in the
    tree); dependencies on items still open are kept. Without it a follow-up's board held only its new lead's items:
    run face0176 never saw the 63 items face0016 left open (2026-12-03)."""
    from common import blackboard as bb, team_board
    from swarm import spec as _spec
    if not prior_run or not run or _round_facts(run, 0, "swarm_seeded"):
        return []
    board = team_board.fold_board(prior_run)["items"]
    open_ids = {iid for iid, it in board.items()
                if it.get("state") in (*team_board.WAITING_STATES, team_board.REOPENED, team_board.IN_PROGRESS)}
    planned, replaced = {}, set()
    for f in bb.read_facts(prior_run, kind=ROUND_KIND):
        for x in _list(_mapping(f.get("data")).get("items")):
            x = _mapping(x)
            if x.get("id"):
                planned[str(x["id"])] = x
                replaced |= {str(r) for r in _list(x.get("replaces"))}
    seeded = []
    for iid in sorted(open_ids):
        entry = planned.get(iid)
        if not entry or iid in replaced or qa_only_item(entry):
            continue
        deps = [str(d) for d in _list(entry.get("dependsOn")) + _list((board.get(iid) or {}).get("dependsOn"))
                if str(d) in open_ids]
        entry = {**entry, "dependsOn": sorted(set(deps)), "attempt": 1}
        seeded.append(entry)
        team_board.post_item(run, "architect", {"id": iid, "title": entry.get("title") or iid,
                                                "description": entry.get("brief") or "", "kind": entry.get("kind") or "feature",
                                                "dependsOn": entry["dependsOn"]})
        team_board.set_state(run, "harness", iid, team_board.BACKLOG,
                             reason=f"planned by run {prior_run[:8]}, not finished there; not started yet")
    bb.post_fact(run, "harness", ROUND_KIND, {"round": 0, "items": seeded, "seededFrom": prior_run})
    bb.post_fact(run, "harness", "swarm_seeded", {"round": 0, "from": prior_run, "items": [x["id"] for x in seeded]})
    return [x["id"] for x in seeded]


def brief_of_run(prior_run: str) -> str:
    """Where the earlier run stopped, read afresh from Conductor and its board (``resume_brief``), with nothing copied."""
    from common import conductor_config
    prior = _mapping(conductor_config.api("GET", f"/workflow/{prior_run}?includeTasks=true") or {})
    tasks = _list(prior.get("tasks"))
    last = next((_mapping(t.get("outputData")) for t in reversed(tasks)
                 if str(_mapping(t).get("referenceTaskName") or "").startswith(("remeasure", "measure", "baseline"))
                 and _mapping(t.get("outputData")).get("results") is not None), {})
    decide = next((_mapping(t.get("outputData")) for t in reversed(tasks)
                   if str(_mapping(t).get("referenceTaskName") or "").startswith("decide")), {})
    return resume_brief(prior_run, prior, decide, _list(last.get("results")))


def fresh_resume_note(run: str, note: str) -> str:
    """The resume note for a continued run's first review, built again now: the note setup wrote can be stale by then
    (run face0176's still told its lead to hand out the journey repairs the build no longer runs, 2026-12-03)."""
    if not note or not run:
        return note
    try:
        from common import conductor_config
        prior = str(_mapping(_mapping(conductor_config.api("GET", f"/workflow/{run}?includeTasks=false")).get("input"))
                    .get("continueFrom") or "")
        brief = brief_of_run(prior) if prior else ""
    except Exception as e:  # noqa: BLE001 - the note setup wrote still stands
        log.warning("the resume note of %s could not be built again: %s", run, e)
        return note
    return RESUME_NOTE + ("\n\n" + brief if brief else "")


def _warm_from(prior_run: str, work: str, *, for_qa=False, include_requests=False) -> tuple[list[str], dict, str, dict]:
    """``(what was copied, the earlier run's last measurement, where it stopped)`` for a follow-up. The tree it continues from is
    the earlier run's: its installed dependencies and build output are copied in (copy-on-write), and its last
    measurement is handed to the baseline, which then re-runs only what may have changed. A follow-up's baseline
    otherwise ran every check on a bare checkout: eighteen checks each running `npm ci` into the same tree, side by
    side, all failing, then again one by one (run R120, more than five minutes before any work)."""
    if not prior_run:
        return [], {}, "", {}
    try:
        from common import conductor_config
        prior = conductor_config.api("GET", f"/workflow/{prior_run}?includeTasks=true") or {}
    except Exception as e:  # noqa: BLE001 - a follow-up without the earlier tree still works, only slower
        if for_qa:
            raise  # QA needs the earlier selection to distinguish an empty diff from unfinished work.
        log.warning("the run %s this one continues could not be read: %s", prior_run, e)
        return [], {}, "", {}
    tasks = _list(_mapping(prior).get("tasks"))
    src = next((str(_mapping(t.get("outputData")).get("workdir") or "") for t in tasks
                if _mapping(t).get("referenceTaskName") == "setup"), "")
    last = next((_mapping(t.get("outputData")) for t in reversed(tasks)
                 if str(_mapping(t).get("referenceTaskName") or "").startswith(("remeasure", "measure", "baseline"))
                 and _mapping(t.get("outputData")).get("results") is not None), {})
    previous = {k: last.get(k) for k in ("results", "tree", "allGreen", "summary")} if last.get("tree") else {}
    decide = next((_mapping(t.get("outputData")) for t in reversed(tasks)
                   if str(_mapping(t).get("referenceTaskName") or "").startswith("decide")), {})
    kind = str(_mapping(prior).get("workflowName") or _mapping(prior).get("workflowType") or "")
    brief = resume_brief(prior_run, _mapping(prior), decide, _list(last.get("results"))) if kind in ("", "swarm") else ""
    if include_requests:
        experience.prior_requests(work, prior_run, prior)
    earlier = earlier_run(prior_run, _mapping(prior), brief)
    if for_qa and kind == "qa":
        from swarm import qa_scope
        earlier["pendingQA"] = qa_scope.unfinished(prior)
    warmed: list[str] = []
    if src and os.path.isdir(src) and os.path.realpath(src) != os.path.realpath(work):
        from common import exec as harness_exec
        ignored = set(git.git(src, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", check=False)
                      .stdout.split())
        for rel in sorted(ignored):
            rel = rel.rstrip("/")
            if rel.count("/") > 2 or os.path.basename(rel) not in WARM_DIRS or os.path.exists(os.path.join(work, rel)):
                continue
            os.makedirs(os.path.dirname(os.path.join(work, rel)) or work, exist_ok=True)
            argv = ["cp", "-c", "-R"] if sys.platform == "darwin" else ["cp", "-R", "--reflink=auto"]
            if harness_exec.run([*argv, os.path.join(src, rel), os.path.join(work, rel)], check=False).code == 0:
                warmed.append(rel)
        for rel in WARM_FILES:
            if os.path.isfile(os.path.join(src, rel)) and not os.path.exists(os.path.join(work, rel)):
                os.makedirs(os.path.dirname(os.path.join(work, rel)), exist_ok=True)
                shutil.copy2(os.path.join(src, rel), os.path.join(work, rel))
    return warmed, previous, brief, earlier


def context_files(value) -> list[str]:
    """The run's `contextFiles` input as a list of paths: a list, or one string of paths separated by new lines or
    commas (the console's text box). Each is a file or a folder, relative to the repository or absolute."""
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                value = json.loads(text)
            except ValueError:
                value = text
        if isinstance(value, str):
            value = re.split(r"[\n,]+", value)
    return list(dict.fromkeys(str(p).strip() for p in _list(value) if str(p).strip()))


def earlier_run(prior_run: str, prior: dict, brief: str) -> dict:
    """The run this one continues, for the starting pack's "since the earlier run" (common/context_pack.py): what
    kind of run it was, its verdict, the commit it ended on and the one it started from, and where it stopped (a
    build's measured brief; a QA or product run's lead's last assessment), with the items its board left unfinished."""
    from common import team_board
    out, tasks = _mapping(prior.get("output")), _list(prior.get("tasks"))
    kind = str(prior.get("workflowName") or prior.get("workflowType") or "")
    commit = str(_mapping(out.get("sourceHandoff")).get("commit") or out.get("head") or out.get("commit") or "")
    # The setup attempt that succeeded: run R301's first one failed when Postgres restarted and recorded no base,
    # and QA run R040 continuing it was refused for "no recorded commit range". The start it was handed is the
    # same commit when no attempt recorded one.
    base = next((str(_mapping(t.get("outputData")).get("base") or "") for t in reversed(tasks)
                 if _mapping(t).get("referenceTaskName") == "setup" and _mapping(t.get("outputData")).get("base")),
                str(_mapping(out.get("sourceHandoff")).get("originalHead") or ""))
    lines = [brief] if brief else []
    if not brief:
        said = " ".join(str(out.get("assessment") or out.get("report") or out.get("summary") or "").split())
        lines.append(f"WHERE THE EARLIER {kind.upper() or 'RUN'} RUN ENDED (run {prior_run[:8]}): "
                     + (str(out.get("verdict") or prior.get("status") or "finished")) + ("." if not said else f". {said[:3000]}"))
    try:
        items = team_board.fold_board(prior_run)["items"]
    except Exception:  # noqa: BLE001 - a board that cannot be read leaves out only this list
        items = {}
    flaky = [_mapping(c) for c in _list(out.get("intermittent"))]
    if flaky:
        lines.append("INTERMITTENT CHECKS in that run (each failed once and passed when run again: a race in the program "
                     "or a check that depends on timing; find which):\n" + "\n".join(
                         f"- {c.get('id')} (`{c.get('command')}`), its failure:\n{str(c.get('firstFailure') or '')[-600:]}"
                         for c in flaky[:8]))
    left = [(iid, it) for iid, it in items.items() if it.get("state") not in (team_board.DONE,)]
    if left:
        lines.append("Items its board left unfinished: " + "; ".join(
            f"{iid} [{it.get('state')}] {str(it.get('title') or '')[:80]}" for iid, it in left[:15]))
    return {"run": prior_run, "kind": kind, "status": str(prior.get("status") or ""),
            "verdict": str(out.get("verdict") or ""), "commit": commit, "base": base, "brief": "\n".join(lines)}


def resume_brief(prior_run: str, prior: dict, decide: dict, results: list) -> str:
    """Where the earlier run stopped, measured, for the lead of the run that continues it: why it ended, what
    passes, what is red and the line each printed, the earlier lead's last words and the items it planned and never
    started. Without it the lead re-audited the whole request each time a run was continued (2.6 to 5.3 minutes of
    reading before handing out work, runs R047, R135)."""
    from swarm import spec as _spec
    results = [_mapping(r) for r in results if not _spec.qa_named(_mapping(r))]  # journeys, load, screens: QA's
    if not results and not decide:
        return ""
    green = [r.get("id") for r in results if r.get("exitCode") == 0]
    red = [r for r in results if r.get("exitCode") != 0 and not r.get("unmeasured")]
    ceiling = _mapping(prior.get("input")).get("ceilingUsd")
    ended = (f"it spent its ceiling (${float(decide.get('spentUsd') or 0):.2f} of ${ceiling})" if decide.get("overBudget")
             else "its lead handed out nothing more" if decide.get("idle")
             else "it was delivered" if decide.get("delivered") else "it stopped")
    lines = [f"WHERE THE EARLIER RUN STOPPED (run {prior_run[:8]}): {ended}. {len(green)} of {len(results)} checks pass."]
    if green:
        lines.append("Passing (leave alone): " + ", ".join(map(str, green)))
    if red:
        lines.append("Still red, with the last line each printed:")
        lines += [f"- {r.get('id')}: " + (" ".join(str(r.get("output") or "").split())[-220:] or "(no output)") for r in red[:20]]
    if decide.get("assessment"):
        lines.append("Its lead's last review: " + " ".join(str(decide["assessment"]).split())[:1200])
    # What is QA's (a journey, a load test, a screen) is not handed out again: run face0016's last plan was repairs of
    # its journey and load checks, and its follow-up face0176's first round rebuilt exactly those (2026-12-03).
    qa_fix = lambda x: _spec.qa_named(x) or any(_spec.qa_named({"id": f}) for f in _list(x.get("fixes")))  # noqa: E731
    planned = [_mapping(x) for x in _list(decide.get("items")) if not qa_fix(_mapping(x))]
    if planned and not decide.get("delivered"):
        lines.append("Items its lead planned next and that were never started (hand these out):")
        lines += [f"- {x.get('id')}: {str(x.get('title') or '')[:120]}. {' '.join(str(x.get('brief') or x.get('description') or '').split())[:300]}"
                  for x in planned[:12]]
    # Every item its plan still had open, not only the last review's: the follow-up's lead saw six repairs and none of
    # the 70 planned items face0016 left waiting or reopened.
    from common import team_board
    shown = {str(x.get("id")) for x in planned}
    left = [(iid, it) for iid, it in team_board.fold_board(prior_run)["items"].items()
            if it.get("state") in (*team_board.WAITING_STATES, team_board.REOPENED, team_board.IN_PROGRESS)
            and iid not in shown and not team_board.for_qa(it)] if prior_run and not decide.get("delivered") else []
    if left:
        lines.append(f"Items its plan still had open ({len(left)}; hand them out as they are, with the same ids, in the "
                     "order their dependencies allow, unless the tree shows one is done or no longer wanted):")
        lines += [f"- {iid} ({it.get('state')}): {str(it.get('title') or '')[:100]}"
                  + (f". {' '.join(str(it.get('description') or '').split())[:160]}" if it.get("description") else "")
                  + (f" Waits for: {', '.join(map(str, it.get('dependsOn') or []))}." if it.get("dependsOn") else "")
                  for iid, it in left[:60]]
        if len(left) > 60:
            lines.append(f"- … and {len(left) - 60} more on the earlier run's board (`.cc-cache/bin/board show {prior_run}`).")
    return "\n".join(lines)


def _resume_phase(work: str, i: dict) -> str:
    """Where a run picks up. A new request: "new" (from the beginning). A continuation of an earlier run (the
    console's `continueFrom`): from the phase that run stopped in, read from the tree it left: its checks there mean
    the plan was made ("build": straight to the rounds, which measure what exists and hand out only the gaps); design
    documents without checks mean the design was done ("plan": the lead plans alone from it); nothing means it
    stopped in design ("design"). A continuation that started over re-designed six parts and re-authored 30 checks
    before building anything (run R010)."""
    from swarm import spec as spec_mod
    continuing = bool(str(i.get("continueFrom") or "").strip()) or str(i.get("description") or "").lstrip().startswith(
        "Follow-up to an earlier swarm run")
    if not continuing:
        return "new"
    if spec_mod.read_checks(work):
        # A follow-up that brings new work to a run that DELIVERED plans it: the build rounds only hand out the gaps of
        # failing checks, and a delivered run has none (repair run R203: "keep line B, delete line A, restyle"
        # dispatched 0 items in round 1, and the work started only because the lead did it during its review).
        if _new_work(i) and _delivered(str(i.get("continueFrom") or "").strip()):
            return "plan"
        return "build"
    if spec_mod.design_docs(work) or os.path.isfile(os.path.join(work, ".cc", "design.md")):
        return "plan"
    return "design"


def _new_work(i: dict) -> str:
    """What a follow-up asks for beyond the preamble the console puts in front of it ("" when nothing)."""
    text = str(i.get("description") or "").strip()
    if text.startswith("Follow-up to an earlier swarm run"):
        text = text.split("\n\n", 1)[1].strip() if "\n\n" in text else ""
    return text


def _delivered(run: str) -> bool:
    """Whether the run a follow-up continues finished and delivered (False when it cannot be told: resume the build)."""
    if not run:
        return False
    from common import conductor_config
    try:
        wf = conductor_config.api("GET", f"/workflow/{run}?includeTasks=false") or {}
    except Exception:  # noqa: BLE001 - Conductor unreachable: the safe default is to finish what is there
        return False
    verdict = str((wf.get("output") or {}).get("verdict") or "")
    return str(wf.get("status")) == "COMPLETED" and verdict == "DELIVERED"


def _brief(results: list[dict]) -> str:
    """The checks' state in a few lines: what already passes (keep it) and what fails, with its last line."""
    if not results:
        return ""
    good = [r["id"] for r in results if r["exitCode"] == 0]
    waiting = [r["id"] for r in results if r.get("unmeasured")]
    bad = [r for r in results if r["exitCode"] != 0 and not r.get("unmeasured")]
    tail = lambda r: verification.describe(r) if verification.blocked(r) else ((r.get("output") or "").strip().splitlines() or ["(no output)"])[-1][:200]
    return (f"THE EXISTING CHECKS ON THE TREE AS IT IS NOW: {len(good)} of {len(results)} pass"
            + (f", {len(waiting)} not measured yet" if waiting else "") + ".\n"
            + (f"PASSING (this already works: keep it, do not redesign or rebuild it): {', '.join(good)}\n" if good else "")
            + (f"NOT MEASURED YET (the delivery measurement runs them): {', '.join(waiting[:60])}"
               + (" …" if len(waiting) > 60 else "") + "\n" if waiting else "")
            + ("FAILING (what is left to do):\n" + "\n".join(f"- {r['id']}: {tail(r)}" for r in bad) if bad else
               "Nothing fails."))


def measured_output(results, *, tree: str, commit: str, changes: str = "", qa_only: list | None = None,
                    shared_build: dict | None = None) -> dict:
    """What a measurement reports (swarm_measure, and the ``measure`` workflow's last step, swarm/measure.py)."""
    green = verification.green([], results)
    summary = "\n\n".join(f"- {r['id']} (`{r['command']}`) "
                            + (f"STALLED after {r['seconds']:.0f} s: no output and no CPU, stopped"
                               if r.get("stalled") else
                               f"STOPPED after {r['seconds']:.0f} s: it usually takes about "
                               f"{r.get('typicalSeconds') or 0:.0f} s, so it is hung; find out why"
                               if r.get("overran") else
                               "passed when it last ran; not run again (neither it nor its own files changed)"
                               if r.get("carried") else
                               "NOT MEASURED yet: the next measurement runs it"
                               if r.get("unmeasured") else
                               "INTERMITTENT: failed once, then passed when run again alone; its failure:\n"
                               + str(r.get("firstFailure") or "")[-800:] if r.get("intermittent") else f"exit {r['exitCode']} in {r.get('seconds') or 0:.0f} s")
                            + ("\n" + verification.describe(r) if verification.blocked(r) else "")
                            + f"\n{r['output']}" for r in results)
    if qa_only:
        summary += (f"\n\nNot run by this build: {len(qa_only)} end-to-end check(s) the QA team runs ("
                    + ", ".join(qa_only[:20]) + (" …" if len(qa_only) > 20 else "") + ").")
    if shared_build:
        summary = (("The app was built once for every check" + (" (already built for this tree)" if shared_build.get("kept")
                    else f" in {shared_build.get('seconds') or 0:.0f} s") + f": `{shared_build.get('command')}`.\n\n")
                   if shared_build.get("ok") else
                   (f"SHARED BUILD UNAVAILABLE (`{shared_build.get('command') or BUILD_FILE}`, "
                    + (f"exit {shared_build['exitCode']}" if shared_build.get("exitCode") is not None else "did not start")
                    + f"). Checks ran independently.\n{shared_build.get('output') or ''}\n\n")) + summary
    return {"results": results, "allGreen": green, "summary": summary or "no checks listed",
            "brief": _brief(results), "tree": tree, "commit": commit, "reused": False, "changes": changes,
            "qaOnly": list(qa_only or []), **({"sharedBuild": shared_build} if shared_build else {})}


def _items_at_work(run: str) -> set[str] | None:
    """The items whose ``swarm_item`` child run is still running under ``run``, nested dependents included, from
    Conductor. None when Conductor cannot be asked: then no item is taken for lost, since one at work must never be."""
    from common import conductor_config
    live, seen, todo = set(), set(), [run]
    try:
        while todo:
            wid = todo.pop()
            if wid in seen:
                continue
            seen.add(wid)
            wf = conductor_config.api("GET", f"/workflow/{wid}?includeTasks=true")
            if not isinstance(wf, dict):
                return None
            if wid != run and str(wf.get("status") or "") in ("RUNNING", "PAUSED"):
                iid = str(_mapping(_mapping(wf.get("input")).get("item")).get("id") or "")
                if iid:
                    live.add(iid)
            # Only a running child can hold a running item: an item's dependents run inside it and end before it.
            todo += [str(t["subWorkflowId"]) for t in wf.get("tasks") or []
                     if t.get("taskType") == "SUB_WORKFLOW" and t.get("subWorkflowId")
                     and str(t.get("status") or "") in ("IN_PROGRESS", "SCHEDULED")]
    except Exception:  # noqa: BLE001 - unknown is not lost
        return None
    return live


def lost_items(board_items: dict, at_work: set[str] | None) -> list[str]:
    """The items still in progress on the board whose session is gone (pure): the round's work has ended and no child
    run of theirs is running. None known at work (Conductor could not be asked) loses nothing."""
    from common import team_board
    if at_work is None:
        return []
    return sorted(iid for iid, it in board_items.items()
                  if it.get("state") == team_board.IN_PROGRESS and iid not in at_work)


# What each session did to the tree (`changes`, `reviewChanges`: up to 400 paths each) stays on the board for the item's
# page; the fold's output carries only how many. Every round review reads `fold.output.reports` twice (the prompt and
# the reuse key), and nothing downstream reads the paths. Run R017's round 1 had 138 items: its reports were 3.9 MB,
# 3.2 MB of them paths, so Conductor moved the fold's output and then the review's 7.6 MB input to external storage. The
# Python worker gets an externalized input as `{}`: the review failed "worktreePath is required" eleven times and every
# resume of the run failed the same way (2026-12-12).
def _outbound_reports(reports: list) -> list:
    out = []
    for r in reports:
        r = dict(_mapping(r))
        # Full citations and fingerprints stay on the board. Only the gap is needed
        # in the architect's prompt, which also travels in the memo key.
        r.pop("reviewedChecks", None)
        if not r.get("reviewGap"):
            r.pop("coverage", None)
        for k in ("changes", "reviewChanges"):
            if isinstance(r.get(k), list):
                r[k + "Count"] = len(r.pop(k))
        out.append(r)
    return out


@worker_task(task_definition_name="swarm_round")
def swarm_round(task):
    """Fold one round. Without ``evaluation`` (after the agents): their reports, each item's state on the
    board, and what each rung did for each kind of item (measured, for the architect to read next time).
    With it (after the architect): commit the tree, the verdict, the spend, whether to go on."""
    i = task.input_data or {}
    try:
        from common import budget_gate, rung_policy, team_board
        run = str(i.get("runId") or "")
        rnd = int(i.get("round") or 0)
        repo_key = rung_policy.repo_key(str(i.get("repoPath") or ""))
        evaluation = _mapping(i.get("evaluation"))
        skipped = i.get("review") == "none"
        if skipped:
            if i.get("measuredGreen") is not True:
                raise ValueError("A round cannot bypass review without a green measurement")
            # A loop can still expose the previous iteration's evaluate.output. Never use it here.
            evaluation = {"structured": {"items": [], "assessment": "Item reviews and acceptance checks passed."}}
        use_first = skipped or evaluation.get("reviewTree") == "unchanged"
        if use_first and "measuredGreen" in i:
            i = {**i, "allGreen": i["measuredGreen"]}
        reports = _round_facts(run, rnd, REPORT_KIND) if run else []
        restored: list[dict] = []
        proposal = ""
        work = str(i.get("workdir") or "")
        if not evaluation and work and os.path.isdir(work):
            # The round's work is over: put the lead's files back where an item changed them without the lead
            # handing them over (the agents share one tree; what must not change is checked, not who wrote it).
            from swarm import team as team_mod
            graph = (_round_facts(run, rnd, ROUND_KIND) or [{}])[-1] if run else {}
            grants = [p for x in _list(graph.get("items")) for p in team_mod.owns(_mapping(x))]
            # Round 1's check authors wrote their scripts beside its items: those are the lead's checks, kept.
            grants += author_files(run, work) if run and rnd == 1 else []
            restored = team_mod.restore(work, rnd, grants)
            if run and restored:
                from common import blackboard as bb
                proposal = team_mod.proposal_path(rnd)
                bb.post_fact(run, "harness", "protected_restored",
                             {"round": rnd, "files": restored, "patch": proposal})
                team_board.post_lesson(run, "harness",
                                       "Put back the lead architect's files an item changed this round: "
                                       + ", ".join(f"{x['path']} ({x['action']})" for x in restored[:12])
                                       + ". Only the lead changes the seams, the spec and the checks; post "
                                       "`board decide` with the evidence instead.")
            elif run and (prior := _round_facts(run, rnd, "protected_restored")):
                # A retried fold sees the restored tree. Its lead still needs the original proposal.
                restored, proposal = prior[-1]["files"], prior[-1].get("patch", "")
        if run and not evaluation and work and str(getattr(task, "workflow_type", "") or "") != "qa":
            # The round's work is over and nothing in the tree runs until the measurement: the compose stacks its
            # agents left up go (common/compose_sweep.py; 26 stacks had exhausted Docker's networks, 2026-12-03).
            # Not in QA: its services are started once for the run and shared by every round (qa_run.start_services),
            # and its own copies are swept by qa_run.sweep; the stopped-run sweep takes the rest once the run ends.
            from common import compose_sweep
            compose_sweep.sweep(work)
        if run and not evaluation:
            # After the agents: what each item's session did, measured per kind and rung for the next
            # run's architect (done in one session AND accepted by its review), and what never started.
            graph = (_round_facts(run, rnd, ROUND_KIND) or [{}])[-1]
            reported = {r.get("item") for r in reports}
            board_items = team_board.fold_board(run)["items"]
            # An item still in progress when its round's work has ended lost its session: the run was stopped while it
            # worked, then resumed. Nothing dispatched it again, and it stayed "in progress" on a delivered run's
            # board (run R027, web-today-actions). Its changes are in the tree, unreviewed: it is reopened, and
            # the lead judges it like any unfinished item, handing it out again or settling it.
            lost = lost_items(board_items, _items_at_work(run)) if any(
                it.get("state") == team_board.IN_PROGRESS for it in board_items.values()) else []
            why_lost = ("its session ended without a report: the run was stopped while it worked. What it changed is in "
                        "the tree, unreviewed")
            for iid in lost:
                team_board.set_state(run, "harness", iid, team_board.REOPENED, attempt=rnd, reason=why_lost)
                if iid not in reported:
                    reports.append({"item": iid, "interrupted": True, "reason": why_lost})
                    reported.add(iid)
            for r in reports:
                rung_policy.record(repo_key, role="code", kind=str(r.get("kind") or "item"), rung=int(r.get("rung") or 0),
                                   ok=bool(r.get("done") and r.get("accepted")), cause=str(r.get("cause") or ""),
                                   item=r.get("item"), run=run)
            released = release_held(run, board_items)
            if released:
                board_items = team_board.fold_board(run)["items"]
            for x in _list(graph.get("items")):
                iid = _mapping(x).get("id")
                if iid not in reported:
                    reports.append({"item": iid, "notStarted": True,
                                    "reason": (board_items.get(iid) or {}).get("reason") or "not started"})
                    reported.add(iid)
            reports += still_open(board_items, reported)
            # What earlier reviews retired, and why: a lead is a new session each round and found these checks
            # "missing" and added them back (run R098's round 2 re-added the check its round 1 had retired, it
            # failed again, was handed out, and was retired again in round 3).
            from common import blackboard as _bb
            gone = {}
            for f in _bb.read_facts(run, kind="checks_retired"):
                d = _mapping(f.get("data"))
                for c in _list(d.get("checks")):
                    gone[str(c)] = f"round {d.get('round')}: {str(d.get('why') or '')[:300]}"
            if gone:
                reports.append({"item": "harness", "retiredChecks": gone,
                                "reason": "the lead's reviews of earlier rounds retired these checks as wrong. They are "
                                          "gone on purpose: do not add them back to `.cc/checks.json`."})
            if restored:
                reports.insert(0, {"item": "harness", "restoredLeadFiles": restored, "proposedPatch": proposal,
                                   "reason": "Review the proposed changes to the restored files."})
            # How much of the round went to test runs, and to which (common/test_budget.py).
            from common import test_budget
            tests = test_budget.summary(test_budget.runs(work, float(graph.get("startedAt") or 0))) if work else {}
            if tests:
                from common import blackboard as bb
                bb.post_fact(run, "harness", "test_time", {"round": rnd, **tests})
                reports.append({"item": "harness", "testTime": test_budget.summary_text(tests)})
        if run and not evaluation:
            # What the run's required review skill found in this round's reviews: the lead rules on each finding.
            from common import skill_review
            note = skill_review.pass_note(rnd, reports, i.get("skills"), skill_review.facts(run, but_round=rnd))
            if note:
                reports.append(note)
        # The round review's rung: the cheapest that has delivered rounds before (history across all
        # repositories), one higher for each round of this run that has not delivered. Starting it on
        # the cheapest rung every time cost run R106 two extra rounds: terra handed back
        # "verify" items twice before sol fixed the integration itself.
        round_rung, round_reason = 0, ""
        if not evaluation:
            top = _ladder_top(i.get("modelResolution"), "review")
            start, round_reason = rung_policy.start_rung(ROUND_REVIEW_REPO, role="round_review", kind="round", top=top)
            round_rung = min(start + max(rnd - 1, 0), top)
        spend = budget_gate.read_spend(run)["usd"] if run else 0.0
        verdict = _mapping(evaluation.get("structured"))
        # An item that declares it is no work (kind `none`) is not handed out: the lead of run R237 said delivered
        # and returned {"id": "none", "kind": "none", "title": "No further items"}, which round_rules took for work, and
        # a second round started an implementer and a reviewer on it (2026-12-19).
        verdict = {**verdict, "items": [x for x in _list(verdict.get("items"))
                                        if str(_mapping(x).get("kind") or "").strip().lower() != "none"]}
        # Delivered when every check passes and the lead asks for nothing more. The lead judges before the second
        # measurement, so a review that repaired the last red check itself cannot know it will pass: run R166
        # ended INCOMPLETE with 18 of 18 checks green and its lead saying "no product work remains".
        delivered = bool(i.get("allGreen")) and (bool(verdict.get("delivered")) or (bool(evaluation) and not _list(verdict.get("items"))))
        next_items = _list(verdict.get("items"))
        # An item whose every target is QA's (a journey, a load test, a screen) is not built: the lead of run face0176
        # handed out journey repairs again after being told twice (2026-12-03). The harness says so on the board.
        qa_items = [x for x in next_items if qa_only_item(_mapping(x))]
        if qa_items:
            next_items = [x for x in next_items if not qa_only_item(_mapping(x))]
            if run:
                team_board.post_lesson(run, "harness", "Not built: " + ", ".join(str(_mapping(x).get("id")) for x in qa_items)
                                       + ". Journeys, load and performance tests and screen comparisons are the QA team's; "
                                       "a build does not run their checks or hand out work for them.", confidence="high")

        if run and evaluation:
            if i.get("roundReviewRung") not in (None, "") and not skipped and not evaluation.get("reviewSkipped"):
                rung_policy.record(ROUND_REVIEW_REPO, role="round_review", kind="round",
                                   rung=int(i["roundReviewRung"]), ok=delivered, item=f"round {rnd}", run=run)
            board = team_board.fold_board(run)["items"]
            again = {str(_mapping(x).get("id")) for x in next_items}
            # An item the review hands out again under a new id names what it redoes (``replaces``): the reviews
            # that accepted those items missed something (every review counted as a success while the round
            # review re-issued work as fix-... items: 441 of 441 recorded).
            again |= {str(y).strip() for x in next_items for y in _list(_mapping(x).get("replaces")) if str(y).strip()}
            # How each item review did, for the review ladder: one that accepted an item the architect
            # then handed back missed something, so that kind of item gets a stronger reviewer next time.
            for r in reports:
                # The reviewer accepted it: right if the harness kept it and the
                # round review did not hand it back.
                # A QA challenger and a product skeptic are judged by what they judged (qa_measure, product_round).
                if r.get("reviewAccepted", r.get("accepted")) is True and r.get("flow") not in ("qa", "product"):
                    rung_policy.record(repo_key, role="review", kind=str(r.get("kind") or "item"),
                                       rung=int(r.get("reviewRung") or 0),
                                       ok=bool(r.get("accepted")) and r.get("item") not in again,
                                       item=r.get("item"), run=run)
            # The architect's judgment of the round settles every item it did not hand back: one an agent
            # left unfinished ("reopened") that the architect then completed is done too, or it stayed
            # "reopened" on a delivered run's board (run R246, launcher-integration). A delivered run
            # also settles items held or never started: the architect delivered without them.
            settles = {team_board.REVIEW, team_board.REOPENED} | (
                set(team_board.WAITING_STATES) if delivered else set())
            for iid, it in board.items():
                if it.get("state") in settles and (delivered or iid not in again):
                    team_board.set_state(run, "architect", iid, team_board.DONE,
                                         reason={team_board.REVIEW: "the architect accepted it",
                                                 team_board.REOPENED: "the architect completed it in review"}.get(
                                             it.get("state"), "the run was delivered without it"))
        from common import permissions as perm_mod
        limit = perm_mod.ceiling(run, i.get("ceilingUsd"))
        over = limit > 0 and spend >= limit
        # The decision is common/round_rules.py's, from the round's facts: delivered when all is green and the lead
        # names no more work; every red answered (a lead item that names it, a retired check, or a harness item); no
        # empty round; out of rounds or money with work left, an approver is asked. Model-checked (formal/rounds).
        retired = _retire_checks(work, run, rnd, verdict) if evaluation and not delivered else []
        stop, ask, max_rounds = False, {}, perm_mod.max_rounds(run, i.get("maxRounds"))
        if evaluation:
            from common import round_rules
            # A check the lead's review retires is no longer a check: it is not red, and it is not in the way of
            # delivery. It was still counted (the retiring happens here, after the second measurement), so a lead that
            # retired the one red check and said "delivered" got neither: nothing was green on record and nothing was
            # left to hand out, and an approver was asked for "rounds". Run R098 asked twice, at round 1 of 8 and
            # round 3 of 14, with 117 of 118 checks green and the 118th retired both times (2026-12-03).
            reds = [r for r in _last_reds(work) if str(r.get("id")) not in set(retired)]
            # Older workers recorded a missing selector for review findings (R232). The skill loop
            # below owns those verdicts. Keep every real check failure, even when its id starts with finding-.
            from swarm import fix_targets, spec
            unresolved = [r for r in reds if r.get("fixTarget") and r.get("command") == fix_targets.UNRESOLVED]
            review_ids = (fix_targets.review_only_ids(run, (r.get("id") for r in unresolved), spec.read_checks(work))
                          if unresolved else set())
            reds = [r for r in reds if not (r in unresolved and r.get("id") in review_ids)]
            green_now = not reds and bool(i.get("allGreen") or retired or review_ids)
            # What else the lead settled itself in its review: the red checks whose own script it changed.
            settled = _checks_changed_since_measured(work, reds)
            # The lead wrote its items before the second measurement. After it: an item whose every named check is
            # green now has nothing to fix and is not built; the others are told what is still red, with its output.
            next_items = _after_remeasure(run, work, next_items, reds, i.get("reviewedReds"))
            # The required review skill's open findings are reds like a failing check's (common/skill_review.py): a
            # lead item that names one, else the harness hands them out, until the loop stops (clean, settled, not
            # converging or at its cap). Nothing is green while one is open.
            from common import skill_review
            finding_reds = skill_review.fold(run, rnd, reports, verdict, i.get("skills")) if run else []
            if finding_reds:
                reds, green_now = reds + finding_reds, False
            # Planned items still open go into the next round's graph (open_planned): they are work, though neither
            # the lead nor a red names them.
            build_flow = str(i.get("flow") or "") not in ("qa", "product")
            carried = open_planned(run, rnd + 1, {str(_mapping(x).get("id")) for x in next_items}, mark=False) \
                if run and build_flow else []
            given = dict(all_green=green_now, reds=reds, lead_items=next_items, lead_retired=settled,
                         round_no=rnd, max_rounds=max_rounds, spent=spend, ceiling=limit,
                         width=int(i.get("maxWidth") or 0) or RED_ITEMS_MAX, handed=_handed(run), carried=len(carried))
            rule = round_rules.decide(**given)
            if run and limit > 0 and not rule["delivered"] and not rule["ask"]:
                # Out of money before the ceiling: the room pays for none of the next round's work at its floor.
                ahead = [_mapping(x) for x in next_items] + [_group_item(g) for g in rule["groups"]] + carried
                if ahead and not _affordable(run, rnd + 1, limit, ahead)[0]:
                    rule = round_rules.decide(**given, starved=True)
            if run and limit > 0 and not rule["delivered"] and perm_mod.budget_denied(run, limit):
                # An approver said no to more money during the round (an item's budget step asked): the run ends with
                # what it has, as on a no here. The request's id is the ceiling's, so the permissions step reads that no.
                rule = {**rule, "ask": "budget"}
            if run and rule["ask"] != "budget":
                # The round's items each asked the moment money was short, and money came (a grant, or what finished
                # items gave back): a budget request still pending is one no work waits on. Left open, it would hold
                # the run here, where the permissions step waits for every pending request.
                perm_mod.withdraw_budget(run, note=f"round {rnd} ended with no work waiting for money")
            delivered, stop = rule["delivered"], rule["stop"]
            groups = [_group_item(g) for g in rule["groups"]]
            if run:
                _stuck_notice(run, rnd, rule["groups"])
            have = {str(_mapping(x).get("id")) for x in next_items}
            next_items = next_items + [g for g in groups if g["id"] not in have]
            if run and rule["groups"]:
                from common import blackboard as bb
                bb.post_fact(run, "harness", HANDOUT_KIND, {"round": rnd, "groups": [g["group"] for g in rule["groups"]]})
            if run and rule["ask"]:
                from swarm.approval import repo_key as approval_repo_key
                key = approval_repo_key(i.get("target"), str(i.get("repoPath") or ""))
                ready = len(next_items) + len(carried)
                left = f"{ready} item(s) ready for the next round" if ready else "nothing it can hand out"
                if rule["ask"] == "budget":
                    ask = perm_mod.ask_budget(run, rnd, spent=spend, limit=limit, repo_key=key, why=(
                        f"The run spent ${spend:.2f} of its ${limit:.2f} by round {rnd}, with {left}. Add money and it "
                        "carries on from here; hand over and it ends with what it has."))
                else:
                    ask = perm_mod.ask_rounds(run, rnd, limit=max_rounds, repo_key=key, why=(
                        f"Round {rnd} of {max_rounds} is done and the run is not green, with {left}. Add rounds and it "
                        "carries on from here; hand over and it ends with what it has."))
        # The verification gate: once per run, when the run would be delivered (swarm/verify.py). Its outcome decides
        # whether the run is delivered after all.
        gate, focuses, gaps = "skip", [], {}
        if evaluation and delivered and not over and run:
            from common import blackboard as bb
            from swarm import verify as verify_mod
            if note := change_note(verdict.get('changeNote')):
                bb.post_fact(run, 'harness', 'public_change_note', note)
            plan = _mapping(i.get("verification"))
            # A later repair can clear a check-backed risk. Preserve other items' open
            # questions even if their reviewer finished in an earlier round.
            latest = {r.get("item"): r for f in bb.read_facts(run, kind=REPORT_KIND)
                      if (r := _mapping(f.get("data")))}
            from common import measure_plan
            passed = {r["id"] for r in measure_plan.last_measurement(work).get("results") or []
                      if verification.green([], [r])}
            gaps = verify_mod.risks(plan.get("risks"), verdict.get("risks"),
                                    *(r.get("risks") for r in latest.values()), passed=passed)
            focuses = verify_mod.plan_focuses(verify_mod.verifiers_mode(i.get("verifiers")),
                                              _list(plan.get("focuses")), gaps)
            if focuses and not bb.read_facts(run, kind=GATE_KIND):
                gate = "verify"
        return ok(task, {"delivered": delivered, "stop": stop, "idle": False, "maxRounds": max_rounds,
                         # Pre-upgrade definitions read fold.review before measurement. Keep them conservative.
                         "review": "none" if skipped else "lead", "reviewSkipped": skipped,
                         "questions": {f: gaps[f] for f in focuses if f in gaps},
                         "measurement": i.get("measuredBrief" if use_first else "reviewedBrief") or "",
                         "overBudget": over, "askBudget": ask.get("id") or "", "ask": ask.get("kind") or "", "ceilingUsd": limit,
                         "gate": gate, "focuses": focuses,
                         "items": next_items, "assessment": verdict.get("assessment") or "",
                         "reports": _outbound_reports(reports), "spentUsd": round(spend, 4),
                         "roundReviewRung": round_rung, "roundReviewReason": round_reason,
                         # A QA lead judges its rounds on the plan ladder's first rung and its last round on the top:
                         # on the top rung for every session, QA run R077's lead was a third of its spend for
                         # reading reports and chartering the next round. (A product lead is always on the top rung.)
                         "leadTier": _ladder_top(i.get("modelResolution"), "plan")
                         if rnd >= int(i.get("maxRounds") or 1) else 0,
                         # Where an earlier run stopped is news for the first round's review only: from the second
                         # round the review has this run's own measurements.
                         "resumeNote": fresh_resume_note(run, str(i.get("resumeNote") or ""))
                         if rnd <= 1 and not evaluation else "",
                         **_granted(run, work)},
                  [f"[swarm_round] delivered={delivered} spent=${spend:.2f} next={len(next_items)}"
                   + (f"; asking an approver for more {ask.get('kind')}" if ask else "")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_round", e)


RED_ITEMS_MAX = 8  # the round's width when the run sets none: how many red groups the harness may hand out
HANDOUT_KIND = "red_handout"  # which red groups the harness handed out, round by round (common/round_rules.py)


def _handed(run: str) -> dict[str, int]:
    """How many rounds each red group was handed out in, so far."""
    if not run:
        return {}
    from common import blackboard as bb
    out: dict[str, int] = {}
    for f in bb.read_facts(run, kind=HANDOUT_KIND):
        for g in _list(_mapping(f.get("data")).get("groups")):
            out[str(g)] = out.get(str(g), 0) + 1
    return out


def _retire_checks(work: str, run: str, rnd: int, verdict: dict) -> list[str]:
    """Drop the checks the lead's review rules invalid (``retireChecks``), the way a plan retires them
    (spec.merge_checks), and record which and why. The ids actually retired."""
    from swarm import spec as spec_mod
    asked = [str(x).strip() for x in _list(verdict.get("retireChecks")) if str(x).strip()]
    if not asked or not work or not os.path.isdir(work):
        return []
    blocked = {r["id"] for r in _last_reds(work) if verification.blocked(r)}
    asked = [cid for cid in asked if cid not in blocked]
    have = spec_mod.read_checks(work)
    gone = [c for c in asked if any(str(x.get("id")) == c for x in have)]
    if gone:
        with open(os.path.join(work, spec_mod.CHECKS_FILE), "w", encoding="utf-8") as fh:
            json.dump(spec_mod.merge_checks(have, {"retireChecks": gone}), fh, indent=1)
    gone += retire_screens(work, [c for c in asked if c.startswith("screen:")],
                           str(verdict.get("assessment") or "the lead's review retired it")[:300])
    if not gone:
        return []
    if run:
        from common import blackboard as bb
        bb.post_fact(run, "harness", "checks_retired", {"round": rnd, "checks": gone,
                                                         "why": str(verdict.get("assessment") or "")[:2000]})
    return gone


def retire_screens(work: str, asked: list[str], why: str) -> list[str]:
    """Retire screen comparisons (``screen:<name>``, or ``screen:<number>`` for every mock of that number) the lead
    ruled accepted: marked ``retired`` in `.cc/screens.json`, so the comparison skips them and screens-render still opens
    their routes. The results are not checks in `.cc/checks.json`, so ``retireChecks`` dropped them silently: run
    R266's lead retired 55 screens in round 8 and rounds 9 to 11 handed the same screens out again, each closed
    with no page change. Returns the result ids retired."""
    if not asked:
        return []
    path = os.path.join(work, SCREENS_FILE)
    rows = _list(_read_json_file(path))
    wanted = [a.split(":", 1)[1].strip() for a in asked if ":" in a]
    gone: list[str] = []
    for row in rows:
        name = os.path.splitext(os.path.basename(str(_mapping(row).get("mock") or "")))[0]
        if name and not row.get("retired") and any(name == w or name.startswith(w + "-") for w in wanted if w):
            row["retired"] = why
            gone.append(f"screen:{name}")
    if gone:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, indent=1)
    return gone


def _after_remeasure(run: str, work: str, items: list, reds: list[dict], reviewed=None) -> list:
    """The lead's items as the measurement after its review leaves them: dropped when a check the item names in
    ``fixes`` was red when the lead reviewed (``reviewed``: the red ids of the round's first measurement) and every
    check it names is green now (the lead's own fix did its work), else told which of them are still red and what each
    said. An item that names no check is kept as written.

    An item whose named checks were all green already when the lead wrote it is kept too: the lead knew they were
    green and still named work. Run R147's lead found two unit tests failing under `go test ./...` that no check
    ran, wrote an item for them and named the two nearest checks (`compiler-unit`, `vm-unit`, both green before and
    after its review); the item was dropped as "nothing left to fix", the run was delivered with the tests failing,
    and the verification gate found them and reopened it, a gate and a round later (2026-12-03). With no ``reviewed``
    (a run started before the round's decision was given it) nothing is known to have turned green: every item is kept."""
    from common import measure_plan
    red = {str(r.get("id")): r for r in reds}
    try:
        with open(os.path.join(work, measure_plan.LAST_MEASUREMENT), encoding="utf-8") as fh:
            measured = _list(_mapping(json.load(fh)).get("results"))
    except (OSError, ValueError):
        measured = []
    # Green for sure: measured, and passed. A check an item names that was not measured (a new one) is still its work.
    green = {str(_mapping(r).get("id")) for r in measured if _mapping(r).get("exitCode") in (0, "0")}
    was_red = {str(x) for x in _list(reviewed)}
    out, dropped = [], []
    for it in items:
        it = _mapping(it)
        fixes = [str(f) for f in _list(it.get("fixes")) if str(f).strip()]
        still = [f for f in fixes if f not in green]
        if fixes and not still and any(f in was_red for f in fixes):
            dropped.append(str(it.get("id")))
            continue
        if any(f in red for f in still) and len(still) <= len(fixes):
            said = "\n".join(f"- {f}: " + " ".join(str(red[f].get("output") or "").split())[-300:]
                             for f in still[:12] if f in red)
            note = (f"\n\nMEASURED AFTER THE LEAD'S REVIEW: still red: {', '.join(still)}"
                    + (f"; green now: {', '.join(f for f in fixes if f in green)}" if len(still) < len(fixes) else "")
                    + f". What each said:\n{said}")
            it = {**it, "fixes": still, "brief": str(it.get("brief") or "").split("\n\nMEASURED AFTER THE LEAD'S REVIEW")[0] + note}
        out.append(it)
    if dropped and run:
        from common import team_board
        team_board.post_lesson(run, "harness", "Not built: " + ", ".join(dropped) + ". The checks these items named "
                               "were red when the lead reviewed and are all green in the measurement after its review: "
                               "there is nothing left for them to fix.",
                               confidence="high")
    return out


STUCK_AFTER = 2   # hand-outs of the same reds after which the people following are told and the lead is asked to look at the check


def _stuck_notice(run: str, rnd: int, groups: list[dict]) -> None:
    """Tell the people following, once per count, that a group of reds is being handed out again after ``STUCK_AFTER``
    repairs did not turn it green, and tell the lead to look at the check itself. A notice, not a stop: the red is
    still answered. Run face0176 handed out repairs for the same three checks for nine rounds and $276; one of them
    could never pass (the harness read the wrong folders), and nothing said so (2026-12-03)."""
    from common import blackboard as bb, team_board
    told = {(str(_mapping(f.get("data")).get("group")), int(_mapping(f.get("data")).get("before") or 0))
            for f in bb.read_facts(run, kind="stuck_reds")}
    for g in groups:
        before, name = int(g.get("before") or 0), str(g.get("group"))
        if before < STUCK_AFTER or (name, before) in told:
            continue
        ids = ", ".join(str(r.get("id")) for r in g.get("reds") or [])
        bb.post_fact(run, "harness", "stuck_reds", {"round": rnd, "group": name, "before": before, "reds": ids})
        team_board.post_exception(run, "harness:rounds", f"{ids}: still red after {before} repairs", "stuck_check",
                                  f"`{ids}` was handed out {before} time(s), each repair was accepted by its review, and "
                                  f"it is red again in round {rnd}. That pattern is usually the check or the environment, "
                                  "not the code: the check cannot pass as written, or what it starts does not come up "
                                  "here. The lead is told to look at the check itself.")
        team_board.post_lesson(run, "harness", f"`{ids}` is red after {before} accepted repairs. Before another repair "
                               "is written: run the check yourself, read its output and the kept logs "
                               "(`.cc-cache/compose-logs/`), and decide whether the CHECK is wrong (fix or retire it) or "
                               "what it starts cannot come up here (say what it needs).", confidence="high")


def _checks_changed_since_measured(work: str, reds: list[dict]) -> list[str]:
    """The red checks whose own script has changed since the measurement that found them red. Only the lead may change a
    check (an item's change to one is put back), so the lead's review settled that red itself: the next measurement
    runs the changed check, and no repair item is handed out for it. When the lead fixed a check and named other work,
    the round was not measured again and the fixed check still read as red: run face0176's harness handed out
    `red-conductor` for it in rounds 12 and 13 (the second time on the top rung), to an agent that may not edit a
    check and had nothing to fix; one of them asked an approver for the lead's decision, and the run waited
    (2026-12-03)."""
    from common import measure_plan
    from swarm import spec as spec_mod
    try:
        with open(os.path.join(work, measure_plan.LAST_MEASUREMENT), encoding="utf-8") as fh:
            tree = str(_mapping(json.load(fh)).get("tree") or "")
    except (OSError, ValueError):
        return []
    if not tree:
        return []
    def scripts(c: dict) -> list[str]:
        # The check's own files: the one it names, and every file its command names (`node .cc/checks/x.mjs`).
        named = [str(c.get("file") or "")]
        try:
            named += shlex.split(str(c.get("command") or ""))
        except ValueError:
            pass
        return [a for a in dict.fromkeys(named) if a and not a.startswith(("-", "/")) and os.path.isfile(os.path.join(work, a))]
    files = {str(c.get("id")): scripts(c) for c in spec_mod.read_checks(work)}
    out = []
    for r in reds:
        rid = str(_mapping(r).get("id") or "")
        paths = files.get(rid) or []
        if paths and git.git(work, "diff", "--quiet", tree, "--", *paths, check=False).code != 0:
            out.append(rid)
    return out


def _last_reds(work: str) -> list[dict]:
    """The checks and screens that are not green in the clone's last measurement (``measure_plan.LAST_MEASUREMENT``)."""
    from common import measure_plan
    try:
        with open(os.path.join(work, measure_plan.LAST_MEASUREMENT), encoding="utf-8") as fh:
            results = _list(_mapping(json.load(fh)).get("results"))
    except (OSError, ValueError):
        return []
    from common import app_launch
    from swarm import spec as _spec
    # A journey, load or screen check is QA's (swarm/spec.py QA_NAMED): an older measurement of the clone may still
    # hold one, and it must not come back as a repair item.
    return [_mapping(r) for r in results if _mapping(r).get("exitCode") not in (0, "0") and not _mapping(r).get("qaOnly")
            and not _spec.qa_named(_mapping(r)) and not app_launch.legacy_gate(_mapping(r))]


def _group_item(g: dict) -> dict:
    """One group of reds (common/round_rules.py ``hand_out``) as an item: what fails, its output, and what done is."""
    from common import round_rules
    rs, name, before = g["reds"], g["group"], int(g.get("before") or 0)
    per = max(400, 6000 // max(len(rs), 1))
    from common import skill_review
    if name == skill_review.GROUP and all(_mapping(r.get("finding")).get("id") for r in rs):
        found = [_mapping(r.get("finding")) for r in rs]
        brief = ("The run's required review skill found these in the round's reviews, and the lead left them to be "
                 "fixed:\n\n" + skill_review.text(found) + "\n\nFix each one in the code (or, where the finding is "
                 "about a test, in the test). The next round's reviews run the skill again: a finding that comes back "
                 "is handed out again, and one that keeps coming back stops the loop with it still open. If you hold a "
                 "finding to be wrong, leave the code as it is for it and name it in `disputes` with your evidence (its "
                 "id and why): the lead architect rules on it at the round review, and a finding it declines is "
                 "closed.")
        if before:
            brief += f"\n\nThese were handed out {before} time(s) before: find the real cause first."
        return {"id": "review-findings" + (f"-{before + 1}" if before else ""), "title":
                f"Fix the {len(rs)} finding(s) of the run's review skill", "brief": brief, "kind": "fix", "rung": before,
                "dependsOn": [], "fixes": [str(r.get("id")) for r in rs], "group": name}
    if name.startswith(round_rules.SCREEN_PREFIX):
        route = name[len(round_rules.SCREEN_PREFIX):]
        screens = [str(r.get("id"))[len(round_rules.SCREEN_PREFIX):] for r in rs]
        brief = (f"The page at `{route}` does not match its screen(s). The harness compared the page with each screen's "
                 "contract, component by component; the differences:\n\n"
                 + "\n\n".join(f"`{MOCKS_DIR}/{n}.html`:\n{str(r.get('output') or '')[:per]}" for n, r in zip(screens, rs))
                 + "\n\nPort each screen's HTML into the template's components: the same `ui-` components, order, "
                 "nesting and text, from the seeded data. Do not run the checks: the harness renders and compares the "
                 "page again after the round.")
        title = f"Make the page at {route} match its screen" + ("s" if len(rs) > 1 else "")
        iid = f"screen-{_slug(route.strip('/') or screens[0])}"
    else:
        evidence = "\n\n".join(f"- `{r.get('id')}`: `{r.get('command')}` exits {r.get('exitCode')}; its output:\n"
                                f"```\n{_check_output(str(r.get('output') or ''), True, per)}\n```" for r in rs)
        # Told not to run them: handed a check's command, run R085's red-platform agent ran it five times.
        brief = (f"These checks fail on the tree and nothing in this round fixed them:\n\n{evidence}"
                 "\n\nFind why each fails from its script and its output (the program, or the check itself when it tests "
                 "what the design no longer says) and fix it. Do not run the checks: the harness measures as soon as the "
                 "round ends, runs a check that fails once more alone before calling it red, and a check still red comes "
                 "back with its output.")
        title = f"Make the {len(rs)} red {name} check(s) pass"
        iid = f"red-{_slug(name)}"
    if before:
        brief += f"\n\nThis was handed out {before} time(s) before and is still red: find the real cause first."
    return {"id": iid[:60], "title": title, "brief": brief, "kind": "ui" if name.startswith(round_rules.SCREEN_PREFIX)
            else "fix", "rung": before, "dependsOn": [], "fixes": [str(r.get("id")) for r in rs], "group": name}


MAX_FINDINGS = 5  # per verifier: more than that from one reader is a flood, not a review


def _rule_schema() -> dict:
    from swarm import verify as verify_mod
    item = ITEMS_SCHEMA["properties"]["items"]["items"]
    repair = {**item, "required": [*item["required"], "fixes"],
              "properties": {**item["properties"], "fixes": {"type": "array", "items": {"type": "string"},
                             "description": "IDs of adopted findings this repair corrects, e.g. v2."}}}
    return {"type": "object", "properties": {**verify_mod.RULE_SCHEMA["properties"],
                                               "items": {"type": "array", "items": repair}},
            "required": ["rulings", "assessment", "items"]}


def _copy_path(work: str, run: str, name: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(work)), f"verify-{run[:8]}-{name}")


@worker_task(task_definition_name="swarm_verify_fork")
def swarm_verify_fork(task):
    """Start the verification gate: one session per focus, each in its own throwaway copy of the committed
    tree (the request-fidelity one with no design, no checks, no board and no history, so it cannot inherit
    the lead's reading), with no board feed. Marks the run as verified so the gate never runs twice."""
    i = task.input_data or {}
    try:
        from common import budget_gate, context_pack, prompt_files, retrospective
        from common import blackboard as bb
        from swarm import team as team_mod
        from swarm import verify as verify_mod
        work, run = str(i["workdir"]), str(i.get("runId") or "")
        focuses = [f for f in _list(i.get("focuses")) if f in verify_mod.FOCUSES][:verify_mod.MAX_VERIFIERS]
        informed = [focus for focus in focuses if focus != "fidelity"]
        handouts = retrospective.handouts(str(i.get("repoPath") or ""), work, roles=("verifier",),
                                          tasks=[f"{i.get('description') or ''}\n{verify_mod.FOCUSES[f]}" for f in informed],
                                          context=f"run {run}") if informed else []
        by_focus = {focus: row["verifier"] for focus, row in zip(informed, handouts)}
        if run:
            bb.post_fact(run, "harness", GATE_KIND, {"round": int(i.get("round") or 0), "focuses": focuses})
        from common import permissions as perm_mod
        spent = budget_gate.read_spend(run)["usd"] if run else 0.0
        ceiling = perm_mod.ceiling(run, i.get("ceilingUsd"))
        cap = round(max((ceiling - spent) / max(3 * len(focuses), 1), 0.5), 2) if ceiling > 0 else None
        tasks, inputs, copies = [], {}, {}
        from swarm import fix_targets
        targeted = fix_targets.verification_targets(run, work) is not None
        for focus in focuses:
            blind = focus == "fidelity"
            copy = verify_mod.copy_tree(work, _copy_path(work, run, focus),
                                        strip=(".git", ".cc", "design", ".cc-cache", ".run") if blind else (".run",))
            if targeted:
                from pathlib import Path
                marker = Path(copy, fix_targets.REPAIR_MARKER)
                marker.parent.mkdir(exist_ok=True)
                marker.touch()
            if blind:
                from common import github_attachments
                github_attachments.copy_request_files(work, copy)
                from pathlib import Path
                history = Path(work, experience.HISTORY)
                if history.is_file():
                    dest = Path(copy, experience.HISTORY)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(history.read_bytes())
                from common import request_images
                if request_images.NOTE in str(i.get("description") or ""):
                    request_images.copy_to(work, copy)
            question = _mapping(i.get("questions")).get(focus)
            brief = verify_mod.FOCUSES[focus]
            if question:
                brief += "\nLimit your probe to this outstanding question. Reuse measured evidence.\n" + question
            ctx = {"request": i.get("description") or "", "focus": focus, "focusBrief": brief,
                   "measurement": "" if blind else str(i.get("currentMeasurement") or i.get("measurement") or ""),
                   "precedence": "" if blind else team_mod.PRECEDENCE,
                   "learnings": "" if blind else by_focus[focus]["text"],
                   "maxFindings": str(MAX_FINDINGS), "maxNotes": str(verify_mod.MAX_NOTES),
                   "verificationContext": context_pack.verifier_part(copy, str(i.get("description") or ""),
                                                                    str(i.get("base") or ""), focus)}
            ref = f"verify_{focus}"
            path = prompt_files.stash(copy, ref, f"verify {focus}", ctx)
            tasks.append({"name": "coding_agent", "taskReferenceName": ref, "type": "SIMPLE", "optional": True})
            inputs[ref] = {
                "worktreePath": copy, "templateKey": "swarm_verify", "promptPath": path, "promptContext": {},
                "modelRole": "judge", "schema": verify_mod.VERIFY_SCHEMA, "sharedTree": False, "allowedWriteRoots": [],
                "allowedTools": SWARM_ALLOWED_TOOLS, "disallowedTools": SWARM_DISALLOWED_TOOLS, "maxTurns": 80,
                **{k: i.get(k) for k in ("modelProfile", "modelPolicy", "modelPolicySource", "modelPolicySha256",
                                         "modelsConfig", "modelOverrides", "modelResolution", "skills")},
                "promptTemplate": "", "promptTemplateSource": "",
                **({"maxBudgetUsd": cap} if cap is not None else {}),
                "spendRunId": run, "spendAuthor": f"verify:{focus}",
                "learningsGiven": {} if blind else by_focus[focus]["given"],
            }
            copies[ref] = {"focus": focus, "path": copy}
        return ok(task, {"dynamicTasks": tasks, "dynamicTasksInput": inputs, "copies": copies, "focuses": focuses},
                  [f"[swarm_verify_fork] {len(tasks)} verifier(s): {', '.join(focuses) or 'none'}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_verify_fork", e)


def _gate_groups(i: dict, targets) -> dict:
    """The verifiers' findings, sorted before anything is run: the ones to reproduce, grouped by requirement (same
    behavior, one finding), and what is dropped at once (incomplete, already ruled, an unusable script), with the
    notes and the verifiers that never answered."""
    from swarm import verify as verify_mod
    work = str(i["workdir"])
    fork = _mapping(i.get("fork"))
    # Inside the round loop Conductor names each forked task `<ref>__<iteration>` in the join's output.
    results = {re.sub(r"__\d+$", "", str(k)): v for k, v in _mapping(i.get("results")).items()}
    request = str(i.get("description") or "")
    sources = verify_mod.quote_sources(work, request)
    # R244 recorded automatic quote misses as follow-ups. R288 lost a
    # ruling under its ledger key. Neither is a decision to defer the defect.
    automatic = ("reproduced, but it quotes nothing in the request, the spec or the seams",
                 "the lead gave no ruling")
    ruled = {str(e.get("key")): e for e in verify_mod.read_ledger(work)
             if not (e.get("ruling") == "followup" and e.get("reason") in automatic)}
    notes, followups, dropped, timed_out = [], [], [], []
    groups: dict[str, list[dict]] = {}
    for ref, meta in _mapping(fork.get("copies")).items():
        meta = _mapping(meta)
        focus, copy = str(meta.get("focus")), str(meta.get("path"))
        st = _mapping(_mapping(results.get(ref)).get("structured"))
        if not st:
            timed_out.append(focus)
            continue
        notes += [f"[{focus}] {n}" for n in _list(st.get("notes"))[:verify_mod.MAX_NOTES]]
        found = [_mapping(f) for f in _list(st.get("findings"))]
        for f in found[MAX_FINDINGS:]:
            dropped.append({"focus": focus, "requirement": f.get("requirement"), "why": f"over {MAX_FINDINGS} findings from one verifier"})
        for f in found[:MAX_FINDINGS]:
            f = {**f, "focus": focus, "copy": copy}
            fields = ("requirement", "expected", "observed")
            if targets is None:
                fields += ("file", "command")
            if not all(isinstance(f.get(k), str) and f[k].strip() for k in fields):
                dropped.append({"focus": focus, "requirement": f.get("requirement"), "why": "incomplete finding"})
                continue
            check = f.get("check") if focus == "checks" and f.get("mutation") else ""
            behavior = verify_mod.key("\n".join((f["expected"], f["observed"], str(check or ""))))
            k = verify_mod.key(f["requirement"] + "\n" + behavior)
            # Older ledger rows have only the requirement hash: retain their exact ruling.
            if verify_mod.key(f["requirement"]) in ruled:
                k = verify_mod.key(f["requirement"])
            if k in ruled:
                dropped.append({"focus": focus, "requirement": f["requirement"],
                                "why": f"already ruled ({ruled[k].get('ruling')}): {ruled[k].get('reason') or ''}"[:300]})
                continue
            problem = verify_mod.target_problem(f, work, targets)
            if problem and targets is None:
                dropped.append({"focus": focus, "requirement": f["requirement"], "why": f"unusable reproduction: {problem}"})
                continue
            # Exact wording identifies the source. A reproduced paraphrase still needs a scope ruling
            # (R244 lost two CodeGraph findings before the lead could see them).
            k = next((g for g, members in groups.items() if members[0]["behavior"] == behavior
                      and verify_mod.same_requirement(members[0]["requirement"], f["requirement"])), k)
            source = verify_mod.quoted_in(f["requirement"], sources)
            if not source and f.get("source"):
                source = f"verifier cites {f['source']}, no exact quote, check scope"
            direct = source == "request" and verify_mod.direct_requirement(f["requirement"], request)
            groups.setdefault(k, []).append({**f, "behavior": behavior, "source": source, "direct": direct})
    todo = []
    for n, (k, candidates) in enumerate(groups.items(), 1):
        if n > verify_mod.MAX_REPRODUCTIONS:
            dropped += [{"focus": c["focus"], "requirement": c["requirement"], "why": "over the reproduction cap"}
                        for c in candidates]
            continue
        todo.append({"id": f"v{n}", "key": k, "candidates": candidates})
    return {"todo": todo, "notes": notes, "followUps": followups, "dropped": dropped, "timedOut": timed_out}


def gate_reproduce(work: str, run: str, group: dict, lacking: dict | None = None) -> dict:
    """Reproduce one finding (its candidates in turn, until the harness sees one): ``{"id", "kind", "entry"}``, kind
    ``blocking`` (reproduced, needs a scope ruling), ``dropped`` or ``unresolved`` (could not run).
    Each finding has copies of its own
    (``repro-<id>``). ``lacking``: the runners this host still lacks after they were asked for (``_await_runners``),
    each with why; a probe that needs one is not started."""
    import shutil
    from common import check_execution, test_budget
    from common.coding_agent import _tool_cache_env
    from swarm import spec as spec_mod
    from swarm import verify as verify_mod
    targets = verify_mod.command_targets(work, run)
    checks = {str(c.get("id")): c for c in spec_mod.read_checks(work)}
    env = {**check_execution.inherited_environment(_tool_cache_env(work)), **test_budget.HARNESS_ENV}
    fid, k, candidates = str(group["id"]), str(group["key"]), [_mapping(c) for c in _list(group.get("candidates"))]
    focuses = sorted({x["focus"] for x in candidates})
    outcome = None
    unresolved = []
    if targets is not None:
        checks = targets
    for c in candidates:
        problem = verify_mod.target_problem(c, work, targets)
        if problem:
            unresolved.append(problem)
            continue
        tool = verify_mod.missing_runner(c["command"])
        if tool and tool in (lacking or {}):
            unresolved.append(f"its runner `{tool}` is not installed on this host ({lacking[tool]})")
            continue
        outcome = verify_mod.reproduce(work, c, os.path.join(c["copy"], c["file"]),
                                       _copy_path(work, run, f"repro-{fid}"), env, checks)
        if outcome.get("unresolved"):
            unresolved.append(outcome["why"])
        if outcome["ok"]:
            # Kept in the run's tree (git-excluded) so the check can be adopted after the copies go.
            keep = os.path.join(work, verify_mod.KEEP, fid)
            os.makedirs(keep, exist_ok=True)
            kept = os.path.join(keep, os.path.basename(c["file"]))
            shutil.copy2(os.path.join(c["copy"], c["file"]), kept)
            return {"id": fid, "kind": "blocking", "entry": {
                "id": fid, "key": k, "focuses": focuses,
                **{x: c.get(x) or "" for x in ("requirement", "source", "expected", "observed", "file", "command",
                                               "mutation", "check")},
                "kept": kept, "reproduction": outcome, "direct": c.get("direct") is True,
                # A check-strength finding only from the checks verifier (verify.reproduce).
                **({} if c.get("focus") == "checks" else {"mutation": "", "check": ""})}}
    if unresolved:
        return {"id": fid, "kind": "unresolved", "entry": {"id": fid, "requirement": candidates[0].get("requirement", ""),
                "why": "; ".join(dict.fromkeys(unresolved))}}
    return {"id": fid, "kind": "dropped", "entry": {
        "focus": ", ".join(focuses), "requirement": candidates[0]["requirement"] if candidates else "",
        "why": f"not reproduced by the harness: {(outcome or {}).get('why')}"}}


def _correction_steps(i, groups, steps, targets):
    """One bounded hand-back per verifier, in its original copy and remaining session budget.
    A correction may change only how to run a finding, never what it claims."""
    from common import prompt_files
    from swarm import verify
    pending = {}
    for g, step in zip(groups, steps):
        reasons = [verify.target_problem(c, i["workdir"], targets) for c in g["candidates"]]
        if reasons and all(reasons):
            first = g["candidates"][0]
            pending.setdefault(first["focus"], []).append((g["id"], first, step, reasons[0]))
    result = []
    fork = _mapping(i.get("fork"))
    reports = {re.sub(r"__\d+$", "", k): v for k, v in _mapping(i.get("results")).items()}
    for focus, rows in pending.items():
        ref = "verify_" + focus
        original = _mapping(fork.get("dynamicTasksInput")).get(ref)
        if not original:
            continue
        args = dict(original)
        report = _mapping(reports.get(ref))
        if args.get("maxBudgetUsd") is not None:
            remaining = float(args["maxBudgetUsd"]) - float(report.get("costUsd") or 0)
            if remaining <= 0:
                continue
            args["maxBudgetUsd"] = remaining
        prompt = ("Correct only the following rejected verification probes. Keep each original claim. "
                  "Each probe must be a single self-contained file under .cc/checks/verify-*.py or .cjs. "
                  "Inline any helper you created: only this one file is copied. Use one named pytest test "
                  "(pytest .cc/checks/verify-name.py::test_case) or node --test .cc/checks/verify-name.cjs. "
                  "Exercise only the reported behavior. No suite runners. Return its id, file and command.\n"
                  + "\n".join(json.dumps({"id": fid, "file": c.get("file"), "expected": c["expected"],
                                           "observed": c["observed"], "reason": why}) for fid, c, _, why in rows))
        name = "correct_" + focus
        fields = {k: {"type": "string"} for k in ("id", "file", "command")}
        args.update(templateKey="", promptPath=prompt_files.stash(args["worktreePath"], name, prompt),
                    schema={"type": "object", "required": ["probes"], "properties": {"probes": {"type": "array",
                            "items": {"type": "object", "properties": fields, "required": list(fields)}}}})
        result.append({"name": "coding_agent", "type": "SIMPLE", "optional": True,
                       "taskReferenceName": name, "inputParameters": args})
        for _, _, step, _ in rows:
            step["inputParameters"].update(correctedFocus=focus, correction="${" + name + ".output.structured}")
    return result


def _parallel_probes(branches, ref):
    """Conductor joins the last step of each independent branch. A single branch needs no fork."""
    if len(branches) < 2:
        return branches[0] if branches else []
    return [{"name": "fork", "taskReferenceName": ref, "type": "FORK_JOIN", "forkTasks": branches},
            {"name": "join", "taskReferenceName": ref + "_join", "type": "JOIN", "joinMode": "SYNC",
             "joinOn": [branch[-1]["taskReferenceName"] for branch in branches]}]


def _probe_steps(steps, corrections):
    # R121 serialized four isolated reproductions. Each correction owns its verifier's
    # copy, so only probes reading that copy wait for it. Candidates within a finding stay ordered.
    branches = [[step] for step in steps if not step["inputParameters"].get("correctedFocus")]
    for correction in corrections:
        name = correction["taskReferenceName"]
        probes = [[step] for step in steps if step["inputParameters"].get("correctedFocus") == name[len("correct_"):]]
        branches.append([correction, *_parallel_probes(probes, name + "_probes")])
    return _parallel_probes(branches, "parallel_probes")


@worker_task(task_definition_name="swarm_gate_plan")
def swarm_gate_plan(task):
    """Give each finding its own task and scratch tree. Only invalid probes wait for their verifier's correction."""
    i = task.input_data or {}
    try:
        from swarm import verify
        work, run = str(i["workdir"]), str(i.get("runId") or "")
        targets = verify.command_targets(work, run)
        plan = _gate_groups(i, targets)
        steps = [{"name": "swarm_gate_reproduce", "taskReferenceName": f"reproduce_{g['id']}", "type": "SIMPLE",
                  "inputParameters": {"workdir": "${workflow.input.workdir}", "runId": "${workflow.input.runId}",
                                      "repoKey": "${workflow.input.repoKey}",
                                      "waitMinutes": "${workflow.input.waitMinutes}",
                                      "group": f"${{workflow.input.{g['id']}}}"}} for g in plan["todo"]]
        tasks, inputs = [], {}
        if steps:
            corrections = _correction_steps(i, plan["todo"], steps, targets)
            definition = {"name": "gate_reproductions", "version": 1, "schemaVersion": 2, "tasks": _probe_steps(steps, corrections),
                          "description": "Independent findings run in parallel, each in a private copy",
                          "outputParameters": {t["taskReferenceName"]: f"${{{t['taskReferenceName']}.output}}" for t in steps}}
            tasks = [{"name": "gate_reproductions", "taskReferenceName": "reproductions_chain", "type": "SUB_WORKFLOW",
                      "subWorkflowParam": {"name": "gate_reproductions", "workflowDefinition": definition}}]
            from swarm import approval
            inputs = {"reproductions_chain": {
                "workdir": work, "runId": run, "waitMinutes": i.get("waitMinutes") or 0,
                # The repository's standing grants are kept under this key (swarm_permissions, swarm_host_check).
                "repoKey": approval.repo_key(i.get("target"), str(i.get("repoPath") or "")),
                **{g["id"]: verify.transport_group(g) for g in plan["todo"]}}}
        return ok(task, {**plan, "dynamicTasks": tasks, "dynamicTasksInput": inputs},
                  [f"[swarm_gate_plan] {len(plan['todo'])} finding(s) to reproduce, {len(plan['dropped'])} dropped"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_gate_plan", e)


def _await_runners(task, i: dict, group: dict) -> dict:
    """The runners this host still lacks for a finding's probes, each with why, after asking for them. A command the
    work needs and the host lacks is a `tool` request wherever it turns up (docs/PERMISSIONS.md, common/tools.py):
    asked once, and the step waits while someone installs it or an approver has the harness install it; then the probe
    runs. Only a refusal leaves the probe unrun. Run R163's probe needed pytest: nobody was asked, the probe
    exited 127, and the run ended FAILED; the person installed pytest the next morning and nothing could use it,
    because the reproduction had already answered (2026-12-13)."""
    from common import permissions, tools
    from swarm import approval, verify
    run, work = str(i.get("runId") or ""), str(i.get("workdir") or ".")
    need = list(dict.fromkeys(tool for tool in (verify.missing_runner(str(c.get("command") or ""))
                                                for c in group["candidates"]) if tool))
    if not need or not run:
        return {}
    from common.progress import ProgressReporter
    reporter = ProgressReporter(task, heartbeat_s=15.0).start()
    lacking = {}
    try:
        for tool in need:
            request = {"kind": "tool", "target": tool,
                       "why": f"the verification gate runs a verifier's reproduction for finding {group['id']} with it"}
            decision = approval.ask_and_wait(
                run, request, workdir=work, repo=str(i.get("repoKey") or os.path.abspath(work)), by="harness:gate",
                reporter=reporter, wait_s=float(i.get("waitMinutes") or 0) * 60,
                progress=f"waiting for `{tool}`: install it on this host, or grant the request to have the harness "
                         f"install it; finding {group['id']}'s reproduction runs with it")
            if not tools.on_path(tool):
                lacking[tool] = ("an approver granted the request, and it is still not on this host"
                                 if decision.get("decision") == "grant"
                                 else "an approver denied installing it" if decision.get("decision") == "deny"
                                 else "nobody decided the request to install it")
    finally:
        reporter.stop()
    return lacking


@worker_task(task_definition_name="swarm_gate_reproduce")
def swarm_gate_reproduce(task):
    """Reproduce one verifier finding (gate_reproduce), once this host has what its probe runs with."""
    i = task.input_data or {}
    try:
        from swarm import verify
        group = verify.read_group(i["group"])
        for candidate in group["candidates"]:
            for edit in _list(_mapping(i.get("correction")).get("probes")):
                if edit.get("id") == group["id"] and candidate.get("focus") == i.get("correctedFocus"):
                    candidate.update(file=edit.get("file") or "", command=edit.get("command") or "")
                    break
        lacking = _await_runners(task, i, group)
        out = gate_reproduce(str(i["workdir"]), str(i.get("runId") or ""), group, lacking)
        return ok(task, out, [f"[swarm_gate_reproduce] {out['id']}: {out['kind']}"]
                  + [f"[swarm_gate_reproduce] this host lacks `{tool}`: {why}" for tool, why in lacking.items()])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_gate_reproduce", e)


@worker_task(task_definition_name="swarm_gate")
def swarm_gate(task):
    """Route reproduced defects to repair or a scope ruling. Same behavior, one finding.
    A previous lead ruling stands. The sorting is
    swarm_gate_plan's and each reproduction a task of its own (swarm_gate_reproduce): this step runs nothing.

    A finding the harness could not run (``unresolved``) never ends the run and never blocks delivery: nothing
    confirmed it, and it is reported as a follow-up with the reason (swarm_gate_apply). This step failed the run for
    one, and since it runs nothing, each resumption folded the same results into the same failure: run R163 was
    resumed eight times in 2 h 45 min, with every check green and its lead ready to deliver (2026-12-12)."""
    i = task.input_data or {}
    try:
        from common import blackboard as bb
        from swarm import verify as verify_mod
        run = str(i.get("runId") or "")
        plan = _mapping(i.get("plan"))
        notes, followups = _list(plan.get("notes")), list(_list(plan.get("followUps")))
        dropped, timed_out = list(_list(plan.get("dropped"))), _list(plan.get("timedOut"))
        # The chain's output holds each reproduction's output (inside the round loop Conductor names the forked
        # task `<ref>__<iteration>` in the join's output).
        done = {}
        for chain_out in _mapping(i.get("reproduced")).values():
            for out in _mapping(chain_out).values():
                out = _mapping(out)
                if out.get("id"):
                    done[str(out["id"])] = out
        blocking, unresolved = [], []
        for g in (_mapping(x) for x in _list(plan.get("todo"))):
            out = done.get(str(g.get("id")))
            if not out:
                unresolved.append(verify_mod.unresolved_entry(g, "its reproduction did not finish"))
            elif out.get("kind") == "unresolved":
                unresolved.append(verify_mod.unresolved_entry(g, str(_mapping(out.get("entry")).get("why") or "")))
            elif out.get("kind") == "blocking":
                blocking.append(_mapping(out.get("entry")))
            elif out.get("kind") == "followup":
                followups.append(_mapping(out.get("entry")))
            else:
                dropped.append(_mapping(out.get("entry")))
        # In R091 the lead surveyed unrelated modules after reproduction.
        # Keep every reproduction for application. Only unresolved scope needs the lead.
        automatic = [f["id"] for f in blocking if f.get("direct") is True and not f.get("mutation")
                     and _mapping(f.get("reproduction")).get("ok") is True]
        pending = [f for f in blocking if f["id"] not in automatic]
        if run:
            bb.post_fact(run, "harness", "swarm_gate_fold", {
                "automatic": automatic,
                "blocking": [{k2: b[k2] for k2 in ("id", "focuses", "requirement", "command")} for b in blocking],
                "followUps": len(followups), "unresolved": unresolved, "dropped": dropped, "notes": notes, "timedOut": timed_out})
        counts = {"blocking": len(blocking), "followUps": len(followups), "dropped": len(dropped), "notes": len(notes),
                  "timedOut": len(timed_out), "unresolved": len(unresolved)}
        return ok(task, {"blocking": blocking, "unresolved": unresolved,
                         "automatic": automatic, "hasBlocking": "rule" if pending else "none",
                         "table": verify_mod.table(pending), "followUps": followups, "notes": notes,
                         "dropped": dropped, "timedOut": timed_out, "counts": counts},
                  [f"[swarm_gate] {counts}"]
                  + [f"[swarm_gate] not run by the harness: {u['id']} ({u['why'][:200]})" for u in unresolved])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_gate", e)


@worker_task(task_definition_name="swarm_gate_apply")
def swarm_gate_apply(task):
    """Carry out the lead's rulings. A fix makes the finding's reproduction a frozen check (the ordinary
    rounds then prove the fix once, and it can never regress); a defect to fix reopens the run for one more
    round; follow-ups go to the run's output. Every ruling is kept in ``.cc/findings.json`` so it is never
    raised again, and recorded per verifier so a verifier this repository keeps rejecting is skipped.

    A finding the harness could not run (the gate's ``unresolved``) is reported as a follow-up with the reason it
    did not run. It is not kept as ruled: nobody judged it, and a later run may raise it and reproduce it."""
    i = task.input_data or {}
    try:
        import shutil
        from common import budget_gate, rung_policy
        from common import blackboard as bb
        from swarm import spec as spec_mod
        from swarm import verify as verify_mod
        work, run = str(i["workdir"]), str(i.get("runId") or "")
        gate = _mapping(i.get("gate"))
        automatic = _list(gate.get("automatic"))
        rule = _mapping(_mapping(i.get("rule")).get("structured"))
        rulings = {str(_mapping(r).get("id")): _mapping(r) for r in _list(rule.get("rulings"))}
        repo_key = rung_policy.repo_key(str(i.get("repoPath") or ""))
        ledger = verify_mod.read_ledger(work)
        checks = spec_mod.read_checks(work)
        adopted, followups, rejected, fix_items = [], [], [], {}
        for f in (_mapping(x) for x in _list(gate.get("blocking"))):
            # A lead consulting .cc/findings.json may use the stable finding key
            # instead of this run's vN label. Never match by position or prose.
            r = rulings.get(str(f["id"]))
            if not r and f.get("key"):
                r = rulings.get(str(f["key"]))
            if f["id"] in automatic:
                r = {"ruling": "fix", "reason": "Reproduced against an explicit requirement in the current request."}
            if not r:
                r = {"ruling": "followup", "reason": "the lead gave no ruling"}
            ruling = str(r.get("ruling") or "followup")
            if ruling == "fix":
                dst = os.path.join(work, str(f["file"]))
                if os.path.lexists(dst):
                    ruling, r = "followup", {"reason": f"its check path {f['file']} is taken"}
                else:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(str(f["kept"]), dst)
                    cid = "verify-" + _ref(f["id"] + "-" + str(f["requirement"]))
                    checks.append({"id": cid, "file": f["file"], "command": f["command"], "fixCommand": f["command"], "covers": [],
                                   "level": spec_mod.reproduction_level(work, f),
                                   "scenario": f"{f['requirement']} (found by verification: expected {f['expected']}; "
                                               f"observed {f['observed']})"})
                    adopted.append(cid)
                    if not f.get("mutation"):
                        fix_items[f["id"]] = {
                            "id": f"fix-{cid}"[:60], "title": f"Fix: {str(f['requirement'])[:100]}",
                            "brief": (f"Restore this behavior: {f['requirement']}\nExpected: {f['expected']}\n"
                                      f"Observed: {f['observed']}\n{r.get('reason') or ''}\n"
                                      f"The check `{cid}` (`{f['command']}`) reproduces it and must pass. "
                                      "The harness runs it after your edits."),
                            "kind": "fix", "rung": 0, "dependsOn": [], "fixes": [cid]}
            if ruling == "followup":
                followups.append({"requirement": f["requirement"], "expected": f["expected"], "observed": f["observed"],
                                  "why": r.get("reason") or "", "focus": ", ".join(_list(f.get("focuses")))})
            elif ruling == "reject":
                rejected.append({"id": f["id"], "requirement": f["requirement"], "why": r.get("reason") or ""})
            for focus in _list(f.get("focuses")):
                rung_policy.record(repo_key, role="verify", kind=str(focus), rung=0, ok=ruling == "fix",
                                   item=str(f.get("id")), run=run)
            ledger.append({"key": f.get("key"), "requirement": f["requirement"], "ruling": ruling,
                           "reason": r.get("reason") or "", "run": run, "focuses": _list(f.get("focuses"))})
        for f in (_mapping(x) for x in _list(gate.get("followUps"))):
            followups.append({k: f.get(k) for k in ("requirement", "expected", "observed", "why", "focus")})
            ledger.append({"key": f.get("key"), "requirement": f.get("requirement"), "ruling": "followup",
                           "reason": f.get("why") or "", "run": run, "focuses": [f.get("focus")]})
        not_run = [_mapping(x) for x in _list(gate.get("unresolved"))]
        for f in not_run:
            followups.append({**{k: f.get(k) for k in ("requirement", "expected", "observed", "focus")},
                              "why": f"the harness could not run its reproduction ({str(f.get('why') or '')[:300]}), "
                                     "so nothing confirmed or refuted it"})
        if adopted:
            with open(os.path.join(work, spec_mod.CHECKS_FILE), "w", encoding="utf-8") as fh:
                json.dump(checks, fh, indent=1)
        if _list(gate.get("blocking")) or _list(gate.get("followUps")):
            verify_mod.write_ledger(work, ledger)
        from common import permissions as perm_mod
        spend = budget_gate.read_spend(run)["usd"] if run else 0.0
        limit = perm_mod.ceiling(run, i.get("ceilingUsd"))
        over = limit > 0 and spend >= limit
        fixes = list(fix_items)
        reopen = bool(fixes) and not over
        delivered = not fixes
        git.stage_all(work)
        if git.git(work, "diff", "--cached", "--quiet", check=False).code != 0:
            git.git(work, "commit", "--quiet", "--no-verify", "-m",
                    f"verification: {len(adopted)} finding(s) adopted as checks")
        from common import fs
        for meta in _mapping(_mapping(i.get("fork")).get("copies")).values():
            fs.remove_tree(str(_mapping(meta).get("path") or ""), must=False)
        # The lead may defer reproduced work outside this release. Count the final list,
        # including those decisions and unresolved reproductions (R205).
        counts = {**_mapping(gate.get("counts")), "followUps": len(followups)}
        summary = (f"Verification ({', '.join(_list(_mapping(i.get('fork')).get('focuses'))) or 'no verifiers'}): "
                   f"{counts.get('blocking', 0)} reproduced finding(s): {len(fixes)} to fix, "
                   f"{len(adopted) - len(fixes)} weak check(s) strengthened, {len(followups)} follow-up(s), "
                   f"{len(rejected)} rejected; {counts.get('dropped', 0)} dropped by the harness"
                   + (f"; {len(not_run)} the harness could not run ("
                      + "; ".join(f"{u.get('id')}: {str(u.get('why') or '')[:120]}" for u in not_run) + ")" if not_run else "")
                   + (f"; {len(_list(gate.get('timedOut')))} verifier(s) gave no answer" if _list(gate.get("timedOut")) else "")
                   + (". Over the ceiling: the accepted defects are not fixed in this run" if fixes and over else "."))
        if followups:
            summary += "\nFollow-ups:\n" + "\n".join(f"- {x['requirement']}: expected {x['expected']}; observed "
                                                     f"{x['observed']}" for x in followups[:20])
        assessment = "\n\n".join(x for x in (str(i.get("assessment") or "").strip(), summary,
                                              str(rule.get("assessment") or "").strip()) if x)
        verification = {"focuses": _list(_mapping(i.get("fork")).get("focuses")), "counts": counts,
                        "automatic": automatic,
                        "fixed": fixes, "adoptedChecks": adopted, "followUps": followups, "rejected": rejected,
                        "unresolved": [{k: f.get(k) for k in ("id", "requirement", "why")} for f in not_run],
                        "notes": _list(gate.get("notes")), "dropped": _list(gate.get("dropped")),
                        "timedOut": _list(gate.get("timedOut"))}
        if run:
            bb.post_fact(run, "harness", "swarm_gate_rulings", verification)
        return ok(task, {"reopen": reopen, "delivered": delivered and not (fixes and over),
                         "items": verify_mod.repair_items(_list(rule.get("items")), fix_items)
                         if reopen else [], "assessment": assessment,
                         "verification": verification, "followUps": followups},
                  [f"[swarm_gate_apply] {summary.splitlines()[0]}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_gate_apply", e)


def phase_times(tasks: list[dict]) -> list[dict]:
    """The run's critical path, phase by phase: wall minutes and the member it waited on (the slowest of the phase's
    parallel agents). Speed is a number per run, not an impression."""
    def base(t):
        return re.sub(r"__\d+$", "", t.get("referenceTaskName") or "")
    def span(ts):
        ts = [t for t in ts if t.get("startTime") and t.get("endTime")]
        return ((max(t["endTime"] for t in ts) - min(t["startTime"] for t in ts)) / 60000) if ts else 0.0
    def slowest(ts):
        ts = [t for t in ts if t.get("startTime") and t.get("endTime")]
        if not ts:
            return "", 0.0
        t = max(ts, key=lambda t: t["endTime"] - t["startTime"])
        return base(t), (t["endTime"] - t["startTime"]) / 60000
    groups = [("split", lambda b: b == "kickoff", None),
              ("repository reads", lambda b: b.startswith("inspect_"), lambda b: b.startswith("inspect_")),
              ("design", lambda b: b.startswith("item_design-") or b in ("design_dispatch", "designs", "designs_join"),
               lambda b: b.startswith("item_design-") and not b.startswith("item_design-gap-")),
              ("review", lambda b: b == "design_review", None),
              ("gaps", lambda b: b.startswith("item_design-gap-") or b in ("gap_dispatch", "gaps", "gaps_join"),
               lambda b: b.startswith("item_design-gap-")),
              ("plan", lambda b: b == "plan", None),
              ("spec gate", lambda b: b == "formal", None),
              ("check authors", lambda b: b.startswith("author") or b == "authoring", lambda b: b.startswith("author_")),
              ("verification", lambda b: b in ("verify_fork", "verifiers", "verifiers_join", "gate_plan", "reproductions",
                                               "reproductions_join", "gate", "rule", "gate_apply")
               or b.startswith("verify_"), lambda b: b.startswith("verify_") and b != "verify_fork")]
    out = []
    for name, member, worker in groups:
        ts = [t for t in tasks if member(base(t))]
        if ts:
            who, mins = slowest([t for t in ts if worker(base(t))]) if worker else ("", 0.0)
            out.append({"phase": name, "minutes": round(span(ts), 1), "waitedOn": who, "waitedOnMinutes": round(mins, 1)})
    rounds = sorted({int(m.group(1)) for t in tasks for m in [re.search(r"__(\d+)$", t.get("referenceTaskName") or "")]
                     if m and base(t) in ("dispatch", "decide")})
    for n in rounds:
        ts = [t for t in tasks if (t.get("referenceTaskName") or "").endswith(f"__{n}")
              and base(t) in ("dispatch", "work", "work_join", "fold", "measure", "evaluate", "remeasure", "decide")]
        items = [t for t in tasks if base(t).startswith("item_") and base(t).endswith(f"_r{n}")]
        who, mins = slowest(items)
        out.append({"phase": f"round {n}", "minutes": round(span(ts), 1), "waitedOn": who, "waitedOnMinutes": round(mins, 1)})
    return out


def _run_tasks(run: str) -> list[dict]:
    import os as _os
    import urllib.request
    server = _os.environ.get("CONDUCTOR_SERVER_URL", "http://localhost:8080/api").rstrip("/")
    with urllib.request.urlopen(f"{server}/workflow/{run}?includeTasks=true", timeout=None) as r:
        tasks = json.load(r).get("tasks") or []
    # A build round's items run inside its compiled graph (``graph_r<n>``): their tasks are the round's too.
    for g in [t for t in tasks if str(t.get("referenceTaskName") or "").startswith(("graph_r", "design_graph_r", "gap_graph_r"))
              and t.get("subWorkflowId")]:
        with urllib.request.urlopen(f"{server}/workflow/{g['subWorkflowId']}?includeTasks=true", timeout=None) as r:
            tasks += json.load(r).get("tasks") or []
    return tasks


@worker_task(task_definition_name="swarm_finish")
def swarm_finish(task):
    """Bring the swarm's branch back into the user's repository."""
    i = task.input_data or {}
    try:
        repo, work, branch = str(i["repoPath"]), str(i["workdir"]), str(i["branch"])
        delivered = str(i.get("delivered")).strip().lower() == "true"
        reason = ""
        passed, requested = [], []
        if not delivered and i.get("contract"):
            from common import measure_plan
            rows = measure_plan.last_measurement(work).get("results") or []
            blocked = [verification.describe(r) for r in rows if verification.blocked(r)]
            reason = " | ".join(blocked[:4]) or "Local work or verification incomplete"
        if delivered:
            from common import auth_gateway, measure_plan
            from swarm import verify as verify_mod
            # Only builds own a measurement. Product, QA and deploy have independent verdicts.
            if i.get("contract"):
                last = measure_plan.last_measurement(work)
                tree = git.git(work, "rev-parse", f"{branch}^{{tree}}").stdout.strip()
                requested, passed, reason = verify_mod.evidence(
                    work, task.workflow_instance_id, last.get("results") or [],
                    i.get("plannedChecks"), i["contract"].get("requiredChecks"))
                if last.get("tree") != tree:
                    passed, reason = [], "The delivery tree has no matching measurement"
                delivered = not reason
            issues = auth_gateway.problems(work, str(i.get("runId") or task.workflow_instance_id))
            if issues:
                raise ValueError("Managed sign-in changed before delivery. " + " ".join(issues))
        git.git(repo, "fetch", "--quiet", work, f"+{branch}:{branch}")
        head = git.git(repo, "rev-parse", branch).stdout.strip()
        if delivered and i.get("contract") and git.git(repo, "rev-parse", f"{head}^{{tree}}").stdout.strip() != tree:
            delivered, reason = False, "Branch moved during handoff"
        # The same handoff record every branch-owning workflow reports: the console shows the branch,
        # offers merge and pull request, and continues from it.
        handoff = {"sourceRepoPath": repo, "repoPath": repo, "branch": branch, "commit": head,
                   "originalBranch": str(i.get("originalBranch") or ""), "originalHead": str(i.get("originalHead") or "")}
        from common import test_budget
        tests = test_budget.summary(test_budget.runs(work))
        try:
            phases = phase_times(_run_tasks(str(task.workflow_instance_id or "")))
        except Exception:  # noqa: BLE001 - timing is a report, never a failed finish
            phases = []
        # The checks that failed once and passed when run again: a pass, but a lead for the next QA run.
        flaky: dict[str, dict] = {}
        try:
            from common import blackboard as bb
            for f in bb.read_facts(str(task.workflow_instance_id or ""), kind=INTERMITTENT_KIND):
                for c in _list(_mapping(f.get("data")).get("checks")):
                    flaky[str(_mapping(c).get("id"))] = _mapping(c)
        except Exception:  # noqa: BLE001 - a report, never a failed finish
            pass
        return ok(task, {"branch": branch, "head": head, "delivered": delivered, "testTime": tests, "phases": phases,
                         "reason": reason, "passedChecks": sorted(set(passed)), "requiredChecks": requested,
                         "verdict": ("LOCAL_VERIFIED" if i.get("contract") else "DELIVERED") if delivered else "INCOMPLETE",
                         "sourceHandoff": handoff,
                         "intermittent": list(flaky.values())},
                  [f"[swarm_finish] {branch} is in {repo} ({'verified' if delivered else 'incomplete'})"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_finish", e)
