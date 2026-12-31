"""The verification gate: independent verifiers look at a build the checks call done, once per run.

A specific open question or a requested count triggers an independent probe. Item reviewers
inspect assertions before the combined measurement. That judgment is separate from running a
probe and reproducing a defect:

* it runs once per run, when everything is green and the lead would deliver; at most ``MAX_VERIFIERS``
  verifiers, each looking for one thing (``FOCUSES``), each in its own throwaway copy of the tree (what
  it writes there never reaches the run's tree); the request-fidelity verifier's copy has no design and
  no checks, so it cannot inherit the lead's reading;
* a finding blocks delivery only when the HARNESS reproduces it: the verifier's script, in the check
  format, run once on a clean copy of the committed tree, must fail (a weak-check finding: pass on the
  tree, fail on the verifier's mutated copy, which the named check still passes); the agent's word
  never counts;
* a reproduced defect tied directly to the current request goes to repair. The lead decides
  ambiguous scope, including paraphrases and requirements from other documents;
* findings quoting the same requirement and describing the same expected behavior are merged; one the lead ruled on before (``.cc/findings.json``) is
  not raised again; at most ``MAX_NOTES`` notes per verifier, which never become work;
* each fix makes the reproduction a frozen
  check, so the ordinary rounds prove the fix once and it can never regress; the gate never runs again;
* a probe whose runner this host lacks (no pytest) waits for it: the command is asked for as a `tool` permission
  request, someone installs it or an approver has the harness install it, and the probe runs then
  (docs/PERMISSIONS.md);
* a finding the harness still could NOT run (the tool was refused, the probe does not import, it stalled) is neither
  confirmed nor refuted. It never blocks delivery (only a reproduction does) and it never ends the run: it is
  reported as a follow-up with the reason it did not run, and is not kept as ruled, so a later run may raise and
  reproduce it.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import shutil
from pathlib import Path

FOCUSES = {
    "fidelity": ("REQUEST FIDELITY. Use the delivered product the way the person who wrote the request would, and "
                 "find where it does not do what the request asks. You see only the request and the product: no "
                 "design, no checks (that is deliberate: you are the reader who did not make the plan)."),
    "seams": ("THE SEAMS. Drive end-to-end flows that cross the parts (the seams are in `.cc/design.md`, the parts in "
              "`design/architecture.md`) and find where two parts disagree: a shape, a name, an order, an error one "
              "side sends and the other does not handle."),
    "checks": ("CHECK STRENGTH. Find an acceptance check (in `.cc/checks.json`) that a wrong implementation would "
               "still pass: make a small change to the program that breaks a requirement the check is meant to "
               "prove while the check stays green. Your finding carries that change (`mutation`, a unified diff "
               "against this tree), the check it slips past (`check`), and a stronger check (`script`/`command`) "
               "that passes on this tree and fails on your mutated one."),
    "security": ("SECURITY. Find where the product does something the request rules out: data or actions reachable "
                 "by someone who must not reach them, input accepted that must be refused, secrets exposed."),
    "data": ("DATA SAFETY. Find where the product loses or corrupts what the request cares about: a destroy or "
             "delete path, a migration, a restart, two writers at once."),
    "performance": ("PERFORMANCE. Only what the request asks for: find where the product misses a speed, size or "
                    "load the request states."),
}
DEFAULT_ORDER = ("fidelity", "seams", "checks")
MAX_VERIFIERS = 4
MAX_NOTES = 3
MAX_REPRODUCTIONS = 12
MIN_QUOTE = 12
STALL_AFTER_S = 120
LEDGER = os.path.join(".cc", "findings.json")
KEEP = os.path.join(".cc-cache", "verify")

# Field names say what they hold: two verifiers in three put a script's CONTENT in a field named
# `script` and their findings were unusable (run R093).
FINDING = {"type": "object", "properties": {
    "requirement": {"type": "string", "description": "the user outcome that fails, quoting an applicable clause where possible"},
    "source": {"type": "string", "description": "request, contract or product document and section"},
    "expected": {"type": "string"}, "observed": {"type": "string"},
    "file": {"type": "string", "description": "the PATH of the reproduction script you wrote, "
                                              "`.cc/checks/verify-<name>.py` (never its content)"},
    "command": {"type": "string", "description": "one argv line that runs the file from the repository root"},
    "mutation": {"type": "string", "description": "checks verifier only: a unified diff against the tree"},
    "check": {"type": "string", "description": "checks verifier only: the id of the check the mutation slips past"}},
    "required": ["requirement", "source", "expected", "observed", "file", "command"]}
VERIFY_SCHEMA = {"type": "object", "properties": {
    "summary": {"type": "string"},
    "findings": {"type": "array", "items": FINDING},
    "notes": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_NOTES}},
    "required": ["summary", "findings", "notes"]}
RULE_SCHEMA = {"type": "object", "properties": {
    "rulings": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "string"}, "ruling": {"type": "string", "enum": ["fix", "followup", "reject"]},
        "reason": {"type": "string"}}, "required": ["id", "ruling", "reason"]}},
    "assessment": {"type": "string"}},
    "required": ["rulings", "assessment"]}


def repair_items(items: list[dict], adopted: dict[str, dict]) -> list[dict]:
    """Bind the lead's groups to the exact checks frozen in this run.

    CodeGraph R019 supplied implementation instructions in fixes. The item ran without its
    reproduction. For an unassigned finding keep the concrete repair from its ruling.
    """
    remaining = dict(adopted)
    repairs = []
    for item in items:
        if not isinstance(item, dict):
            continue
        declared = item.get("fixes")
        if not isinstance(declared, list):
            continue
        ids = [name for name in remaining if name in declared]
        if ids:
            targets = [remaining.pop(name)["fixes"][0] for name in ids]
            repairs.append({**item, "fixes": targets})
    return repairs + list(remaining.values())


def evidence(work, run, rows, planned, required):
    """Apply the same obligation and command checks before skipping the lead and at branch handoff."""
    from common import blackboard, check_outcomes
    from swarm import spec
    current = {c["id"]: c for c in spec.read_checks(work) if spec.build_runs(work, c)}
    needed = set(current) | set(required or [])
    if set(planned or []) - needed:
        retired = {cid for f in blackboard.read_facts(run, kind="checks_retired")
                   for cid in (f.get("data") or {}).get("checks", [])}
        needed.update(set(planned) - retired)
    passed = set()
    for row in rows:
        cid = row.get("id")
        check = current.get(cid, {})
        commands = {check.get("command")}
        if row.get("fixTarget"):
            commands.add(check.get("fixCommand"))
        if row.get("command") and row["command"] in commands and check_outcomes.green([], [row]):
            passed.add(cid)
    missing = sorted(needed - passed)
    reason = ("Missing passing evidence for " + ", ".join(missing) if missing else
              "" if check_outcomes.green([], rows) else "Local measurement incomplete")
    return sorted(needed), sorted(passed), reason


def check_review(work, item, coverage):
    """Bind the reviewer's discriminating assertion to the actual check before accepting the round.

    Code review is judgment. A citation proves which check was inspected, never that it passed.
    A concurrent author can still be writing it, so gaps go to integration, not another implementation.
    """
    from swarm import spec
    names = set(item.get("checks") or []) | set(item.get("fixes") or [])
    if not names:
        return {}, "No acceptance check linked to this item"
    checks = {c["id"]: c for c in spec.read_checks(work)}
    citations = coverage if isinstance(coverage, dict) else {}
    reviewed = {}
    for name in sorted(names):
        check, citation = checks.get(name, {}), citations.get(name, {})
        assertion = str(citation.get("assertion") or "").strip()
        wrong = str(citation.get("counterexample") or "").strip()
        if not assertion or not wrong or assertion == wrong:
            return {}, f"{name} lacks an assertion and the concrete wrong behavior it would reject"
        try:
            root = Path(work).resolve()
            path = (root / check.get("file", "")).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                return {}, f"{name} has no reviewable check file"
            data = path.read_bytes()
        except (OSError, RuntimeError, ValueError):
            return {}, f"{name} could not be read during review"
        if assertion.encode() not in data or assertion.startswith(("#", "//", "/*")):
            return {}, f"{name} does not contain the cited assertion"
        reviewed[name] = hashlib.sha256(data + json.dumps(check, sort_keys=True).encode()).hexdigest()
    return reviewed, ""


def review_reason(work, context, measured):
    """Only the build's first measurement of a round can waive the integration review."""
    from common import experience, git, permissions, skills, team_board
    from swarm import tasks
    run, rnd = context.get("run"), int(context.get("round") or 0)
    if not run or rnd < 1 or not isinstance(context.get("planned"), list):
        return "Missing round context"
    if measured.get("allGreen") is not True:
        return "Resolve failing or incomplete checks"
    required, passed, problem = evidence(work, run, measured.get("results") or [], context["planned"],
                                        context.get("required"))
    if problem or not required:
        return problem or "No executable acceptance checks"
    if not measured.get("tree") or git.working_tree(work) != measured["tree"]:
        return "The working tree changed during measurement"
    if experience.load(work).get("views"):
        return "Inspect the assembled visual experience"
    if any(skills.for_role(context.get("skills"), role)[1] for role in ("review", "design")):
        return "Apply the required review skills"
    if permissions.pending(run) or tasks._round_facts(run, rnd, "protected_restored"):
        return "Resolve pending permissions or proposed changes to protected files"
    board = team_board.fold_board(run)
    if (team_board.open_exceptions(board["exceptions"]) or team_board.reopened_by_people(board)
            or any(str(d.get("by", "")).startswith("human:") for d in team_board.active_directives(board["directives"]))):
        return "Resolve board exceptions or human feedback"
    if not team_board.all_done(board["items"]):
        return "Resolve open board items"
    graph = (tasks._round_facts(run, rnd, tasks.ROUND_KIND) or [{}])[-1]
    items = {it["id"]: it for it in graph.get("items") or []}
    latest = {r["item"]: r for r in tasks._round_facts(run, rnd, tasks.REPORT_KIND)}
    if not items or items.keys() != latest.keys() or not items.keys() <= board["items"].keys():
        return "Missing work or item reports"
    for name, item in items.items():
        report = latest[name]
        if (not all(report.get(k) is True for k in ("accepted", "done", "reviewAccepted"))
                or any(report.get(k) for k in ("continues", "blockers", "disputes", "reviewBy", "skillFindings"))):
            return f"{name} still needs a review decision"
        proof, gap = check_review(work, item, report.get("coverage") or [])
        if gap or proof != report.get("reviewedChecks") or not proof.keys() <= set(passed):
            return f"{name}: " + (gap or "the reviewed checks changed or did not pass")
    return ""


RISK = {"type": "object", "properties": {
    "focus": {"type": "string", "enum": list(FOCUSES)},
    "requirement": {"type": "string"}, "gap": {"type": "string"},
    "coveredBy": {"type": "string", "description": "Optional check ID whose pass resolves this risk."}},
    "required": ["focus", "requirement", "gap"]}


def risks(*sources, passed=()) -> dict[str, str]:
    """An area label alone is no reason to launch another session."""
    result = {}
    for source in sources:
        for risk in source or []:
            if not isinstance(risk, dict):
                continue
            focus = str(risk.get("focus") or "").strip()
            requirement, gap = (str(risk.get(k) or "").strip() for k in ("requirement", "gap"))
            if (focus in FOCUSES and requirement and gap and str(risk.get("coveredBy") or "") not in passed):
                question = f"{requirement[:400]} — {gap[:600]}"
                result[focus] = (result.get(focus, "") + "\n" + question).strip()[:2400]
    return result


def plan_focuses(setting, planned, gaps=None) -> list[str]:
    """Automatic verification needs an outstanding question. Explicit counts retain their priorities."""
    chosen = list(gaps or {})
    if setting == "auto":
        return chosen[:MAX_VERIFIERS]
    n = min(int(setting), MAX_VERIFIERS)
    for f in [*(str(x).strip().lower() for x in planned or []), *DEFAULT_ORDER, *FOCUSES]:
        if len(chosen) >= n:
            break
        if f in FOCUSES and f not in chosen:
            chosen.append(f)
    return chosen[:n]


def verifiers_mode(value) -> str | int:
    text = str(value if value is not None else "").strip().lower()
    if text in ("", "auto"):
        return "auto"
    if text == "none":
        return 0
    try:
        return max(int(float(text)), 0)
    except ValueError as e:
        raise ValueError(f"verifiers: expected auto or a number, got {value!r}") from e


def plan_guide(setting) -> str:
    if setting == 0:
        return "Return empty verification.risks and verification.focuses. The person disabled independent probes."
    picks = ", ".join(FOCUSES)
    return (f"Use verification.risks only for concrete unanswered questions ({picks}). Default to []. "
            "Give the exact requirement, the specific gap left by the planned checks and one focus per risk. "
            "If a particular passing check would settle it, supply its ID in coveredBy. Strengthen weak checks "
            "in the plan first. Complexity alone never requires a verifier. For an explicitly requested independent "
            "probe name the requested requirement and what must be established independently. "
            + ("Leave verification.focuses empty." if setting == "auto" else
               f"The person requested {setting} verifier(s). List preferred focuses in verification.focuses."))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[`*_>#]", "", str(text or ""))).strip().lower()


def key(requirement: str) -> str:
    return hashlib.sha256(_norm(requirement).encode()).hexdigest()[:16]


def same_requirement(a: str, b: str) -> bool:
    """Two quotes of one requirement: equal, or one quoting part of the other (run R159 raised the same
    seam twice, once with its whole line and once with its first sentence)."""
    x, y = _norm(a), _norm(b)
    return bool(x and y) and (x in y or y in x) and min(len(x), len(y)) >= MIN_QUOTE


def quote_sources(work: str, request: str) -> dict[str, str]:
    """The texts a blocking finding may quote: the request, the spec, the seams."""
    spec = []
    for root in (".cc/openspec/specs", ".cc/spec", "design/spec"):
        for base, _, files in os.walk(os.path.join(work, root)):
            for f in sorted(files):
                if f.endswith((".md", ".tla")):
                    try:
                        spec.append(open(os.path.join(base, f), encoding="utf-8", errors="replace").read())
                    except OSError:
                        pass
    try:
        seams = open(os.path.join(work, ".cc", "design.md"), encoding="utf-8", errors="replace").read()
    except OSError:
        seams = ""
    from common import context_pack, experience
    sources = {"request": _norm(request), "spec": _norm("\n".join(spec)), "seams": _norm(seams)}
    for path in context_pack.PRODUCT_DOCS:
        try:
            with open(os.path.join(work, path), encoding="utf-8", errors="replace") as fh:
                sources[path] = _norm(fh.read())
        except OSError:
            continue
    sources[experience.HISTORY] = _norm(experience.history_text(work))
    return sources


def quoted_in(requirement: str, sources: dict[str, str]) -> str:
    """Which source holds the quote verbatim (normalized), or "" (too short to count is "" too)."""
    q = _norm(requirement)
    if len(q) < MIN_QUOTE:
        return ""
    return next((name for name, text in sources.items() if q in text), "")


def direct_requirement(requirement: str, request: str) -> bool:
    """Only a complete, unqualified request clause can bypass a scope ruling.

    quoted_in also matches fragments inside exclusions and strips operators like '>'.
    Preserve case and punctuation here. A roadmap, quote or a qualified request needs a reader.
    """
    clause = requirement.strip()
    if len(clause) < MIN_QUOTE or re.search(
            r"(?im)^\s*(?:>|~~~|```)|\b(?:out of scope|non[- ]?goals?|future|later|deferred|roadmap|"
            r"optional|backlog|stretch goals?|milestone|phase \d+|release \d+(?= only|:|$)|next release|"
            r"do not implement|excluded|examples?)\b", request):
        return False
    for line in request.splitlines():
        line = re.sub(r"^(?:[-*+] |\d+[.)] )", "", line.strip()).strip()
        if clause == line or clause in re.split(r"(?<=[.!?])\s+", line):
            return True
    return False


def copy_tree(src: str, dst: str, *, strip: tuple[str, ...] = ()) -> str:
    """A throwaway copy of the run's tree, dependencies included (copy-on-write where the file system can).
    ``dst`` is emptied first, read-only tool caches included: ``cp -R`` into a directory that still exists
    copies the tree one level down, inside it."""
    from common import exec as harness_exec
    from common import fs
    fs.remove_tree(dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    cloned = False
    if platform.system() == "Darwin":
        cloned = harness_exec.run(["cp", "-c", "-R", src, dst], check=False).code == 0
    if not cloned:
        fs.remove_tree(dst)
        shutil.copytree(src, dst, symlinks=True)
    for rel in strip:
        fs.remove_tree(os.path.join(dst, rel))
    return dst


def transport_group(group: dict) -> dict | str:
    """Conductor expands ${...} a second time in dynamic sub-workflow inputs. Protect literal source text."""
    payload = json.dumps(group, ensure_ascii=False)
    return base64.b64encode(payload.encode()).decode("ascii") if "${" in payload else group


def read_group(value: dict | str) -> dict:
    if isinstance(value, str):
        return json.loads(base64.b64decode(value, validate=True))
    return value


def script_problem(finding: dict, work: str) -> str:
    """Why a finding's reproduction cannot be run as a check ("" when it can)."""
    raw = str(finding.get("file") or "")
    if "\n" in raw:
        return "its `file` holds a script's content, not the path of the script it wrote"
    script = os.path.normpath(raw).replace(os.sep, "/")
    if script != raw or not re.fullmatch(r"\.cc/checks/verify-[A-Za-z0-9_.-]+\.(mjs|cjs|sh|py)", script):
        return f"its script `{script}` is not `.cc/checks/verify-<name>.mjs|cjs|sh|py`"
    from common import check_execution
    try:
        argv = check_execution.check_argv(str(finding.get("command") or ""))
    except ValueError as e:
        return f"its command cannot run as a check: {e}"
    if script not in [os.path.normpath(a.split("::", 1)[0]).replace(os.sep, "/") for a in argv]:
        return f"its command does not run its script `{script}`"
    destination = os.path.join(os.path.realpath(work), script)
    if os.path.realpath(destination) != destination:
        return "its destination traverses a symbolic link"
    if os.path.lexists(destination):
        return f"its script would replace `{script}`, which the run already has"
    return ""


def target_problem(finding, work, targets):
    """A new repair probe has to select its submitted test. The lead's check used by
    a mutation follows the registered fixCommand contract instead (R248)."""
    from swarm import fix_targets
    problem = script_problem(finding, work)
    if problem:
        return problem
    root = os.path.realpath(finding.get("copy") or "")
    path = os.path.join(root, finding["file"])
    if os.path.realpath(path) != path or not os.path.isfile(path):
        return "the verifier must supply a regular file in its own copy"
    if targets is None:
        return ""
    if not fix_targets.valid(finding["command"]):
        return "supply a self-contained single-test selector for this finding, such as pytest .cc/checks/verify-example.py::test_behavior"
    if finding.get("focus") == "checks" and finding.get("mutation"):
        target = targets.get(finding.get("check"), {})
        if not fix_targets.runnable(target):
            return "the mutation must name a check with a declared, runnable repair target in scope"
    return ""


def missing_runner(command: str) -> str:
    """The program a probe's command runs with, when this host does not have it ("" when it does, or when the program
    is the tree's own). Such a probe is not the verifier's mistake and not a finding nobody can judge: the missing
    command is asked for as a `tool` request and the reproduction waits for it (swarm_gate_reproduce). Run R163's
    probe was `pytest ...` on a host with no pytest: it exited 127 ("pytest: not found on PATH"), nobody was asked, and
    the run ended FAILED at its gate (2026-12-12)."""
    from common import check_execution, tools
    try:
        tool = check_execution.check_argv(command)[0]
    except ValueError:
        return ""  # not a command at all: script_problem says so
    return "" if "/" in tool or tools.on_path(tool) else tool


def command_targets(work, run):
    from swarm import fix_targets, spec
    scoped = fix_targets.verification_targets(run, work)
    if scoped is None:
        return None
    # A normal build's final verifiers cover the original request. The last fix
    # round's subset is insufficient for that. Explicit repair runs keep their scope.
    if not os.path.isfile(os.path.join(work, fix_targets.REPAIR_MARKER)):
        scoped = [fix_targets.selected(c) for c in spec.read_checks(work) if spec.build_runs(work, c)]
    return {c["id"]: c for c in scoped}


def _run(command: str, cwd: str, env: dict) -> dict:
    from common import check_execution, check_outcomes as verification
    try:
        r = check_execution.execute(check_execution.check_argv(command), cwd=cwd, env=env, stall_after_s=STALL_AFTER_S)
    except (OSError, ValueError) as exc:
        return verification.annotate({"exitCode": None, "stalled": False, "seconds": 0, "output": str(exc)})
    return verification.annotate({"command": command, "exitCode": r.exit_code, "stalled": bool(r.stalled),
                                  "seconds": round(r.duration_seconds or 0, 1),
                                  "output": ((r.stdout or "") + (r.stderr or ""))[-1500:]})


def probe_error(result, command):
    from common import check_outcomes as verification
    return verification.blocked(verification.annotate({**result, "command": command}))


def reproduce(work: str, finding: dict, script_src: str, scratch: str, env: dict, checks: dict) -> dict:
    """Run a finding's reproduction once, in clean copies of the committed tree. ``{"ok", "why", "runs"}``:
    ``ok`` means the harness saw what the finding claims."""
    script = os.path.normpath(str(finding["file"]))
    runs = {}
    try:
        clean = copy_tree(work, os.path.join(scratch, "clean"))
        os.makedirs(os.path.dirname(os.path.join(clean, script)), exist_ok=True)
        shutil.copy2(script_src, os.path.join(clean, script))
        runs["tree"] = _run(finding["command"], clean, env)
        # Only the check-strength verifier's findings are about a check; anyone else's is a defect.
        mutation = str(finding.get("mutation") or "") if finding.get("focus") == "checks" else ""
        if probe_error(runs["tree"], finding["command"]):
            return {"ok": False, "unresolved": True, "runs": runs, "why": "probe failed to execute: " + runs["tree"]["output"][-600:]}
        if not mutation.strip():
            red = runs["tree"]["exitCode"] not in (0, None) and not runs["tree"]["stalled"]
            return {"ok": red, "runs": runs,
                    "why": "" if red else ("its script stalled" if runs["tree"]["stalled"]
                                           else "its script passes on the delivered tree: nothing reproduced")}
        if runs["tree"]["exitCode"] != 0:
            return {"ok": False, "runs": runs, "why": "its stronger check fails on the delivered tree itself"}
        check = checks.get(str(finding.get("check") or ""))
        if not check:
            return {"ok": False, "runs": runs, "why": f"it names no existing check (`{finding.get('check')}`)"}
        mutant = copy_tree(work, os.path.join(scratch, "mutant"))
        os.makedirs(os.path.dirname(os.path.join(mutant, script)), exist_ok=True)
        shutil.copy2(script_src, os.path.join(mutant, script))
        from common import git
        patch = os.path.join(scratch, "mutation.diff")
        with open(patch, "w", encoding="utf-8") as fh:
            fh.write(mutation if mutation.endswith("\n") else mutation + "\n")
        applied = git.git(mutant, "apply", "--whitespace=nowarn", patch, check=False)
        if applied.code != 0:
            return {"ok": False, "runs": runs, "why": f"its mutation does not apply: {applied.stderr.strip()[:300]}"}
        runs["mutant"] = _run(finding["command"], mutant, env)
        runs["existing"] = _run(str(check.get("command") or ""), mutant, env)
        if probe_error(runs["existing"], check["command"]):
            return {"ok": False, "unresolved": True, "runs": runs, "why": "registered check failed to execute: " + runs["existing"]["output"][-600:]}
        if probe_error(runs["mutant"], finding["command"]):
            return {"ok": False, "unresolved": True, "runs": runs, "why": "mutant probe failed to execute: " + runs["mutant"]["output"][-600:]}
        ok = runs["mutant"]["exitCode"] not in (0, None) and runs["existing"]["exitCode"] == 0
        return {"ok": ok, "runs": runs,
                "why": "" if ok else ("the existing check already fails on the mutation"
                                      if runs["existing"]["exitCode"] != 0 else "its stronger check passes on the mutation")}
    finally:
        from common import fs
        fs.remove_tree(scratch, must=False)


def read_ledger(work: str) -> list[dict]:
    try:
        with open(os.path.join(work, LEDGER), encoding="utf-8") as fh:
            data = json.load(fh)
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def write_ledger(work: str, entries: list[dict]) -> None:
    os.makedirs(os.path.join(work, ".cc"), exist_ok=True)
    with open(os.path.join(work, LEDGER), "w", encoding="utf-8") as fh:
        json.dump(entries, fh, indent=1)


def unresolved_entry(group: dict, why: str) -> dict:
    """A finding the harness could not judge, with its verifier's claim and the reason: what the run reports."""
    candidates = [c for c in group.get("candidates") or [] if isinstance(c, dict)]
    first = candidates[0] if candidates else {}
    return {"id": str(group.get("id") or ""),
            "focus": ", ".join(sorted({str(c["focus"]) for c in candidates if c.get("focus")})),
            **{k: str(first.get(k) or "") for k in ("requirement", "expected", "observed")},
            "why": str(why or "").strip()}


def table(blocking: list[dict]) -> str:
    """What the lead reads: one entry per standing finding, the harness's evidence beside the claim."""
    out = []
    for f in blocking:
        run = (f.get("reproduction") or {}).get("runs") or {}
        evidence = "; ".join(f"{name}: exit {r.get('exitCode')}" for name, r in run.items())
        tail = (run.get("mutant") or run.get("tree") or {}).get("output") or ""
        out.append(f"### {f['id']} ({', '.join(f['focuses'])}; {'weak check' if f.get('mutation') else 'defect'})\n"
                   f"Requirement ({f['source'] or 'no exact quote, check scope'}): \"{f['requirement']}\"\n"
                   f"Expected: {f['expected']}\nObserved: {f['observed']}\n"
                   f"Saved probe: {KEEP}/{f['id']}/{os.path.basename(f['file'])}\n"
                   f"Command in the clean copy only: `{f['command']}`"
                   + (f", slipping past check `{f.get('check')}`" if f.get("mutation") else "")
                   + f"\nThe harness ran it: {evidence}\n```\n{tail[-800:]}\n```")
    return "\n\n".join(out)
