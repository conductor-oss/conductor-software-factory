"""Who does what in a swarm, enforced by the harness rather than asked of the agents.

One lead architect keeps every decision that needs one mind: the parts and the seams between them
(``design/architecture.md``, ``.cc/design.md``), the spec, the checks, the review, delivery. It may hand
the writing of a deep part's design to a ``kind: "design"`` item; that part's build items depend on it
and start the moment it is accepted. These rules keep a team of designers from turning into a
committee and many writers from editing the same thing:

* a design item exists only for a part at least two build items build on, and owns its own document
  (``design/<part>.md``) and the paths it is given in ``owns``, never the lead's files;
* the number of designers is capped (``architects``: the lead plus at most N-1 designers);
* the lead's files are snapshotted when a round starts and anything an item changed in them is put back
  when the round's work ends (the agents share ONE tree, so who wrote a file cannot be told from git; what
  must not change can be). The lead grants an item one of its files by listing it in that item's ``owns``.
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil

# The lead's files: the seams, the spec, the checks, its rulings on verification findings (one list, in
# common/permissions.py, which also answers an agent's request for a decision about one of them).
from common.permissions import LEAD_FILES as PROTECTED  # noqa: E402
# Where a round's copy of the lead's files is kept: in the tree's git directory, outside the working tree. Kept in the
# tree (`.cc-cache/protected`), a copy of a check was collected by the check's own runner: `vitest run
# .cc/checks/x.test.tsx` filters by substring and matched `.cc-cache/protected/r1/files/.cc/checks/x.test.tsx` too, whose
# relative imports cannot resolve from there, so the check was red with its own test passing (run 6941769e, 2026-12-12,
# reproduced 2026-12-21). Test runners skip the git directory (vitest's default exclude, jest, pytest, go).
SNAPSHOTS = "cc-protected"
_IN_TREE = os.path.join(".cc-cache", "protected")  # where a run in flight across the move wrote its rounds


def _snapshots(work: str) -> str:
    from common import git
    git_dir = git.git(work, "rev-parse", "--absolute-git-dir", check=False).stdout.strip()
    return os.path.join(git_dir, SNAPSHOTS) if git_dir else os.path.join(work, _IN_TREE)


def _round_folder(work: str, rnd: int) -> str:
    """Round ``rnd``'s copy: where it is kept, or where a run in flight across the move wrote it."""
    kept, before = os.path.join(_snapshots(work), f"r{rnd}"), os.path.join(work, _IN_TREE, f"r{rnd}")
    if not os.path.isfile(os.path.join(kept, "manifest.json")) and os.path.isfile(os.path.join(before, "manifest.json")):
        return before
    return kept
DESIGN_KIND = "design"
MAX_DESIGNERS = 6
MAX_DESIGN_REWORKS = 2
# Architects of subsystems (and gap-fillers) run on the code role's second rung, a strong but fast model (Sonnet at
# high effort; Codex terra at high), not the lead's: six Opus architects spent 7-18 min and $1.6-$4.5 each writing
# documents (run 8da53b05). A rework climbs one rung (Opus).
DESIGNER_ROLE, DESIGNER_RUNG = "code", 1  # a design its review rejects goes back to its architect at most this many times
MIN_DEPENDENTS = 2

# Every role reads the same order when two sources disagree.
PRECEDENCE = ("WHEN SOURCES DISAGREE, the higher one wins: (1) the current request and applicable product requirements "
              "as amended by the person; (2) the generated spec; (3) the seams in "
              "`.cc/design.md` (THE CONTRACT THE CHECKS USE); (4) `design/architecture.md`; (5) the part's own design "
              "document; (6) the item's brief; (7) notes and lessons on the board. Never resolve a disagreement by "
              "changing a higher source yourself: only the lead architect changes the seams, the spec and the checks; "
              "post the conflict with `board decide` and build to the higher source meanwhile.")


def _int_or_auto(value, default: str = "auto"):
    text = str(value if value is not None else "").strip().lower()
    if text in ("", "auto"):
        return default
    try:
        return max(int(float(text)), 0)
    except ValueError as e:
        raise ValueError(f"expected auto or a number, got {value!r}") from e


def architects_mode(value) -> str | int:
    """``auto`` (the lead decides, at most ``MAX_DESIGNERS`` designers) or N architects in all: the lead
    and at most N-1 designers (1 = the lead alone, today's behaviour)."""
    mode = _int_or_auto(value)
    return mode if mode == "auto" else max(mode, 1)


def designer_cap(mode) -> int:
    return MAX_DESIGNERS if mode == "auto" else min(max(int(mode) - 1, 0), MAX_DESIGNERS)


def planning_route(mode, design: str, resume: str, *, established: bool) -> str:
    if designer_cap(mode) == 0 or design == "none" or resume == "plan":
        return "solo"
    return "solo" if established and mode == "auto" and design == "auto" else "team"


def is_design(item: dict) -> bool:
    return str((item or {}).get("kind") or "").strip().lower() == DESIGN_KIND


# How much process a build gets is read from what its lead's plan declares, once, and every later stage reads that.
# Before, each stage ran whatever the plan: a Go hello world ran six sessions (a check author's 70-line script, the
# item's review, then the lead's review of the same seven lines; run 2bdcadb4), and a static React gallery ran 84
# (four architects, 13 check authors, 19 item reviews; run 6941769e).
DIRECT, STANDARD, SYSTEM = "direct", "standard", "system"
SIZE_KIND = "size"
# An item's first attempt is reviewed by the lead, not by a session of its own: in 205 item runs on this host the
# item's own review accepted all 110 attempts it judged (2 made small fixes), and every rework came from the harness or
# the lead (2026-12-19). It cost ~33 s on each item's path and 45% of a hello world's one item (run 9928d456). A design
# is read by the lead's design review, after the harness's lint of the part; a build item by the round's review, after
# the measurement. A second attempt exists because the first was not accepted, and keeps its reviewer; so does any
# attempt of a run whose review role must apply a skill (common/skills.py `for_role`), which only that session does.
LEAD_REVIEWS = ("NOT REVIEWED in its own loop: the lead architect's {review} is its review. Read what it changed.")


def size(plan: dict, *, spec_kind: str = "", focuses: list | None = None, designed: bool = False) -> dict:
    """``{"size", "why"}`` of a build, from its plan: ``system`` when the lead found something to design, specify or
    verify (a team of architects, a spec, design documents, or verifiers), else
    ``direct`` for one build item and ``standard`` for several. ``spec_kind`` and ``focuses`` are the run's own when a
    person set them (`specs`, `verifiers`): that is how a person asks for more; ``designed`` says the run's kickoff
    formed a design team (its designers are not items of the plan). A `core` item says nothing of size: a
    compiled language's first file is one, and both Go hello worlds (runs 2bdcadb4, 9928d456) marked their only item
    so. Nothing is asked of the lead for it: a size declared beside dials that contradict it would be one more thing
    to send a plan back for."""
    plan = plan if isinstance(plan, dict) else {}
    items = [x for x in plan.get("items") or [] if isinstance(x, dict)]
    build = [x for x in items if not is_design(x)]
    kind = str(spec_kind or (plan.get("spec") or {}).get("kind") or "none").strip().lower()
    why = [text for found, text in (
        (designed or len(build) != len(items), "architects design its parts"),
        (kind not in ("", "none"), f"it has a spec ({kind})"),
        (bool((plan.get("design") or {}).get("docs")), "it has design documents"),
        (bool((plan.get("verification") or {}).get("focuses") if focuses is None else focuses), "verifiers look at it")) if found]
    if why:
        return {"size": SYSTEM, "why": "; ".join(why), "items": len(build)}
    nothing = "nothing to design, specify or verify"
    built = str(plan.get("built") or "").strip()
    if built and not build:
        # The lead built a direct request itself while planning: one session, where a plan, an implementer and the
        # lead's review took three (the two after the plan: 25 s of a cloud Go hello world's 76, run 45126f77; 183 s of
        # 308 on a local Ollama model, d096072f). Its round 1 has no items, and its checks passing deliver it (``swarm_round``, ``review``).
        return {"size": DIRECT, "why": f"the lead built it while planning; {nothing}", "items": 0, "built": built}
    if len(build) <= 1:
        return {"size": DIRECT, "why": f"one item, {nothing}", "items": len(build)}
    return {"size": STANDARD, "why": f"{len(build)} items, {nothing}", "items": len(build)}


def recorded_size(run: str) -> dict:
    """The size this run's planning recorded ({} when it planned nothing: a run resumed at its build has none, and
    runs under the full rules)."""
    from common import blackboard as bb
    facts = bb.read_facts(run, kind=SIZE_KIND) if run else []
    return dict((facts[-1].get("data") or {})) if facts else {}


def lead_reviews(item: dict, required_review_skills: list | None = None) -> bool:
    """Whether this attempt of a build's item (a part's design or a build item) is the lead's to review, not a session
    of its own: its first attempt, unless the run's review role must apply a skill. QA charters and product lenses keep their own reviewers."""
    item = item or {}
    return (int(item.get("attempt") or 1) == 1 and not required_review_skills
            and str(item.get("flow") or "") in ("", "build"))


def lead_reviews_note(item: dict) -> str:
    return LEAD_REVIEWS.format(review="design review" if is_design(item) else "round review")


def owns(item: dict) -> list[str]:
    out = []
    for p in (item or {}).get("owns") or []:
        norm = os.path.normpath(str(p).strip()).replace(os.sep, "/")
        if norm and norm not in (".", "..") and not norm.startswith("../") and not os.path.isabs(norm):
            out.append(norm)
    return out


def is_protected(path: str) -> bool:
    p = path.replace(os.sep, "/")
    return any(p == root or p.startswith(root + "/") for root in PROTECTED)


def _covered(path: str, grants: list[str]) -> bool:
    return any(path == g or path.startswith(g.rstrip("/") + "/") for g in grants)


def team_guide(mode) -> str:
    """What the plan prompt says about delegating design, for this run's ``architects``."""
    cap = designer_cap(mode)
    if cap == 0:
        return ("This run has one architect, you: write every design document yourself; return no item of kind "
                "\"design\".")
    return (f"A system of several deep parts is designed by a TEAM of architects, you leading at most {cap} "
            "designer(s); a small change, or a system whose parts are all shallow, you design alone. A deep part is one "
            "whose inside needs real design work before anyone can build it (an interpreter, a storage engine, a "
            "protocol, a query planner, a UI with many flows): hand each such part to a designer, an item of kind "
            "\"design\". Decide the parts and the seams between them yourself first, in "
            "`design/architecture.md` and `.cc/design.md` (as text: interfaces, signatures, data shapes, formats): "
            "everything two parts must agree on is yours and is fixed before anyone starts. Then stop at the seams: "
            "do not work out the inside of a part you delegate. A design item writes its part's document "
            "`design/<part>.md` (list it in the item's `owns`; a designer writes no code either); "
            f"it exists only for a part that at least {MIN_DEPENDENTS} build items build on (each lists the design "
            "item in `dependsOn` and starts the moment it is accepted). The design team works the moment your plan "
            "is accepted, every designer at once and beside the check authors, before any build item starts. A small or shallow part needs no designer: "
            "cover it in `architecture.md`. Never delegate the spec, the checks or the seams. Brief build items "
            "briefly: point to their part's document instead of retelling it.")


def kickoff_guide(mode) -> str:
    """What the lead's kickoff is told about forming the design team, for this run's ``architects``."""
    cap = designer_cap(mode)
    # The size rule, as the product team has had since run 991c9811. A static React gallery was split among four
    # architects for its foundation, its content files and its two pages, and ran 84 sessions (run 6941769e); a todo
    # app on the React template was split among architects too (run 20770cc4).
    return ("SIZE THE WORK TO THE REQUEST. Most requests need no team: return `team` false and no parts, and you plan "
            "it alone next. That is so for a small thing (a hello world, one utility, a fix, a follow-up on code that "
            "already exists), and equally for an app whose parts are each of a known shape, however many there are: "
            "the pages and components of a site or a front end, the resources of a CRUD API, the layers a starter "
            "template already lays out. A list, a form, a filter, a detail page, a data file and its loader have "
            "nothing to design inside them: the template or the existing code is their architecture, and you settle "
            "what they share in a few lines when you plan. "
            f"A team is for a SYSTEM: split it into the parts that need design work, at most {cap}, one architect "
            "each. A part needs design work when someone must decide how its inside works before anyone can build it "
            "(a workflow decider, a storage engine, a wire protocol, a scheduler, a query planner), or when several "
            "parts must agree on a seam that does not exist yet. Design effort is for what is NEW: a system that "
            "exists and works is read, not designed again." if cap else
            "This run has one architect, you: return `team` false and no parts.")


def design_items(kickoff: dict, mode, *, spec_kind: str = "none") -> list[dict]:
    """One design item per part of the kickoff (none without a team), each owning its part's document and, with
    an OpenSpec spec, its part's capability spec (the architects write the spec of their parts in parallel)."""
    if not kickoff.get("team"):
        return []
    out, seen = [], set()
    for part in (kickoff.get("parts") or [])[:designer_cap(mode)]:
        if not isinstance(part, dict):
            continue
        slug = "".join(c if c.isalnum() else "-" for c in str(part.get("id") or "").lower()).strip("-")[:40]
        if not slug or slug in seen:
            continue
        seen.add(slug)
        if slug == SPEC_PART:
            continue  # the TLA+ model is the harness's own subsystem (spec_item), never a split part
        owned = [f"design/{slug}.md"] + ([f".cc/openspec/specs/{slug}"] if spec_kind == "openspec" else [])
        out.append({"id": f"design-{slug}", "title": f"Design: {part.get('title') or slug}",
                    "brief": str(part.get("brief") or "") + (f"\nOwns: {part.get('owns')}" if part.get("owns") else ""),
                    "area": str(part.get("owns") or ""), "kind": DESIGN_KIND, "rung": DESIGNER_RUNG,
                    "dependsOn": [], "owns": owned, "spec": spec_kind})
    if out and spec_kind == "tla":
        out.append(spec_item())
    return out


SPEC_PART = "spec"


def spec_item() -> dict:
    """A team run's TLA+ model is one subsystem of its own, written during design against the seams and proven by
    TLC the moment it is done; never the lead's quick review (run b74d3da7's review had 12 turns at low effort)."""
    return {"id": f"design-{SPEC_PART}", "title": "Design: the run's TLA+ model",
            "brief": "Write the TLA+ model of the system's semantic core, against the SEAMS in `design/architecture.md`.",
            "area": "the TLA+ model in .cc/spec/", "kind": DESIGN_KIND, "rung": DESIGNER_RUNG + 1, "dependsOn": [],
            "owns": [".cc/spec"], "spec": "tla"}


def is_spec_item(item: dict) -> bool:
    return str(item.get("id") or "") == f"design-{SPEC_PART}"


def _part(item: dict) -> str:
    return str(item.get("id") or "").removeprefix("design-")


def spec_task(item: dict) -> str:
    """What a part's architect writes of the run's spec; the harness checks it when the architect finishes."""
    kind = str(item.get("spec") or "")
    if is_spec_item(item):
        from swarm import spec as spec_mod
        return ("THE SPEC (TLA+) IS YOUR SUBSYSTEM. " + spec_mod.TLA_GUIDE
                + " Model the seams in `design/architecture.md`; do not design any subsystem's inside.")
    if kind != "openspec":
        return "THE SPEC: none to write for your subsystem" + (
            " (the run's TLA+ model has its own architect)." if kind == "tla" else ".")
    cap = next((p for p in owns(item) if p.startswith(".cc/openspec/specs/")), "")
    part = _part(item)
    return (f"THE SPEC (OpenSpec): write your subsystem's capability in `{cap}/spec.md`: a `## Purpose`, then "
            "`## Requirements` with `### Requirement: <name>` (\"The system SHALL ...\") and under each at least one "
            f"`#### Scenario: {part}: <name>` with a WHEN and a THEN bullet, stating what a user observes, in EXACTLY this "
            f"form (bold keywords, one bullet each; plain `WHEN`/`THEN` is rejected):\n\n"
            f"### Requirement: <name>\nThe system SHALL <behaviour>.\n\n#### Scenario: {part}: <name>\n"
            f"- **WHEN** <what the user does>\n- **THEN** <what the user observes>\n\nEVERY "
            f"scenario name starts with `{part}: ` and is unique in your file; every scenario is proven by one of YOUR "
            "proposed checks (its name in that check's `covers`), and every `covers` names one of your scenarios. The "
            "harness checks all of this the moment you finish and sends any problem back to you.")


def lint_part(work: str, item: dict, report: dict) -> list[str]:
    """Is this architect's own spec sound, and covered by its own proposed checks? Checked when the architect
    finishes, so a spec defect goes back to its author during design, never to the plan (run b74d3da7: two
    capabilities named the same scenario and the gate after the plan sent it to the lead)."""
    kind = str(item.get("spec") or "")
    if is_spec_item(item):
        from common import formal
        proof = formal.prove(work)
        return [] if proof.get("ok") else [f"the TLA+ model is not proven: {proof.get('summary')}. {proof.get('feedback') or ''}".strip()]
    if kind != "openspec":
        return []
    import os
    from common import openspec_spec
    part = _part(item)
    rel = os.path.join(openspec_spec.SPECS, part, "spec.md")
    try:
        with open(os.path.join(work, rel), encoding="utf-8") as fh:
            reqs, problems = openspec_spec.parse(fh.read(), part)
    except OSError:
        return [f"your capability `{rel}` is missing: write it"]
    names = [s["name"] for r in reqs for s in r["scenarios"]]
    keys = [openspec_spec.key(n) for n in names]
    problems += [f"scenario '{n}' does not start with `{part}: `" for n in names
                 if not openspec_spec.key(n).startswith(f"{part.lower()}:")]
    problems += [f"scenario '{n}' appears more than once in your capability" for n, k in zip(names, keys)
                 if keys.count(k) > 1]
    covered: set = set()
    for c in report.get("proposedChecks") or []:
        for n in (c or {}).get("covers") or []:
            k = openspec_spec.key(n)
            covered.add(k)
            if k not in keys:
                problems.append(f"your check '{(c or {}).get('id')}' covers '{n}', which is not one of your scenarios")
    problems += [f"no check of yours proves scenario '{n}'" for n, k in zip(names, keys) if k not in covered]
    return sorted(set(problems))


def team_roster(round_items: list[dict], me: dict) -> str:
    """What the other subsystems own, so an architect stays out of them (it does not coordinate with them)."""
    peers = [x for x in round_items if is_design(x) and x.get("id") != me.get("id")]
    if not peers:
        return "Yours is the only subsystem being designed."
    return ("NOT YOURS (each belongs to another architect; stay out of it):\n" + "\n".join(
        f"- {x.get('id')}: {x.get('title')}: {x.get('area') or x.get('brief')}" for x in peers))


def design_problems(plan: dict, mode) -> list[str]:
    """What is wrong with the plan's design items, in words the lead acts on (``[]`` when nothing)."""
    items = [i for i in (plan.get("items") or []) if isinstance(i, dict)]
    design = [i for i in items if is_design(i)]
    if not design:
        return []
    cap = designer_cap(mode)
    problems = []
    if cap == 0:
        return ["This run has one architect: write the part designs yourself and return no item of kind \"design\" ("
                + ", ".join(str(i.get("id")) for i in design) + ")."]
    if len(design) > cap:
        problems.append(f"{len(design)} design items; this run allows at most {cap}. Merge parts or cover the "
                        "shallow ones in `design/architecture.md`.")
    for d in design:
        did = str(d.get("id") or "").strip()
        mine = owns(d)
        docs = [p for p in mine if p.startswith("design/") and p.endswith(".md")]
        dependents = [i for i in items if did and did in [str(x).strip() for x in i.get("dependsOn") or []]]
        if not docs:
            problems.append(f"Design item `{did}` must list its document `design/<part>.md` in `owns`.")
        code = [p for p in mine if not p.startswith("design/")]
        if code:
            problems.append(f"Design item `{did}` lists code in `owns` ({', '.join(code)}): a designer writes its "
                            "part's design document only; the build items write the code.")
        lead = [p for p in mine if is_protected(p)]
        if lead:
            problems.append(f"Design item `{did}` lists your own files in `owns` ({', '.join(lead)}): the seams, the "
                            "spec and the checks stay yours.")
        if len(dependents) < MIN_DEPENDENTS:
            problems.append(f"Design item `{did}` has {len(dependents)} build item(s) depending on it; a designer "
                            f"is worth it only for a part at least {MIN_DEPENDENTS} build on. Cover it in "
                            "`design/architecture.md` instead.")
        if any(is_design(i) for i in dependents):
            problems.append(f"Design item `{did}` has another design item depending on it: designs of different "
                            "parts depend on the seams you fixed, never on each other.")
    return problems


PLANNING_ROOTS = ("design/", ".cc/")


def non_planning_changes(work: str) -> list[str]:
    """Files the planning session changed outside `design/` and `.cc/`: planning is not coding. A subproject's own
    `.cc/` is the lead's too: run 12256530's lead wrote its check scenarios in `blockweald-game/.cc/scenarios/`, where
    the game's vite-node resolves them, and this put all nine back; nine checks were red with "Cannot find module" and
    a second round of seven items wrote them again."""
    from common import git
    out = []
    for line in git.git(work, "status", "--porcelain", "-uall", check=False).stdout.splitlines():
        path = line[3:].split(" -> ")[-1].strip().strip('"')
        if path and not path.startswith(PLANNING_ROOTS) and not path.startswith((".cc-cache/", ".conductor-code/")) \
                and "/.cc/" not in "/" + path:
            out.append(path)
    return sorted(out)


MAX_CHAIN = 2  # items in a dependency chain: one item may wait for one other, never a queue


def chain_problems(items: list[dict]) -> list[str]:
    """A round lasts as long as its longest chain: three items waiting one behind another kept run b74d3da7's
    round open for its slowest item plus two more. Any chain of more than ``MAX_CHAIN`` items is a plan problem."""
    by_id = {str(i.get("id")): i for i in items if isinstance(i, dict)}
    memo: dict = {}

    def longest(iid: str, seen: frozenset) -> list[str]:
        if iid in memo:
            return memo[iid]
        best: list[str] = []
        for d in by_id.get(iid, {}).get("dependsOn") or []:
            d = str(d)
            # The core item (the module file and shared types every item compiles against) is not part of a chain:
            # it is small, goes first, and the harness makes every build item wait for it.
            if d in by_id and d not in seen and by_id[d].get("core") is not True:
                path = longest(d, seen | {d})
                if len(path) > len(best):
                    best = path
        memo[iid] = best + [iid]
        return memo[iid]
    out = []
    for iid in by_id:
        path = longest(iid, frozenset({iid}))
        if len(path) > MAX_CHAIN and not any(path[-1] in p and path != p for p in out):
            out.append(" -> ".join(path))
    return [f"items wait in a chain of {len(c.split(' -> '))}: {c}. A round lasts as long as its longest chain: let "
            "each item build against the interfaces in the design instead of waiting, or merge items, so no chain "
            f"has more than {MAX_CHAIN}." for c in sorted(set(out), key=len, reverse=True)[:5]]


def core_problems(items: list[dict], compiled: list[str]) -> list[str]:
    """A new project in a compiled language needs exactly one ``core`` item (the module file and the shared core
    types), or every item starts with nothing to compile against (run 8b40c25c: 9 of 42 items reported unfinished
    for want of go.mod and internal/core; run 2678a14f's lead was told and did not mark one). A plan of one build
    item needs none: that item is the whole program and nothing waits for it. Two hello worlds, in Go and in Rust, had
    their one-item plans sent back for the mark, a second planning session each (runs d096072f, 5b0bb07c)."""
    if not compiled:
        return []
    builds = [i for i in items if isinstance(i, dict) and not is_design(i)]
    cores = [str(i.get("id")) for i in builds if i.get("core") is True]
    if len(cores) == 1 or len(builds) <= 1:
        return []
    if cores:
        return [f"the plan marks {len(cores)} items `core: true` ({', '.join(cores)}); mark exactly one: the item that "
                "writes the module file and the shared core types"]
    return [f"this is a new {'/'.join(compiled)} project and no item is marked `core: true`: nothing compiles until the "
            "module file and the shared core types exist. Mark ONE small item `core: true` (kind `core`) that writes only "
            "those, as `.cc/design.md` gives them; the harness makes every other build item wait for it, and that wait "
            "is not a chain."]


CHECKS_ROOT = ".cc/checks"


def outside_owns(item: dict, files: list[str], work: str = "") -> list[str]:
    """The files a design item reported that it does not own. A path reported absolute, inside the tree, is the
    tree's relative path: an architect that reported its own spec by its full path was rejected for writing outside
    what it owns (run 09a229e8)."""
    mine = [*owns(item), CHECKS_ROOT]   # an architect writes the checks it proposes (swarm_design.md)
    root = os.path.realpath(work) if work else ""

    def rel(f: str) -> str:
        f = str(f).strip()
        if root and os.path.isabs(f):
            full = os.path.realpath(f)
            if full == root or full.startswith(root + os.sep):
                f = os.path.relpath(full, root)
        return os.path.normpath(f).replace(os.sep, "/")
    paths = {rel(f) for f in files or [] if str(f).strip()}
    return sorted(p for p in paths if not _covered(p, mine))


def _files_under(work: str, rel: str) -> list[str]:
    path = os.path.join(work, rel)
    if os.path.isfile(path):
        return [rel]
    out = []
    for base, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in ("node_modules", "__pycache__"))
        out += [os.path.relpath(os.path.join(base, f), work).replace(os.sep, "/") for f in sorted(files)]
    return out


def _protected_files(work: str) -> list[str]:
    out: list[str] = []
    for root in PROTECTED:
        out += _files_under(work, root)
    return sorted(set(out))


def _sha(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def snapshot(work: str, rnd: int) -> dict:
    """Copy the lead's files as they are when round ``rnd`` starts; returns ``{path: sha}``."""
    folder = os.path.join(_snapshots(work), f"r{rnd}")
    shutil.rmtree(folder, ignore_errors=True)
    manifest = {}
    for rel in _protected_files(work):
        src = os.path.join(work, rel)
        dst = os.path.join(folder, "files", rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        manifest[rel] = _sha(src)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1, sort_keys=True)
    return manifest


def adopt(work: str, paths: list[str]) -> list[str]:
    """Make the lead's own change to its files part of the current round's snapshot, so the round's end keeps it
    instead of putting the old file back (the architect fixing a defective check mid-round). Returns what it took."""
    rounds = sorted({int(d[1:]) for base in (_snapshots(work), os.path.join(work, _IN_TREE)) if os.path.isdir(base)
                     for d in os.listdir(base) if d[1:].isdigit()})
    if not rounds:
        return []
    folder = _round_folder(work, rounds[-1])
    try:
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError):
        return []
    taken = []
    for rel in paths:
        src, dst = os.path.join(work, rel), os.path.join(folder, "files", rel)
        if os.path.isfile(src):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            manifest[rel] = _sha(src)
        else:
            manifest.pop(rel, None)
            if os.path.isfile(dst):
                os.remove(dst)
        taken.append(rel)
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1, sort_keys=True)
    return taken


def proposal_path(rnd: int) -> str:
    return f".cc-cache/lead-r{rnd}.patch"


def _save_proposal(work: str, rnd: int, folder: str, changes: list[dict]) -> None:
    """CodeGraph 11b95102 and a3024ef1 lost the adapter edit before the lead could review it.
    Compare only restored files against the start snapshot, which can differ from HEAD. Send
    the path through Conductor so even a large generated diff stays out of workflow inputs."""
    import subprocess
    import tempfile
    path = os.path.join(work, proposal_path(rnd))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for side, root in (("a", os.path.join(folder, "files")), ("b", work)):
            os.mkdir(os.path.join(tmp, side))
            for entry in changes:
                src = os.path.join(root, entry["path"])
                if os.path.isfile(src):
                    dst = os.path.join(tmp, side, entry["path"])
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst, follow_symlinks=False)
        patch = subprocess.run(["git", "diff", "--no-index", "--no-ext-diff", "--no-prefix", "--binary", "a", "b"],
                               cwd=tmp, capture_output=True)
        if patch.returncode not in (0, 1):
            raise RuntimeError(patch.stderr.decode(errors="replace"))
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), delete=False) as fh:
            fh.write(patch.stdout)
        os.replace(fh.name, path)


def restore(work: str, rnd: int, grants: list[str]) -> list[dict]:
    """Put the lead's files back as they were when round ``rnd`` started, except the paths granted to an
    item of the round (``owns``). Returns what was put back: ``[{path, action}]``, action ``restored``
    (changed or deleted) or ``removed`` (created). Nothing happens without a snapshot of the round."""
    folder = _round_folder(work, rnd)
    try:
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError):
        return []
    now = set(_protected_files(work))
    # 71bc8a9e: the lead assigned checks.json and asked for a fresh-server wrapper. Preserve
    # new scripts the authorized manifest invokes, without granting edits to existing checks.
    if ".cc/checks.json" in grants:
        from swarm import spec
        new_scripts = {p for p in now - manifest.keys() if p.startswith(CHECKS_ROOT + "/")}
        invoked = set()
        for check in spec.read_checks(work):
            for key in ("command", "fixCommand"):
                try:
                    invoked.update(shlex.split(str(check.get(key) or "")))
                except ValueError:
                    continue
        grants = [*grants, *(new_scripts & invoked)]
    out = []
    for rel in sorted(now | set(manifest)):
        if _covered(rel, grants):
            continue
        path = os.path.join(work, rel)
        if rel not in manifest:
            out.append({"path": rel, "action": "removed"})
        elif rel not in now or _sha(path) != manifest[rel]:
            out.append({"path": rel, "action": "restored"})
    if out:
        _save_proposal(work, rnd, folder, out)
    for entry in out:
        rel = entry["path"]
        path = os.path.join(work, rel)
        if entry["action"] == "removed":
            os.remove(path)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copy2(os.path.join(folder, "files", rel), path)
    return out


def tests_problems(plan: dict) -> list[str]:
    """Tests the person asked for are part of what the project gets: an item of kind ``tests`` writes them where
    the project keeps its tests, and an acceptance check marked ``projectTests`` runs them every round. The swarm's
    own checks live in ``.cc/`` and stay out of a pull request, so a request saying "include tests" was delivered
    with none of the project's own (run 569c30f2)."""
    want = plan.get("projectTests") if isinstance(plan.get("projectTests"), dict) else {}
    if want.get("wanted") is not True:
        return []
    builds = [i for i in plan.get("items") or [] if isinstance(i, dict) and not is_design(i)]
    if not builds:
        return []
    out = []
    if not str(want.get("where") or "").strip() or not str(want.get("command") or "").strip():
        out.append("`projectTests` asks for the project's tests but does not say where they go (`where`) and the "
                   "command that runs them (`command`)")
    if not any(str(i.get("kind") or "").strip().lower() == "tests" for i in builds):
        out.append("the person asked for tests and no item writes them: plan an item of kind `tests` (one per part for "
                   "a large system) that writes the project's own tests in " + (str(want.get("where") or "").strip()
                   or "the project's test location") + ", against the design's contract")
    if not any(isinstance(c, dict) and c.get("projectTests") is True for c in plan.get("checks") or []):
        out.append("the person asked for tests and no acceptance check runs them: add one check marked "
                   "`projectTests: true` whose script runs `" + (str(want.get("command") or "").strip()
                   or "the project's test command") + "` and fails while a test fails")
    return out

