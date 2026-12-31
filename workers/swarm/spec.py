"""What the swarm specifies before it builds, and how that is checked (docs/FORMAL_SPEC_DESIGN.md).

Two choices, each the person's or, by default, the architect's:

- ``specs``: ``auto`` (the architect decides per request), ``tla`` (a TLA+ state machine, model-checked,
  and the program replayed against every transition of it), ``openspec`` (requirements and scenarios,
  every scenario proven by an acceptance check) or ``none``.
- ``design``: ``auto`` (the architect writes design documents when the change needs them and skips them
  for a small fix), ``always`` or ``none``.

The spec is the coding factory's working material and lives in ``.cc/`` (``.cc/spec/`` for TLA+,
``.cc/openspec/`` for OpenSpec). The design documents are written for the people who own the code, and
live in ``design/``. A spec that a repository already has is the starting point of the next run: it is
revised, never silently replaced or dropped, and the program is checked against it every round.
"""
from __future__ import annotations

import json
import os
import re

from common import app_launch, formal, git, openspec_spec
from common.plan_effort import SPEC_CHOICE

SPEC_MODES = ("auto", "tla", "openspec", "none")
DESIGN_MODES = ("auto", "always", "none")
KINDS = ("tla", "openspec", "none")
NAMES = {"tla": "TLA+", "openspec": "OpenSpec", "none": "no"}
A = {"tla": "a TLA+", "openspec": "an OpenSpec"}
WHERE = {"tla": formal.SPEC_DIR + "/", "openspec": openspec_spec.SPECS + "/"}
CHECKS_FILE = os.path.join(".cc", "checks.json")


def spec_mode(v) -> str:
    m = str(v or "").strip().lower() or "auto"
    if m not in SPEC_MODES:
        raise ValueError(f"specs must be one of {', '.join(SPEC_MODES)}, not {v!r}")
    return m


def design_mode(v) -> str:
    m = str(v or "").strip().lower() or "auto"
    if m not in DESIGN_MODES:
        raise ValueError(f"design must be one of {', '.join(DESIGN_MODES)}, not {v!r}")
    return m


# ─────────────────────────────── what the repository already has ───────────────────────────────
def migrate_legacy(work: str) -> bool:
    """Runs before 2026-11-14 kept the TLA+ spec in ``design/spec/``; move it to ``.cc/spec/`` (a rename
    the first round commits) so there is one place to look."""
    old, new = os.path.join(work, formal.LEGACY_SPEC_DIR), os.path.join(work, formal.SPEC_DIR)
    if not os.path.isfile(os.path.join(old, "abstraction.json")) or os.path.exists(new):
        return False
    os.makedirs(os.path.dirname(new), exist_ok=True)
    git.git(work, "mv", formal.LEGACY_SPEC_DIR, formal.SPEC_DIR)
    return True


def existing_kind(work: str) -> str:
    if os.path.isfile(os.path.join(work, formal.SPEC_DIR, "abstraction.json")):
        return "tla"
    if openspec_spec.spec_files(work):
        return "openspec"
    return ""


def read_checks(work: str, *, indexed: bool = False) -> list[dict]:
    try:
        if indexed:
            data = json.loads(git.git(work, "show", f":{CHECKS_FILE}", check=False).stdout)
        else:
            with open(os.path.join(work, CHECKS_FILE), encoding="utf-8") as fh:
                data = json.load(fh)
    except (OSError, ValueError):
        return []
    checks = [c for c in data if isinstance(c, dict) and c.get("id") and c.get("command")
              and not app_launch.legacy_gate(c)] if isinstance(data, list) else []
    if not indexed:
        # An embedded revision may predate runner binding. Check execution,
        # acceptance and delivery must agree on the exact effective command.
        from common import app_templates
        for check in checks:
            check["command"] = app_templates.test_command(work, check)
    # R306 planned three times for the level of a reproduction adopted in R274.
    # Recognize the old writer's record, leaving unrelated unlabelled checks to the lead.
    for c in checks:
        if (not c.get("level") and c.get("file") and c.get("fixCommand") == c["command"]
                and " (found by verification: expected " in str(c.get("scenario") or "")):
            c["level"] = reproduction_level(work, c)
    return checks


# What a check tests. A build proves its code with unit and integration tests and one smoke check per platform (the
# app starts and shows its first screen); a full journey on a device or in a browser (`e2e`) is the QA team's. A
# build's checks once included nine-minute device UI suites that every round and every fix cycle re-ran (run R024).
LEVELS = ("unit", "integration", "smoke", "e2e")
MAX_SMOKE = 2  # one per platform


def level(c: dict) -> str:
    v = str(c.get("level") or "").strip().lower()
    return v if v in LEVELS else ""


def drives_a_device(work: str, c: dict) -> bool:
    """The check's script calls the device service (a simulator, an emulator, an Electron window). Until a lead gives
    it a level, such a check is taken for end-to-end: run R181's baseline ran the example app's unlabelled device
    journeys, ten minutes each, before its lead could label anything."""
    for part in str(c.get("command") or "").split():
        path = os.path.join(work, part)
        if part.startswith(".cc/") and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    if "bin/device" in fh.read():
                        return True
            except OSError:
                pass
    return False


def reproduction_level(work: str, check: dict) -> str:
    """A verifier exercises the integrated component. Device journeys still belong to QA."""
    return "e2e" if drives_a_device(work, check) else "integration"


# A check named for a journey, a load or performance test, an end-to-end flow or a screen comparison is the QA team's,
# whatever level its lead gave it. Run face0016's lead labelled eight journeys and a 10k load test "integration"; the
# build ran them, every red became a repair item, and five rounds went to making them pass (36 repair items, 34 of 46
# checks red, most for the environment: ports taken, a stack not up) while the product waited (2026-12-03).
QA_NAMED = re.compile(r"(?:^|[-_/.])(?:journeys?|j\d+|load|perf|performance|stress|soak|e2e|end-to-end|screens?|visual)"
                      r"(?=$|[-_/.:\d])", re.I)


def qa_named(c: dict) -> bool:
    return bool(QA_NAMED.search(str(c.get("id") or "")))


def build_runs(work: str, c: dict) -> bool:
    """Whether a build measurement runs this check: the build's own level only (unit, component integration, smoke).
    Not when it is end-to-end by its level, named for a journey, load, performance or screen test, or, with no level,
    because it drives a device."""
    if qa_named(c):
        return False
    v = level(c)
    if v == "e2e":
        return not screen_project(work)
    return True if v else not drives_a_device(work, c)


def screen_project(work: str) -> bool:
    """Whether the run's project has a screen: a device or a browser to drive (common/stacks.py ``has_screen``, from
    the packs the plan declared and the tree shows). Only there is an end-to-end check a journey, which is QA's. In a
    command-line tool, a library or a service, a check its lead labels "e2e" runs the built program on inputs: that
    is the build's own component integration test. Run R147 (a language toolchain in Go, no screen) planned 43
    checks, 35 of them labelled e2e: its plan was sent back for them twice, an author wrote each of the 35, and the
    build would have measured 8 checks and never run the compiler on a program (2026-12-03)."""
    from common import stacks
    try:
        return stacks.has_screen(stacks.chosen(work) or stacks.detect(work))
    except Exception:  # noqa: BLE001 - a tree the harness cannot read keeps the stricter reading
        return True


def retains_check(previous: dict, proposed: dict) -> bool:
    return bool(previous and previous.get("command") == proposed.get("command") and all(
        set(map(str, proposed.get(field) or [])) <= set(map(str, previous.get(field) or []))
        for field in ("covers", "journeys")))


def merge_checks(existing: list[dict], plan: dict) -> list[dict]:
    """The run's checks: the repository's existing ones (they keep proving what earlier runs built), minus
    those the architect retires, with the plan's new or changed ones (by id) on top. An existing check takes the level
    the plan gives it in `checkLevels`, else keeps its own."""
    retired = {str(x) for x in plan.get("retireChecks") or []}
    planned = [c for c in plan.get("checks") or [] if isinstance(c, dict) and c.get("id") and c.get("command")]
    ids = {str(c["id"]) for c in planned}
    given = {str(x.get("id")): str(x.get("level") or "") for x in plan.get("checkLevels") or [] if isinstance(x, dict)}
    prior = {str(c["id"]): c for c in existing}
    for index, proposed in enumerate(planned):
        key = str(proposed["id"])
        previous = prior.get(key, {})
        if retains_check(previous, proposed):
            planned[index] = {**previous, **proposed, "level": proposed.get("level") or given.get(key) or level(previous)}
    keep = [{**c, **({"level": given[str(c["id"])]} if str(c["id"]) in given else {})}
            for c in existing if str(c["id"]) not in retired and str(c["id"]) not in ids]
    return [{"id": str(c["id"]), "command": str(c["command"]), "covers": list(c.get("covers") or []),
             # R079 / R137 lost the architect's example between the plan and review.
             **{k: c[k] for k in ("file", "scenario") if c.get(k)},
             **({"fixCommand": c["fixCommand"]} if c.get("fixCommand") else {}),
             **({"journeys": list(c["journeys"])} if c.get("journeys") else {}),  # the bar's journeys it proves
             # Preserve the owner's suite declaration through validation, registration and execution.
             **{k: c[k] for k in ("projectTests", "serial") if k in c},
             **({"smoke": True} if c.get("smoke") else {}), **({"level": level(c)} if level(c) else {})}
            for c in keep + planned if not app_launch.legacy_gate(c)]


def level_problems(existing: list[dict], plan: dict) -> list[str]:
    """What the plan's checks break of the split between the build's tests and QA's."""
    problems = []
    prior = {str(c["id"]): c for c in existing}
    planned = {str(c.get("id")) for c in plan.get("checks") or [] if isinstance(c, dict)
               and not retains_check(prior.get(str(c.get("id")), {}), c)}
    merged = merge_checks(existing, plan)
    unlevelled = [c["id"] for c in merged if not level(c)]
    if unlevelled:
        problems.append("Give every check a `level` (unit, integration, smoke or e2e): the plan's own checks in their "
                        "`level`, the repository's existing ones in `checkLevels` ([{\"id\": ..., \"level\": ...}]). "
                        "Missing: " + ", ".join(unlevelled[:40]) + (" …" if len(unlevelled) > 40 else ""))
    from common import stacks as _stacks
    declared = [str(x) for x in plan.get("stacks") or []]
    # With no device and no browser in the plan's platforms, "e2e" is the lead's word for a test of the built program:
    # the build's own integration test, not a journey (screen_project). Nothing to send the plan back for.
    e2e = [c["id"] for c in merged if level(c) == "e2e" and c["id"] in planned] \
        if (not declared or _stacks.has_screen(declared)) else []
    if e2e:
        problems.append("A full journey on a device or in a browser is the QA team's, not the build's: "
                        + ", ".join(e2e) + ". Prove the same behaviour with a unit or integration test (the logic, the "
                        "screen's state, the API), or drop the check; QA runs the end-to-end journeys. An existing "
                        "end-to-end check may stay labelled e2e: builds do not run it.")
    named = [c["id"] for c in merged if qa_named(c) and level(c) != "e2e" and c["id"] in planned]
    if named:
        problems.append("These IDs contain words reserved for QA: " + ", ".join(named) + ". "
                        "Leave actual journeys, load and performance tests and screen comparisons to QA. "
                        "If an ID describes a different operation such as loading a snapshot, retain the "
                        "component check under a precise ID such as snapshot-read. Replace the old ID in "
                        "every item's checks and put the old proposal in dropChecks when integrating a team plan.")
    smoke = [c["id"] for c in merged if level(c) == "smoke"]
    if len(smoke) > MAX_SMOKE:
        problems.append(f"At most one smoke check per platform ({MAX_SMOKE} in all): the app starts and shows its first "
                        f"screen. These are {len(smoke)}: " + ", ".join(smoke) + ". Make the rest unit or integration "
                        "tests, or e2e for QA.")
    return problems


def design_docs(work: str) -> list[str]:
    base = os.path.join(work, "design")
    if not os.path.isdir(base):
        return []
    return sorted(os.path.relpath(os.path.join(d, f), work) for d, _, fs in os.walk(base) for f in fs
                  if f.endswith(".md"))


# ─────────────────────────────── the architect's instructions ───────────────────────────────
TLA_MODEL_GUIDE = """Write the TLA+ SPEC of the program's SEMANTIC CORE, the mathematical source of truth the code is derived from and proven against, in `.cc/spec/`. Model what is subtle and must stay correct (the state and its rules: identity, types and type errors, expiry against a logical clock, ordering, atomic multi-part operations, what a query must return), with each family of commands as an action over that core. Do not model every command or field: the long tail of simple commands is covered by the acceptance checks.
   - `<Module>.tla`: a TLA+ state machine. VARIABLES: the abstract state (for example `users`, a function from id to a record of the fields that matter) and one variable holding the observable RESULT of the last action (for example `result`, a string such as "created", "conflict", "notfound", or the value a query returns). `Init`, one operator per user-visible action with explicit parameters (`Create(id, name)`, `Delete(id)`, `Search(q)`), each covering its success AND its failure cases and setting the result, and `Next == \\E ...: Action(...) \\/ ...`. INVARIANTS that state what must always hold (ids unique, a deleted item is never returned, a search returns exactly the matching items, ...). Use only `Naturals`, `Sequences`, `FiniteSets`, `TLC`; strings in double quotes; the empty function is `[x \\in {} |-> 0]`; a function update is `[f EXCEPT ![k] = v]` or `[j \\in DOMAIN f \\cup {k} |-> IF j = k THEN v ELSE f[j]]`.
   - `<Module>.cfg`: `CONSTANTS` with SMALL bounded domains (2 or 3 values each, e.g. `Ids = {"u1", "u2"}`), `INIT Init`, `NEXT Next`, one `INVARIANT` line per invariant. A .cfg constant can only be a string, a number or a set of them (no tuples, records or functions): define anything else (a lookup table, a relation) as an operator in the .tla. Abstract away fields that do not change behaviour (give them one or two values); the model checker visits every reachable state and the code is replayed against every transition, so keep the model to at most a few thousand transitions.
   - `abstraction.json`: `{"module": "<Module>", "config": "<Module>.cfg", "state": [the variables compared after every step], "result": "<the result variable>", "adapter": "node .cc/conformance/adapter.mjs", "mutants": [{"invariant": "<Inv>", "next": "<NextWithAFault>"}, ...]}`. For EVERY invariant, define in the .tla a faulty variant of `Next` (one action deliberately wrong) that breaks it; the harness proves each one is caught, so no invariant is vacuous.
   - in `abstraction.json`, also `"mapping"`: how each spec action is performed through the program's public interface (the request or command, its arguments) and how each answer maps to the spec's result value, and how each state variable is read back (the calls, and how their answers become the spec's shape)."""

TLA_GUIDE = TLA_MODEL_GUIDE + """ An adapter author writes `.cc/conformance/adapter.mjs` from it after you, so make it complete and exact.
   Do NOT run TLC or any model checker yourself: the harness model-checks the spec the moment you finish and returns TLC's message (a violated invariant, a fault it did not catch, a model too large, a parse error) for you to fix. Then the code is replayed against every transition of the model after every round."""

OPENSPEC_FORMAT = """Write the OPENSPEC SPEC: the requirements the program must meet, each with the scenarios that show it, in `.cc/openspec/specs/<capability>/spec.md` (one file per capability, a short kebab-case name such as `user-directory`). The format:
   ```
   ## Purpose
   <one or two sentences: what the capability is for>

   ## Requirements
   ### Requirement: <name>
   The system SHALL <the behaviour, in one or two sentences>.

   #### Scenario: <name, unique across the whole spec>
   - **WHEN** <the situation and the action>
   - **THEN** <what is observed>
   - **AND** <more that is observed>
   ```
   Every requirement says SHALL or MUST and has at least one scenario; cover its failure cases (invalid input, a conflict, something not found) as scenarios too."""

OPENSPEC_GUIDE = OPENSPEC_FORMAT + """ Every scenario must be proven by an acceptance check: name the scenarios each check proves in its `covers` (the exact scenario names). The harness validates the spec and the coverage the moment you finish and returns what to fix; then a scenario holds exactly when its checks pass on the committed tree."""

CHOICE_GUIDE = """Return `spec` with `kind` and a one-sentence `why`.
""" + SPEC_CHOICE + """
   Then, for the kind you chose, follow the matching instructions:
   (tla) {tla}
   (openspec) {openspec}"""


SPEC_RULES_REL = ".cc-cache/spec-guide.md"


def judged_guide(kind: str, why: str) -> str:
    """The spec guide when the request was judged before planning (common/plan_effort.py) and nobody chose: the
    choice and the format of the kind judged; the other formats are one file away, for a lead that disagrees."""
    criteria = CHOICE_GUIDE.split("   Then, for the kind you chose")[0]
    told = (f'Judged from the request before planning: "{kind}"' + (f" ({why.strip()})" if why.strip() else "")
            + ". Keep that unless what you find in the repository says otherwise.\n")
    if kind == "tla":
        return criteria + told + "   " + TLA_GUIDE
    if kind == "openspec":
        return criteria + told + "   " + OPENSPEC_GUIDE
    return criteria + told + f"   Should you write one after all, the format of each kind is in `{SPEC_RULES_REL}`."


def architect_rules(specs: str, have: str) -> str:
    """What the architect of swarm_coder_v3 is told about the spec (the plan prompt's ``{{spec}}``)."""
    if specs == "none":
        return "Write no spec." + (f" Leave the one in `{WHERE[have]}` as it is." if have else "")
    rules = dict(
        openspec=OPENSPEC_FORMAT + " The scenarios are your requirements, and what is said about requirements above holds "
        "for each of them. Only the spec is read: write every requirement there and leave `requirements` in your answer "
        "empty.",
        tla=TLA_MODEL_GUIDE + f" The agent that puts the finished product together writes `{formal.OUT_DIR}/adapter.mjs` from "
        "it, so make it complete and exact.\n   Check the model with the command `check-model`. Correct what it reports and run "
        "it again until it says that the model holds. You can run no other command. Later every step of it is replayed against the finished product. "
        "The requirements of your answer are the same as without a model.")
    keep = (f"The project already has {A[have]} spec in `{WHERE[have]}`. It is the truth about what it covers. Read what this request "
            "touches. Change what the request changes, add what it adds, and keep everything else word for word.\n") if have else ""
    if specs == "auto" and not have:
        return ("Decide which spec this request needs. " + SPEC_CHOICE + "\n- none: write no spec.\n- openspec: "
                + rules["openspec"] + "\n- tla: " + rules["tla"])
    return (keep if specs in ("auto", have) else "") + rules[have if specs == "auto" else specs]


def plan_guide(specs: str, design: str, have: str, checks: list[dict], docs: list[str]) -> dict:
    """The plan prompt's ``{{specGuide}}``, ``{{designGuide}}`` and ``{{existingChecks}}``."""
    if specs == "none":
        spec = 'Write NO spec: the person chose none for this run. Return `spec` with `kind` "none".'
        if have:
            spec += (f" The repository's existing {NAMES[have]} spec in `{WHERE[have]}` is not checked on this run; "
                     "leave it untouched.")
    elif have and specs in ("auto", have):
        spec = (f"This repository already has {A[have]} spec in `{WHERE[have]}` from earlier runs: it is the "
                "source of truth for the behaviour it covers. Read the requirements this request touches. Revise them "
                "for this request (change what "
                "the request changes, add what it adds); never replace or drop it. When this request does not touch "
                "what it specifies, leave it as it is: the harness still checks the program against it every round. "
                f'Return `spec` with `kind` "{have}" and `why`.\n   '
                + (TLA_GUIDE if have == "tla" else OPENSPEC_GUIDE))
    elif specs in ("tla", "openspec"):
        spec = (f'The person asked for {A[specs]} spec: write it, and return `spec` with `kind` "{specs}" and `why`.'
                + (f" (The repository's {NAMES[have]} spec in `{WHERE[have]}` is not checked on this run; leave it.)"
                   if have and have != specs else "") + "\n   " + (TLA_GUIDE if specs == "tla" else OPENSPEC_GUIDE))
    else:
        spec = CHOICE_GUIDE.format(tla=TLA_GUIDE, openspec=OPENSPEC_GUIDE)
    existing_docs = (" The project's design documents now: " + ", ".join(f"`{d}`" for d in docs[:20]) + "."
                     if docs else " The project has no design documents yet.")
    body = ("Cover the components and directory layout, the interfaces between parts (names, routes, data shapes, "
            "with an example), the important decisions and why, and how the program is started and used. How many "
            "depends on the design: a small program needs one (`design/architecture.md`); a larger one adds a "
            "document per part that deserves its own (for example `design/api.md`, `design/data-model.md`, "
            "`design/ui.md`). Keep them concrete; the team builds from them.")
    if docs:
        # A follow-up on a design that exists is not a design exercise.
        body = ("THE DESIGN EXISTS. Do not design it again or rewrite its documents. Use the sections supplied "
                "in the starting context. Open only missing sections that describe an interface you need. Change a "
                "document only where this request changes an interface, a data shape or the layout it describes, and "
                "say in one line what you changed; when nothing in them changes, write nothing and go straight to the "
                "items. Time spent on design here is time the team is not building.")
    if design == "none":
        guide = ("Write NO design documents in `design/` (the person chose none for this run): everything the team "
                 "needs goes in `.cc/design.md` below. Return `design` with empty `docs`.")
    elif design == "always":
        guide = ("Record the architecture as DESIGN DOCUMENTS in `design/` at the repository root: they are part of "
                 "what is delivered, written for the people who will own this code as much as for the team building "
                 "it. " + body + " Return `design` with `docs`: every document in `design/` that applies to this "
                 "request (written, changed or already right), and `why`.")
    else:
        # A todo app on the React template was given OpenSpec, design documents, verifiers and a team of two
        # architects by a lead who was told "a new program does" (run R039): the dial follows the size.
        guide = ("Decide whether this change needs DESIGN DOCUMENTS in `design/` at the repository root (written for "
                 "the people who will own this code as much as for the team building it). A system whose parts have "
                 "insides or seams to decide does (a new program of that kind, a new part of one, a change to its "
                 "interfaces, data or layout): write or update them. " + body + " A small program, an app that "
                 "follows a starter template or the layout the code already has, a small fix, or a change that fits "
                 "the existing design as it is, does not: write none, and put what the team must agree on in "
                 "`.cc/design.md`. Return `design` with `docs` "
                 "(every document in `design/` that applies to this request; empty when none does) and `why` (one "
                 "sentence).")
    listed = "\n".join(f"   - `{c['id']}`" + (f" [{level(c)}]" if level(c) else " [NO LEVEL]") + f": `{c['command']}`"
                       + (f" (covers: {'; '.join(c['covers'])})" if c.get("covers") else "") for c in checks)
    # An existing check with no level was the most common rejection of a plan after stray files: 5 of 30 rejected
    # first plans were sent back only to label them. Naming them here lets the first plan do it.
    unlevelled = [str(c["id"]) for c in checks if not level(c)]
    if unlevelled:
        listed += ("\n   These have NO LEVEL yet: give each its level in `checkLevels` (the plan gate refuses a plan "
                   "that leaves one out): " + ", ".join(f"`{x}`" for x in unlevelled))
    have_checks = ("The repository already has these acceptance checks from earlier runs, in `.cc/checks.json` and "
                   f"`.cc/checks/`. Use this inventory for the levels, commands and coverage of unchanged checks. "
                   "Open an existing script only to resolve a specific missing detail or to change its contract. "
                   f"The harness retains the rest:\n{listed}\n   List in `checks` only checks that are new "
                   "or that this request changes (same `id` to replace one); put the ids of checks this request makes "
                   "wrong or obsolete in `retireChecks`." if checks else
                   "The repository has no acceptance checks yet.")
    existing = ""
    if docs or checks:
        existing = ("THIS REPOSITORY ALREADY HAS " + (f"a design ({', '.join(f'`{d}`' for d in docs[:20])})" if docs else "no design")
                    + f" and {len(checks)} acceptance check(s) from earlier runs, which stay and run every round. A team "
                    "designs only what this request ADDS OR CHANGES: list in `parts` only the subsystems whose design must "
                    "change, each architect revising its part's existing document. When the request continues or finishes "
                    "work the existing design already covers (a follow-up, a retry, \"finish what is left\"), return `team` "
                    "false: you plan alone, from that design and from which checks fail (below). Never "
                    "re-design or re-propose what exists (a follow-up that re-designed six existing parts and re-authored all "
                    "30 existing checks spent 30 minutes before building anything).")
    return {"specGuide": spec, "designGuide": guide + existing_docs, "existingChecks": have_checks,
            "kickoffExisting": existing}


# ─────────────────────────────── the gate after planning ───────────────────────────────
def gate(work: str, plan: dict, specs: str, design: str, have: str, *, repair: bool = False,
         assessment: dict | None = None) -> dict:
    """Did the architect deliver what this run's choices ask for? Proves the spec of the chosen kind,
    checks the design documents it names exist. ``{"ok", "kind", "why", "summary", "feedback", "brief",
    "designDocs", ...}``; ``feedback`` is what the architect reads on its next attempt."""
    choice = plan.get("spec") if isinstance(plan.get("spec"), dict) else {}
    kind = str(choice.get("kind") or "").strip().lower()
    why = str(choice.get("why") or "").strip()
    problems: list[str] = []
    if specs == "none":
        kind = "none"
    elif specs in ("tla", "openspec") and kind != specs:
        problems.append(f'The person asked for {A[specs]} spec: write it and return spec.kind "{specs}".')
    elif specs == "auto" and have and kind != have:
        problems.append(f"This repository has {A[have]} spec in `{WHERE[have]}`: revise it for this request "
                        f'(or leave it as it is) and return spec.kind "{have}"; it is never replaced or dropped.')
    elif kind not in KINDS:
        problems.append('Return `spec` with `kind` "tla", "openspec" or "none", and `why`.')
    d = plan.get("design") if isinstance(plan.get("design"), dict) else {}
    docs = [str(x).strip() for x in d.get("docs") or [] if str(x).strip()]
    if design == "none":
        docs = []
    else:
        # A part's document a design item owns is written by its designer after the plan (swarm/team.py).
        delegated = {p for it in plan.get("items") or [] if isinstance(it, dict)
                     and str(it.get("kind") or "").strip().lower() == "design"
                     for p in (it.get("owns") or []) if str(p).endswith(".md")}
        missing = [p for p in docs if not os.path.isfile(os.path.join(work, p)) and p not in delegated]
        if missing:
            problems.append("These design documents are named in `design.docs` but are not in the tree: "
                            + ", ".join(missing))
        if design == "always" and not docs:
            problems.append("The person asked for design documents: write them in `design/` and list them in "
                            "`design.docs`.")
    problems += level_problems(read_checks(work), plan)
    out = {"kind": kind, "why": why, "designDocs": docs, "designWhy": str(d.get("why") or "")}
    action = (assessment or {}).get("action")
    if action:
        out["action"] = action
        if kind != assessment["kind"]:
            problems.append(f"Use the assessed specification kind {assessment['kind']}.")
    if problems:
        return {**out, "ok": False, "summary": "the plan does not give what this run asks for",
                "feedback": "\n".join(problems), "brief": ""}
    if action in ("PRESERVE", "UPDATE"):
        from swarm import coder_plan
        unchanged = coder_plan.fingerprint(coder_plan._sources(work, kind)) == assessment["digest"]
        if action == "PRESERVE":
            if kind != have or not unchanged:
                raise ValueError("The preserved specification changed outside the approved plan")
            return {**out, "ok": True, "summary": f"Existing {NAMES[kind]} specification preserved. {why}",
                    "feedback": "", "brief": brief(kind, docs, workstreams=True, preserved=True)}
        if unchanged:
            return {**out, "ok": False, "summary": "Specification update missing",
                    "feedback": f"The existing specification was returned unchanged. Revise the affected behavior. {why}",
                    "brief": ""}
    if kind == "tla" and repair and not action:
        proof = {"ok": True, "summary": "Repair plan uses targeted tests. Whole-model verification was skipped.",
                 "feedback": ""}
    elif kind == "tla":
        proof = formal.prove(work)
        out.update({k: proof.get(k) for k in ("states", "transitions", "traces", "mutants", "module", "missing")})
    elif kind == "openspec":
        proof = openspec_spec.prove(work, merge_checks(read_checks(work), plan))
        out.update({k: proof.get(k) for k in ("requirements", "scenarios", "missing")})
        if proof.get("coverageOnly"):
            out["coverageOnly"] = True
    else:
        proof = {"ok": True, "summary": f"no spec ({why or 'not needed'})", "feedback": ""}
    out.update(ok=bool(proof.get("ok")), summary=proof.get("summary") or "", feedback=proof.get("feedback") or "")
    out["brief"] = brief(kind, docs)
    return out


def brief(kind: str, docs: list[str], *, workstreams: bool = False, preserved: bool = False,
          contract: str = "") -> str:
    """What every implementer, reviewer and the round review read about the spec and the design."""
    if contract:
        design = "Current workstream contract\n" + contract
    elif docs:
        design = ("THE DESIGN: " + ", ".join(f"`{p}`" for p in docs) + " (read the documents that cover your part); "
                  "the team's brief with THE CONTRACT THE CHECKS USE is `.cc/design.md`.")
    else:
        design = "THE DESIGN: the team's brief with THE CONTRACT THE CHECKS USE is `.cc/design.md`."
    if preserved:
        spec = (f"Keep the existing specification under {WHERE[kind]} unchanged. Use it as reference for existing "
                "behavior. The current request and the workstream brief describe the change.")
    elif workstreams and kind in ("tla", "openspec"):
        spec = (f"Follow the validated specification under {WHERE[kind]}. "
                "Exercise the requirements assigned to your component in its own tests.")
    elif kind == "tla":
        spec = ("THE SPEC (TLA+) in `.cc/spec/` is the mathematical definition of the behaviour: every action the "
                "program implements must do exactly what its operator in the .tla says, in its success and its failure "
                "cases, with exactly the result values it names. After every round the harness model-checks it "
                "(`spec-proof`) and replays the program through `.cc/conformance/adapter.mjs` against every transition "
                "of its bounded model (`spec-conformance`); a difference is reported as the shortest sequence of "
                "actions that shows it.")
    elif kind == "openspec":
        spec = ("THE SPEC (OpenSpec) in `.cc/openspec/specs/` states the requirements and their scenarios: build every "
                "requirement your part touches so each of its scenarios holds exactly as written. Every scenario is "
                "proven by the acceptance checks that cover it (`covers` in `.cc/checks.json`); after every round the "
                "harness validates the spec and its coverage (`spec-coverage`) and reports which requirements hold.")
    else:
        spec = "THE SPEC: none for this run; the acceptance checks state the behaviour."
    return design + "\n" + spec
