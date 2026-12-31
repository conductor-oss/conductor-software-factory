"""The ``qa`` workflow's rules (pure logic; the worker tasks are in ``swarm/qa.py``).

A QA run points the factory at code that already exists and tests it: functional tests against the specs,
browser, visual and accessibility tests, failure scenarios (chaos) and performance. It reports; it never
changes the code under test and starts no fix run.

It works the way the build swarm does. A lead reads the code and writes a RISK MAP (where bugs hide in this
code), and the work is posted on the team board as CHARTERS: each a hypothesis of how the code breaks, worked
by a tester and reviewed in bulk by the lead, with a specialist on request. A charter is a swarm item with
``flow: "qa"``, so the swarm's dispatch, item workflow, board, model ladder and run budget carry it unchanged;
this module holds only what a QA run decides differently:

* which suites run (``choose_suites``) and which charters a round has (``charters``, ``next_charters``): one
  fallback charter per uncovered suite and per unassigned high risk;
* what a tester and a challenger are told and must return (``prep``, ``RESULT_SCHEMA``, ``CHALLENGE_SCHEMA``);
* when a test's result is a finding (``classify``, ``perf_verdict``): a test is decided by its runs through the
  runner, each on a fresh copy of a snapshot of the code, so nothing a tester did to the shared tree can change a
  result. Its tester's runs decide it; the harness runs it ``RUNS_PER_NEW_TEST`` times only when its tester recorded
  none on this code ("no QA on QA", 2026-12-04);
* the report (``report``, ``render``) and the verdict.

Everything QA writes is under ``.cc/qa/`` on the run's ``qa/…`` branch (``ROOT``).
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

FLOW = "qa"
KIND_PREFIX = "qa-"  # a charter's kind on the model ladder: QA history is kept apart from build history
ROOT = ".cc/qa"
TESTS = f"{ROOT}/tests"
APP_FILE, RISK_FILE, EXPECT_FILE = f"{ROOT}/app.json", f"{ROOT}/risk-map.json", f"{ROOT}/expectations.md"
REGISTRY = f"{ROOT}/suites.json"  # every kept test: what the next QA run runs first
REPORT_MD, REPORT_JSON = f"{ROOT}/report.md", f"{ROOT}/report.json"
BASELINES, EVIDENCE = f"{ROOT}/baselines", f"{ROOT}/evidence"
BASE = ".cc-cache/qa-base"  # the snapshot every test runs a copy of

SUITES = ("functional", "browser", "visual", "a11y", "chaos", "performance")
# Suites that drive a page, and the ones that can only run against an app QA started itself.
PAGE_SUITES = ("browser", "visual", "a11y")
LOCAL_ONLY_SUITES = ("chaos",)
# Techniques that write, break or load: never pointed at a deployed target.
LOCAL_ONLY_TECHNIQUES = ("property", "stateful", "race", "fault-step", "soak", "boundary-sweep")
TECHNIQUES = ("scenario", "property", "stateful", "race", "boundary-sweep", "fault-step", "metamorphic", "soak",
              "browser-stress", "axe", "snapshot", "load")
TECHNIQUE_SUITE = {'load':'performance', 'soak':'performance', 'axe':'a11y', 'fault-step':'chaos', 'snapshot':'visual'}


def in_scope(test, suites):
    return suites is None or (test.get('suite') in suites and TECHNIQUE_SUITE.get(test.get('technique'), test.get('suite')) in suites)


def scope_techniques(item, suites, restrict):
    if restrict:
        item['techniques'] = [tech for tech in item['techniques'] if tech not in TECHNIQUE_SUITE or TECHNIQUE_SUITE[tech] in suites] or ['scenario']
    item['kind'] = kind_of(item)


RISK_CLASSES = ("concurrency", "state-order", "error-path", "partial-failure", "boundary", "time", "cache",
                "pagination", "auth", "resource", "startup", "migration", "other")
SOURCES = ("request", "spec", "design", "standard", "baseline", "inferred")

# A new test its tester did not run through the runner is run ONCE by the harness, on a fresh copy: test once, then
# targeted fixes (the person's rule, 2026-11-30). Every test used to be topped up to five runs on unchanged code,
# passing ones too. Manifest publication does not schedule a second attempt.
EXCLUSIVE_RUNS = 1
RUNS_PER_NEW_TEST = 1
MAX_INTERMITTENT_CHARTERS = 3
MAX_TESTS_PER_CHARTER = 12
PERF_RUNS, PERF_REGRESSION = 3, 0.25
SOAK_DEFAULT_S, LOAD_DEFAULT_S, TRIAL_S = 180, 30, 30
TOP_RUNG = 99  # clipped to the ladder's top by swarm_item_prep
# What each suite is for, as its routine charter says it.
SUITE_TEXT = {
    "functional": ("Functional tests against the stated behaviour: one test per requirement or spec scenario, at "
                   "the API or command-line level, written from the requirement and not from the code or the "
                   "build's own checks. Cover the unhappy paths each requirement implies."),
    "browser": ("Browser tests of the user journeys: drive the pages the way a person would, with role-based "
                "locators. An uncaught error in the page's console or a failed request fails the test."),
    "visual": ("Visual tests: one snapshot per page and per viewport (desktop and phone), compared with the "
               "committed baseline. Read every screenshot yourself against the design: clipped or overlapping "
               "text, broken layout, a missing image. When the tree holds a product team's mocks "
               "(`product/ux/screens/`, routes in `.cc/screens.json`), the design IS the mock: open each page's mock "
               "and your screenshot side by side (Read both) and report every difference in layout, parts, type scale "
               "or theme components as a finding. A defect you see needs a test that asserts it."),
    "a11y": ("Accessibility tests: axe (WCAG A and AA) on each page and each state (dialogs open, errors shown), "
             "one test per rule broken, and a journey using the keyboard only."),
    "chaos": ("Failure scenarios: kill the app mid-request and after an acknowledged write, restart it, pause "
              "it, and make each thing it depends on slow, drop, reset and go silent. After each: the app "
              "recovers, errors are bounded, and nothing it acknowledged is lost."),
    "performance": ("Performance: a load script for the paths that matter. Numbers are always reported; a "
                    "finding needs a limit the request or spec states, or a regression against the baseline."),
}

from common.permissions import SCHEMA as _PERMISSIONS  # noqa: E402 - what an agent was refused (docs/PERMISSIONS.md)

_STRINGS = {"type": "array", "items": {"type": "string"}}

CHARTER = {"type": "object", "properties": {
    # Two or three words that name the hypothesis (lost-update, kill-after-ack): it is the charter's folder and
    # its name on the board.
    "id": {"type": "string"}, "title": {"type": "string"},
    # How the code breaks, where, and what would show it: a hypothesis, not a list of pages to click.
    "brief": {"type": "string"},
    "risk": {"type": "string", "enum": ["high", "medium", "low"]},
    # The risks of the risk map this charter attacks, by id: how the harness knows which high risks nobody tried.
    "risks": _STRINGS,
    "suites": {"type": "array", "items": {"type": "string", "enum": list(SUITES)}},
    "techniques": {"type": "array", "items": {"type": "string", "enum": list(TECHNIQUES)}},
    # The journeys of the product's bar this charter attacks (ids of product/journeys.json), when there is one.
    "journeys": {"type": "array", "items": {"type": "string"}},
    "requiredChecks": {"type": "array", "items": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{0,39}$"}, "minItems": 1, "uniqueItems": True},
    "dependsOn": _STRINGS},
    "required": ["id", "title", "brief", "risk", "risks", "suites", "techniques", "requiredChecks", "dependsOn"]}

PLAN_SCHEMA = {"type": "object", "properties": {
    "summary": {"type": "string"},
    # How to get this code running: the harness runs `prepare` once and every test starts the app with `start`.
    "app": {"type": "object", "properties": {
        "kind": {"type": "string", "enum": ["web", "api", "cli", "library", "device", "source"]},
        "prepare": _STRINGS, "start": {"type": "string"}, "stop": {"type": "string"},
        "url": {"type": "string"}, "ports": _STRINGS,
        # Only one instance can run at a time on this machine (a compose file with fixed container names or
        # host ports, one local database): the runner then runs one test at a time, across every tester.
        "exclusive": {"type": "boolean"},
        # What the app needs running that is slow to start or can exist only once on this machine (a compose
        # stack, a database): started once for the run and shared by every test (qa_run.start_services).
        # `ports` names each host port the services publish (`DB_PORT`): the harness picks a free one for the run and
        # writes it wherever `{DB_PORT}` appears (the services' start and stop, the app's start), and sets it in their
        # environment for a compose file's `${DB_PORT}`. A fixed one collided: QA run R104's compose published
        # Postgres on 5432, where this host's own Postgres already listens, so its migration signed in to the wrong
        # database and all 12 tests never ran.
        "services": {"type": "object", "additionalProperties": False,
                     "properties": {"start": {"type": "string"}, "stop": {"type": "string"},
                                    "health": {"type": "string"},
                                    "ports": {"type": "array", "items": {"type": "string"}}},
                     "required": ["start", "stop", "ports"]},
        "coverage": {"type": "string", "enum": ["node", "python", "none"]}},
        "required": ["kind", "prepare", "start", "stop", "url", "ports", "exclusive", "services", "coverage"]},
    # Where this code states what it must do, and what is inferred where it states nothing.
    "expectations": {"type": "array", "items": {"type": "object", "properties": {
        "text": {"type": "string"}, "source": {"type": "string", "enum": list(SOURCES)},
        "where": {"type": "string"}}, "required": ["text", "source", "where"]}},
    "risks": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "string"}, "area": {"type": "string"}, "files": _STRINGS,
        "class": {"type": "string", "enum": list(RISK_CLASSES)}, "hypothesis": {"type": "string"},
        "risk": {"type": "string", "enum": ["high", "medium", "low"]}},
        "required": ["id", "area", "files", "class", "hypothesis", "risk"]}},
    "items": {"type": "array", "items": CHARTER},
    "suites": {"type": "array", "items": {"type": "object", "properties": {
        "suite": {"type": "string", "enum": list(SUITES)}, "run": {"type": "boolean"}, "why": {"type": "string"}},
        "required": ["suite", "run", "why"]}},
    "performance": {"type": "object", "properties": {
        "tool": {"type": "string", "enum": ["auto", "k6", "wrk", "autocannon"]},
        "seconds": {"type": "integer"}, "soakSeconds": {"type": "integer"},
        "thresholds": {"type": "array", "items": {"type": "object", "properties": {
            "metric": {"type": "string", "enum": ["p95_ms", "p99_ms", "rps", "error_rate"]},
            "limit": {"type": "number"}, "requirement": {"type": "string"}},
            "required": ["metric", "limit", "requirement"]}}},
        "required": ["tool", "seconds", "soakSeconds", "thresholds"]}},
    "required": ["summary", "app", "expectations", "risks", "items", "suites", "performance"]}

TEST = {"type": "object", "properties": {
    "id": {"type": "string"}, "suite": {"type": "string", "enum": list(SUITES)},
    "technique": {"type": "string", "enum": list(TECHNIQUES)},
    "requirement": {"type": "string"}, "source": {"type": "string", "enum": list(SOURCES)},
    "contract": {"type": "string"}, "quote": {"type": "string"},
    "file": {"type": "string"}, "command": {"type": "string"},
    # True: it runs against the run's shared instance of the app (`qa-run --shared`), with no start-up and no queue.
    "shared": {"type": "boolean"},
    "result": {"type": "string", "enum": ["pending", "pass", "fail"],
               "description": "Use pending for a submitted check. The harness records the observed verdict."},
    "expected": {"type": "string"}, "observed": {"type": "string"},
    # For a failing test: the smallest input or sequence that still fails, and where in the code the cause is.
    "minimal": {"type": "string"},
    "rootCause": {"type": "object", "properties": {"file": {"type": "string"}, "line": {"type": "integer"},
                                                   "why": {"type": "string"}}, "required": ["file", "line", "why"]}},
    "required": ["id", "suite", "technique", "requirement", "source", "contract", "quote", "file", "command", "shared", "result", "expected",
                 "observed", "minimal", "rootCause"]}

# A tester's report: the swarm's work report (summary, done, files, blockers, lessons, permissions) plus the tests.
RESULT_SCHEMA = {"type": "object", "properties": {
    "summary": {"type": "string"}, "done": {"type": "boolean"}, "files": _STRINGS, "blockers": _STRINGS,
    "lessons": _STRINGS, "permissions": _PERMISSIONS,
    "hypothesis": {"type": "string", "enum": ["confirmed", "refuted", "open"]},
    # What was tried, one line each, whether or not it found anything: a charter that found nothing still shows its work.
    "tried": _STRINGS,
    "tests": {"type": "array", "items": TEST},
    # Things seen that this charter did not chase: each may become a charter of the next round.
    "candidates": _STRINGS},
    "required": ["summary", "done", "files", "hypothesis", "tried", "tests", "candidates"]}

# A challenger's report: the swarm's review (accepted, notes, fixed) plus a verdict per failing test and the bugs
# that would survive the tests written.
CHALLENGE_SCHEMA = {"type": "object", "properties": {
    "accepted": {"type": "boolean"}, "notes": {"type": "string"}, "fixed": _STRINGS,
    "verdicts": {"type": "array", "items": {"type": "object", "properties": {
        "test": {"type": "string"}, "verdict": {"type": "string", "enum": ["stands", "refuted", "unsure"]},
        "why": {"type": "string"}}, "required": ["test", "verdict", "why"]}},
    "survivors": _STRINGS},
    "required": ["accepted", "notes", "fixed", "verdicts", "survivors"]}

# The lead's review of a round: what stands, what the next round digs into, and whether to stop.
EVALUATE_SCHEMA = {"type": "object", "properties": {
    "done": {"type": "boolean"}, "assessment": {"type": "string"},
    "rulings": {"type": "array", "items": {"type": "object", "properties": {
        "test": {"type": "string"}, "ruling": {"type": "string", "enum": ["stands", "rejected"]},
        "why": {"type": "string"}}, "required": ["test", "ruling", "why"]}},
    # The distinct defects behind the failing tests: several tests usually show one mistake in the code. The
    # report is read by defect, not by test (the first full run had 62 failing tests for about twenty defects).
    "defects": {"type": "array", "items": {"type": "object", "properties": {
        "title": {"type": "string"}, "severity": {"type": "string", "enum": ["high", "medium", "low"]},
        "tests": _STRINGS}, "required": ["title", "severity", "tests"]}},
    "risks": PLAN_SCHEMA["properties"]["risks"],
    "items": {"type": "array", "items": CHARTER},
    "permissions": _PERMISSIONS},
    "required": ["done", "assessment", "rulings", "defects", "risks", "items"]}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def _slug(text, limit: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:limit] or "charter"


# ─────────────────────────────── suites ───────────────────────────────────────
OPTIONAL_SUITES = ("chaos",)  # run only when a person asks for them (``suites: "auto,chaos"``, or by name)


def _suite_words(value) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,\s]+", value.strip().lower())
    return [str(v).strip().lower() for v in _list(value) if str(v).strip()]


def asked_suites(value) -> list[str] | None:
    """The suites a person named, or ``None`` when the lead decides: ``auto``, alone or with the optional suites
    the person adds to the lead's choice (``auto,chaos``). ``all`` is every suite."""
    words = _suite_words(value)
    unknown = [w for w in words if w not in SUITES and w not in ("auto", "all")]
    if unknown:
        raise ValueError(f"unknown suite(s): {', '.join(unknown)} (the suites are {', '.join(SUITES)})")
    if "all" in words:
        return list(SUITES)
    if not words or "auto" in words:
        return None
    return list(dict.fromkeys(words))


def optional_asked(value) -> set[str]:
    """The optional suites a person asked for, by name or with ``all``."""
    words = _suite_words(value)
    return {s for s in OPTIONAL_SUITES if s in words or "all" in words}


def choose_suites(value, plan: dict, *, target_url: str = "", packs: list[str] | None = None,
                  ) -> tuple[list[str], list[dict]]:
    """``(run, not_run)``: the suites this run runs, and every other suite with the reason it does not.

    A person's list wins over the lead's plan. Against a deployed target, chaos never runs (it breaks things on
    purpose) and performance runs only when a person named it. A suite that drives a web page does not run for
    an app with no page."""
    asked = asked_suites(value)
    planned = {str(_mapping(s).get("suite")): _mapping(s) for s in _list(_mapping(plan).get("suites"))}
    kind = str(_mapping(_mapping(plan).get("app")).get("kind") or "")
    run, not_run = [], []
    for suite in SUITES:
        why = ""
        if asked is not None and suite not in asked:
            why = "not asked for"
        elif target_url and suite in LOCAL_ONLY_SUITES:
            why = "chaos is local only: it is never run against a deployed target"
        elif suite in OPTIONAL_SUITES and suite not in optional_asked(value):
            # Chaos kills and restarts the app and breaks what it depends on: it adds time, and on an app that
            # can only run one instance it holds the app for everyone. The person decides.
            why = f"{suite} is optional: it runs only when asked for (suites: auto,{suite})"
        elif target_url and suite == "performance" and (asked is None or suite not in asked):
            why = "a deployed target is load-tested only when the performance suite is named"
        elif suite in PAGE_SUITES and kind in ("api", "cli", "library", "source"):
            why = f"it drives a web page, and this is a {kind}"
        elif suite in PAGE_SUITES and kind == "device" and "electron" not in (packs or []):
            why = "it drives a web page; device accessibility and visual testing is not built"
        elif asked is None:
            entry = planned.get(suite)
            if entry is None:
                why = "the lead's plan did not mention it"
            elif entry.get("run") is False:
                why = f"the lead: {str(entry.get('why') or 'not applicable').strip()}"
        (not_run.append({"suite": suite, "why": why}) if why else run.append(suite))
    return run, not_run


# ─────────────────────────────── charters ─────────────────────────────────────
def kind_of(charter: dict) -> str:
    """The charter's kind on the model ladder: its first suite, apart from every build kind."""
    suites = _list(charter.get("suites"))
    return KIND_PREFIX + (str(suites[0]) if suites else "hunt")


def stamp(charter: dict, *, origin: str, target_url: str = "") -> dict:
    """A charter as the swarm's dispatch and item workflow take it: an item with ``flow: "qa"``, its own folder,
    a ladder kind of its own and a rung by its risk (a high risk starts on the strongest model). Never kind
    ``design`` and never ``core``: both mean something else to the dispatcher."""
    cid = _slug(charter.get("id") or charter.get("title"))
    risk = str(charter.get("risk") or "medium").lower()
    techniques = [t for t in _list(charter.get("techniques")) if t in TECHNIQUES]
    if target_url:
        techniques = [t for t in techniques if t not in LOCAL_ONLY_TECHNIQUES]
    suites = [s for s in _list(charter.get("suites")) if s in SUITES] or ["functional"]
    out = {"id": cid, "title": str(charter.get("title") or cid)[:120], "brief": str(charter.get("brief") or "").strip(),
           "risk": risk if risk in ("high", "medium", "low") else "medium", "suites": suites,
           "techniques": techniques or ["scenario"], "dependsOn": _list(charter.get("dependsOn")),
           "requiredChecks": _list(charter.get("requiredChecks")),
           "risks": [str(r) for r in _list(charter.get("risks")) if str(r).strip()],
           "journeys": [str(j) for j in _list(charter.get("journeys")) if str(j).strip()],
           "from": origin, "flow": FLOW, "owns": [f"{TESTS}/{cid}"],
           "rung": TOP_RUNG if risk == "high" else (1 if risk == "medium" else 0)}
    out["kind"] = kind_of(out)
    return out


def suite_charter(suite: str, plan: dict, *, kept: int = 0) -> dict:
    """The routine charter of one suite: every QA run covers every applicable suite, whatever the lead planned."""
    reuse = (f" {kept} test(s) from earlier QA runs are kept in `{TESTS}/` and were just run: read their results "
             "in your item guide, repair one only when it tests the wrong thing, and add what is missing.") if kept else ""
    techniques = {"functional": ["scenario", "property"], "browser": ["scenario", "browser-stress"],
                  "visual": ["snapshot"], "a11y": ["axe"], "chaos": ["fault-step"], "performance": ["load"]}[suite]
    # A page is read and navigated: these tests run against the run's shared instance unless one needs its own.
    # Told only in general, testers marked 2 of 19 tests shared and the other 17 started the app each (run face0110).
    fast = (" Mark read-only tests in this suite `\"shared\": true`: they read and navigate a "
            "page. Give a test an instance of its own only when it needs a clean state.") if suite in PAGE_SUITES else ""
    return {"id": f"suite-{suite}", "title": f"{suite.capitalize()} suite", "risk": "low", "suites": [suite],
            "techniques": techniques, "brief": SUITE_TEXT[suite] + fast + reuse}


def risk_charter(risk: dict) -> dict:
    """The charter the harness adds for a high risk the lead mapped and planned nothing for."""
    files = ", ".join(f"`{f}`" for f in _list(risk.get("files"))[:6]) or "(the lead named no file)"
    return {"id": f"risk-{_slug(risk.get('id'), 30)}", "title": f"{risk.get('area')}: {risk.get('class')}"[:120],
            "risk": "high", "risks": [str(risk.get("id"))], "suites": ["functional"],
            "techniques": _techniques_for(str(risk.get("class") or "")),
            "brief": (f"The risk map says: {str(risk.get('hypothesis') or '').strip()} Where: {files}. Make it "
                      "happen, or say what you tried and why it cannot.")}


def _techniques_for(risk_class: str) -> list[str]:
    return {"concurrency": ["race", "stateful"], "state-order": ["stateful"], "error-path": ["fault-step"],
            "partial-failure": ["fault-step"], "boundary": ["boundary-sweep", "property"], "time": ["property"],
            "cache": ["stateful", "metamorphic"], "pagination": ["boundary-sweep", "property"],
            "auth": ["scenario", "property"], "resource": ["soak"], "startup": ["fault-step"],
            "migration": ["scenario"]}.get(risk_class, ["scenario", "property"])


def covers(charter: dict, risk: dict) -> bool:
    """Whether a charter attacks a risk: it lists the risk's id (``risks``), or is named after it. Naming one of
    the risk's files is not enough: in a one-file service every charter names that file, and the first plan of
    run R256 would have counted fourteen risks as tried by any one charter."""
    rid = str(risk.get("id") or "").strip().lower()
    if not rid:
        return False
    listed = {str(r).strip().lower() for r in _list(charter.get("risks"))}
    return rid in listed or _slug(rid) in (_slug(charter.get("id")), _slug(charter.get("id")).removeprefix("risk-"))


def charters(plan: dict, suites: list[str], *, target_url: str = "", kept: int = 0, restrict=False) -> list[dict]:
    """Round one's charters: the lead's, one routine charter for every suite that runs and has none of its
    own, and one for every high risk the lead mapped and left without a charter. Against a deployed target
    only the routine suite charters run: hunting writes, breaks and loads."""
    out: list[dict] = []
    seen: set[str] = set()

    def add(raw: dict, origin: str) -> None:
        item = stamp(raw, origin=origin, target_url=target_url)
        item["suites"] = [s for s in item["suites"] if s in suites]
        if not item["suites"] or item["id"] in seen:
            return
        scope_techniques(item, suites, restrict)
        seen.add(item["id"])
        out.append(item)

    if not target_url:
        for raw in _list(_mapping(plan).get("items")):
            add(_mapping(raw), "plan")
    for suite in suites:
        if not any(suite in c["suites"] for c in out):
            add(suite_charter(suite, plan, kept=kept), "suite")
    if target_url:
        return out
    for risk in _list(_mapping(plan).get("risks")):
        risk = _mapping(risk)
        if str(risk.get("risk")) == "high" and not any(covers(c, risk) for c in out):
            add(risk_charter(risk), "untried-risk")
    return out



def next_charters(review: dict, *, risks: list[dict], tried: list[dict], findings: list[dict], intermittent: list[dict],
                  survivors: list[dict], gaps: list[str], suites: list[str], target_url: str = "", restrict=False) -> list[dict]:
    """The next round's charters. The lead's own come first. Then the digging rules, each only where the lead
    left a hole: an intermittent test is chased (a test of something that must always hold and sometimes fails
    is often the race itself), a high risk nobody tried gets a charter, an open investigation gets at most one neighbour per confirmed defect
    (bugs cluster), and a bug a challenger says would survive the tests written gets one."""
    if target_url:
        return []
    out: list[dict] = []
    seen: set[str] = {str(t.get("id")) for t in tried}

    def add(raw: dict, origin: str) -> None:
        item = stamp(raw, origin=origin)
        item["suites"] = [s for s in item["suites"] if s in suites]
        if not item["suites"] or item["id"] in seen:
            return
        scope_techniques(item, suites, restrict)
        seen.add(item["id"])
        out.append(item)

    for raw in _list(_mapping(review).get("items")):
        add(_mapping(raw), "lead")
    for t in intermittent[:MAX_INTERMITTENT_CHARTERS]:
        tid = str(t.get("id"))
        if not any(tid in str(c.get("brief")) for c in out):
            add({"id": f"intermittent-{_slug(tid, 28)}", "title": f"Explain the intermittent test {tid}", "risk": "high",
                 "suites": [str(t.get("suite") or "functional")], "techniques": ["race", "stateful"],
                 "brief": (f"The test `{tid}` (`{t.get('command')}`) failed {t.get('runs')} of its runs on fresh "
                           "copies of the code. It tests: {t.get('requirement')}. Something "
                           "that must always hold and sometimes does not is usually a race in the code under test. "
                           "Find it: make a test that fails every time (more clients, more repetitions, a forced "
                           "order), name the lines that race, or show the test itself is wrong and repair it.")},
                f"intermittent:{tid}")
    everything = out + tried
    for risk in risks:
        risk = _mapping(risk)
        if str(risk.get("risk")) == "high" and not any(covers(c, risk) for c in everything):
            add(risk_charter(risk), "untried-risk")
    # Five counterexamples to one defect once scheduled five more investigations
    # even after the lead had closed the round. Preserve the findings in the
    # report and send only open, independent investigations to the graph.
    confirmed = {str(f["id"]): f for f in findings
                 if f.get("status", "confirmed") == "confirmed" and review.get("done") is not True}
    for defect in group_defects(list(confirmed.values()), _list(review.get("defects"))):
        fid = defect["tests"][0]
        f = confirmed[fid]
        if not any(tid in str(c.get("brief")) for c in out for tid in defect["tests"]):
            cause = _mapping(f.get("rootCause"))
            add({"id": f"near-{_slug(fid, 30)}", "title": f"Neighbours of {fid}", "risk": "high",
                 "suites": [str(f.get("suite") or "functional")], "techniques": [str(f.get("technique") or "scenario")],
                 "brief": (f"`{fid}` is a confirmed defect: {f.get('observed')} (cause: {cause.get('file')}:"
                           f"{cause.get('line')}, {cause.get('why')}). Bugs cluster. Look for the same mistake in "
                           "the code beside it and in every other place that does the same job, and try the same "
                           "flow under a different fault, size or order.")}, f"neighbour:{fid}")
    for s in survivors:
        add({"id": f"survivor-{_slug(s.get('text'), 30)}", "title": "A bug the tests written would not catch",
             "risk": "high", "suites": [str(s.get("suite") or "functional")], "techniques": ["property", "stateful"],
             "brief": (f"The challenger of `{s.get('item')}` names a bug its tests would let through: {s.get('text')} "
                       "Write the test that would catch it, and run it.")}, f"survivor:{s.get('item')}")
    if gaps and not any("never run" in str(c.get("brief")) for c in out):
        listed = "\n".join(f"- {g}" for g in gaps[:12])
        add({"id": f"gap-{len(tried) + len(out)}", "title": "Code no test has run", "risk": "medium",
             "suites": ["functional"], "techniques": ["scenario", "fault-step"],
             "brief": ("These parts of the code were never run by any test, error handling first:\n" + listed +
                       "\nReach each one from outside (the request, the fault or the input that leads there) and "
                       "check what it does.")}, "coverage-gap")
    return out


# ───────────────────────────── the item workflow ──────────────────────────────
def item_guide(charter: dict, *, kept_results: str = "", gaps: list[str] | None = None, target_url: str = "") -> str:
    """What a tester is told about its own charter beyond the brief: its folder, its techniques, the kept tests'
    results and the code nothing has run yet."""
    cid = str(charter.get("id"))
    parts = [f"YOUR CHARTER `{cid}` ({charter.get('risk')} risk; suites: {', '.join(_list(charter.get('suites')))}; "
             f"techniques to reach for: {', '.join(_list(charter.get('techniques')))}). Your tests go in "
             f"`{TESTS}/{cid}/` and nowhere else. Ignore any other suggested output paths. Leave the registry to the harness."]
    if charter.get("requiredChecks"):
        parts.append("Required local test IDs (one directly observed assertion per ID, use verbatim): "
                     + ", ".join(charter["requiredChecks"]))
    if target_url:
        parts.append(f"THE TARGET IS A DEPLOYED ENVIRONMENT: {target_url}. Read and navigate; never load it, never "
                     "inject a fault, never write data you cannot name and remove.")
    if kept_results:
        parts.append("TESTS KEPT FROM EARLIER QA RUNS, as they ran just now:\n" + kept_results)
    if gaps:
        parts.append("CODE NO TEST HAS RUN YET (error handling first):\n" + "\n".join(f"- {g}" for g in gaps[:10]))
    return "\n\n".join(parts)


def challenge_focus(charter: dict) -> str:
    risk = str(charter.get("risk") or "")
    return (f"THIS IS A QA CHARTER ({risk} risk), and you are its challenger. " +
            ("It is a routine suite charter: judge whether the suite's tests are real tests of stated behaviour."
             if str(charter.get("from")) == "suite" else
             "Its hypothesis was that the code breaks in a specific way: judge whether the tester really tried to "
             "break it, or stopped at the first green run."))


def prep(charter: dict, *, review_top: int) -> dict:
    """What ``swarm_item_prep`` changes for a QA charter: the tester's and the challenger's prompts and schemas,
    no narrowed write area (a tester builds and installs in the tree; only ``.cc/qa`` is ever committed). The challenger's rung comes from the review ladder's outcomes
    for this kind of charter (common/rung_policy.py), like any reviewer's: pinned to the top review rung, QA
    challengers and product skeptics cost $153 over 149 sessions of 5 to 7 turns (2026-11-26)."""
    # A reused plan can suggest a previous charter's folder. Bind each submission
    # to the current assignment, independently of other testers running beside it.
    schema = json.loads(json.dumps(RESULT_SCHEMA))
    props = schema["properties"]["tests"]["items"]["properties"]
    folder = re.escape(TESTS) + "/" + str(charter["id"]) + "/"
    props["file"]["pattern"] = "^" + folder
    if charter.get("requiredChecks"):
        props["id"]["enum"] = list(dict.fromkeys(charter["requiredChecks"]))
    return {"templateKey": "qa_work", "reviewTemplateKey": "qa_challenge", "workSchema": schema,
            "reviewSchema": CHALLENGE_SCHEMA, "writeRoots": []}


MANIFEST = "tests.json"  # in a charter's folder: its tests, kept by its tester as it works


def read_manifest(work: str, charter: str) -> list[dict]:
    """A charter's tests as its tester recorded them on disk (``.cc/qa/tests/<charter>/tests.json``): what the
    harness runs. A session's last message is not where tests live: one cut off at its cap, or one whose last
    message answered a teammate, reported no test for files it had written and run (QA run R051: five of six
    charters, one test left for the harness to run)."""
    try:
        with open(os.path.join(work, TESTS, _slug(charter), MANIFEST), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    rows = data.get("tests") if isinstance(data, dict) else data
    entries = [_mapping(t) for t in _list(rows) if _mapping(t).get("id")]
    # The restored QA branch can have a tests.json from another run in the same charter folder.
    # Those obligations already enter through the kept registry, never through the current tester.
    try:
        with open(os.path.join(work, ".cc-cache", "qa-inherited.json"), encoding="utf-8") as fh:
            inherited = json.load(fh).get(charter, [])
    except FileNotFoundError:
        inherited = []
    return [test for test in entries if test not in inherited]


def merged_tests(manifest: list[dict], reported: list[dict], *, every: bool = False) -> list[dict]:
    """The manifest's tests, each with whatever the final report says about it; then tests only the report names.
    The harness runs the first ``MAX_TESTS_PER_CHARTER``; ``every`` returns the rest too (to name what was not run)."""
    out: dict[str, dict] = {str(t.get("id")): dict(t) for t in manifest}
    for t in map(_mapping, reported):
        key = str(t.get("id"))
        out[key] = {**out.get(key, {}), **{k: v for k, v in t.items() if v not in (None, "", [], {})}}
    return list(out.values()) if every else list(out.values())[:MAX_TESTS_PER_CHARTER]


def release_problem(result: dict) -> str:
    """Why the harness does not accept a charter's report, whatever its challenger said ("" when it does)."""
    result = _mapping(result)
    if not _list(result.get("tests")) and not [t for t in _list(result.get("tried")) if str(t).strip()]:
        return ("the charter returned no test and did not say what it tried: a charter that finds nothing still "
                "shows what it tried and why the hypothesis failed")
    return ""


def report_extras(result: dict, challenge: dict, manifest: list[dict] | None = None) -> dict:
    """What a charter's report on the board carries beyond a build item's: its tests and the challenger's verdicts."""
    result, challenge = _mapping(result), _mapping(challenge)
    issues = []
    for rows, key in ((manifest or [], "id"), (_list(result.get("tests")), "id"),
                      (_list(challenge.get("verdicts")), "test")):
        ids = [str(_mapping(row).get(key) or "") for row in rows]
        issues.extend(f"duplicate {key} {name}" for name in set(ids) if ids.count(name) > 1)
    return {"flow": FLOW, "idIssues": sorted(set(issues)), "hypothesis": result.get("hypothesis") or "open", "tried": _list(result.get("tried")),
            "tests": merged_tests(manifest or [], _list(result.get("tests"))),
            # Tests past the cap are named, never dropped unseen: a charter of 19 tests had 7 never run and nothing
            # said so (QA run R240); the measurement tells the lead (swarm/qa.py qa_measure).
            "overflow": [str(t.get("id")) for t in merged_tests(manifest or [], _list(result.get("tests")), every=True)
                         [MAX_TESTS_PER_CHARTER:]],
            "candidates": _list(result.get("candidates")),
            "verdicts": [_mapping(v) for v in _list(challenge.get("verdicts"))],
            "survivors": [str(s) for s in _list(challenge.get("survivors")) if str(s).strip()]}


# ─────────────────────────────── tests ────────────────────────────────────────
_SCRIPT = re.compile(r"\.cc/qa/tests/([A-Za-z0-9_.-]+)/[A-Za-z0-9_./-]+\.(mjs|cjs|js|sh|py)")


_RUNNER = re.compile(r"^\s*(?:\S*/)?qa-run\s+(?:--(?:shared|tree)\s+|--(?:label|seconds|result)\s+\S+\s+)*--\s+")


def inner_command(command) -> str:
    """A test's command as it runs INSIDE the copy. A tester that reports the line it typed
    (``.cc-cache/bin/qa-run -- node …``) is not asking for the runner to start the runner: both tests the harness
    ran in QA run R007 died on "could not start '.cc-cache/bin/qa-run'" inside the copy, which has none."""
    return _RUNNER.sub("", str(command or "")).strip()


def is_shared(test: dict, app: dict | None = None) -> bool:
    """Whether a test runs against the run's shared instance of the app (``qa-run --shared``): its entry says
    so, or the command its tester reported did."""
    from .qa_run import source_only
    if source_only(app or {}):
        return False
    test = _mapping(test)
    return test.get("shared") is True or bool(re.match(r"^\s*(?:\S*/)?qa-run\s[^\n]*?--shared\s", str(test.get("command") or "")))


def submitted_test(test, charter, work):
    """A charter binds a test to its script. A sample application command is not a test selector."""
    from common import check_execution
    test = {**test, "command": inner_command(test.get("command"))}
    try:
        argv = check_execution.check_argv(test["command"])
    except ValueError:
        argv = []
    files = [arg for arg in argv if _SCRIPT.fullmatch(arg) and arg.startswith(f"{TESTS}/{charter}/")]
    script = str(test.get("file") or "")
    if len(files) == 1 and not _SCRIPT.fullmatch(script):
        candidate = {**test, "file": files[0]}
    elif (_SCRIPT.fullmatch(script) and script.endswith((".js", ".cjs", ".mjs"))
          and not any("/qa/tests/" in a for a in argv)
          and "/qa/tests/" not in test["command"]):
        # A tester sometimes supplies the product invocation it put *inside*
        # the test. Compile the Node adapter from the submitted script. Never
        # guess between two different selectors or execute a product-only argv.
        candidate = {**test, "command": "node " + script}
    else:
        return test
    return test if script_problem(candidate, charter, work) else candidate


def script_problem(test: dict, charter: str, work: str) -> str:
    """Why a test cannot be run by the harness ("" when it can): its script is a file in its own charter's
    folder, and its command is one argv line that names that script."""
    raw = str(test.get("file") or "")
    if "\n" in raw:
        return "its `file` holds a script's content, not the path of the script"
    script = os.path.normpath(raw).replace(os.sep, "/")
    m = _SCRIPT.fullmatch(script)
    if not m or m.group(1) != charter or ".." in script.split("/"):
        return f"its script `{script}` is not a file under `{TESTS}/{charter}/`"
    if not os.path.realpath(os.path.join(work, script)).startswith(os.path.realpath(os.path.join(work, TESTS, charter)) + os.sep):
        return "its script resolves outside the charter"
    if not os.path.isfile(os.path.join(work, script)):
        return f"its script `{script}` is not in the tree"
    from common import check_execution
    try:
        argv = check_execution.check_argv(str(test.get("command") or ""))
    except ValueError as e:
        return f"its command cannot be run: {e}"
    if sum("/qa/tests/" in a for a in argv) != 1 or script not in [os.path.normpath(a).replace(os.sep, "/") for a in argv]:
        return f"its command does not run its script `{script}`"
    return ""


# Exit codes that say "this test tested nothing": the kit's and the runner's (the app did not start, there was no
# snapshot), and the shell's for a command that does not exist. Such a run counts for nothing either way.
NOT_RUN_CODES = (69, 127)


def _ran(runs: list[dict]) -> list[dict]:
    from common import check_outcomes as verification
    return [r for r in runs if r.get("attempt") and not verification.blocked(r) and not r.get("stalled")
            and (r.get("kind"), r.get("exitCode"), r.get("outcome")) in (
                ("pass", 0, "PASS"), ("assertion", 1, "ASSERTION_FAILED"))]


def classify(test: dict, runs: list[dict], verdict: str = "", ruling: str = "") -> str:
    """One test's place in the report, from its runs on fresh copies of the snapshot through the runner: its tester's
    and challenger's, or the harness's when nobody ran this version of it (no QA on QA, 2026-12-04):

    * ``passed``: it never failed;
    * ``confirmed``: it failed every time;
    * ``intermittent``: it failed at least once and passed at least once. Never noise: a requirement that must
      always hold and sometimes does not is a defect until someone shows the test is wrong;
    * ``disputed``: it fails, and its challenger says it is not a defect (the lead's ruling settles it: a
      rejected finding is ``withdrawn``);
    * ``not_reproduced``: its tester says it fails and it passed every time;
    * ``unrunnable``: it never ran: its script stalled every time, or its app never started."""
    ran = _ran(runs)
    if not ran:
        return "unrunnable"
    failed = sum(1 for r in ran if r.get("exitCode") not in (0, None))
    if failed == 0:
        if ruling == "rejected":
            return "withdrawn"
        if len(ran) != len(runs):
            return "unrunnable"
        return "not_reproduced" if str(test.get("result")) == "fail" else "passed"
    if ruling == "rejected":
        return "withdrawn"
    if verdict in ("refuted", "unsure") and ruling != "stands":
        return "disputed"
    if len(ran) != len(runs):
        return "partial"
    return "confirmed" if failed == len(ran) else "intermittent"


def challenger_held(verdicts: dict, statuses: dict) -> bool | None:
    """Whether a charter's challenger judged its tests right, by the harness's own runs of them (None when none of
    its verdicts can be judged): a test it said ``stands`` the harness must have seen fail, and one it ``refuted``
    the harness must have seen pass. A refuted test that fails stays the lead's call, and ``unsure`` claims
    nothing. This is the evidence the review ladder climbs on (common/rung_policy.py): pinned to the top rung,
    challengers cost QA run R077 a fifth of its spend for verdicts no one checked."""
    right = wrong = 0
    for tid, verdict in verdicts.items():
        status = statuses.get(tid)
        if verdict == "stands" and status in ("confirmed", "intermittent", "not_reproduced"):
            right, wrong = right + (status != "not_reproduced"), wrong + (status == "not_reproduced")
        elif verdict == "refuted" and status in ("passed", "not_reproduced"):
            right += 1
    return None if right + wrong == 0 else wrong == 0


def runs_text(runs: list[dict]) -> str:
    ran = _ran(runs)
    return f"{sum(1 for r in ran if r.get('exitCode') not in (0, None))} of {len(ran)} runs"


def perf_verdict(runs: list[dict], thresholds: list[dict], baseline: dict | None, *, host: str) -> dict:
    """What the harness's own load runs say: the median of each number, and whether it is a finding. A result is
    a finding only when EVERY run breaches a limit the request or spec states, or when the median is worse than
    the baseline measured on this same machine by more than ``PERF_REGRESSION``. Anything else is a measurement."""
    def median(key: str) -> float | None:
        values = sorted(float(r[key]) for r in runs if isinstance(r.get(key), (int, float)))
        return values[len(values) // 2] if values else None
    keys = {"p50_ms": "p50", "p95_ms": "p95", "p99_ms": "p99", "rps": "rps", "error_rate": "errorRate"}
    numbers = {name: median(key) for name, key in keys.items()}
    breaches = []
    for t in thresholds:
        metric, limit = str(t.get("metric")), float(t.get("limit") or 0)
        key = keys.get(metric)
        seen = [float(r[key]) for r in runs if key and isinstance(r.get(key), (int, float))]
        worse = (lambda v: v < limit) if metric == "rps" else (lambda v: v > limit)
        if seen and len(seen) == len(runs) and all(worse(v) for v in seen):
            breaches.append({"metric": metric, "limit": limit, "seen": seen, "requirement": t.get("requirement") or ""})
    regressions, compared = [], False
    if baseline and baseline.get("host") == host:
        compared = True
        for metric in ("p95_ms", "p99_ms"):
            was, now = _mapping(baseline.get("numbers")).get(metric), numbers.get(metric)
            if was and now and now > was * (1 + PERF_REGRESSION):
                regressions.append({"metric": metric, "was": was, "now": now})
    return {"numbers": numbers, "breaches": breaches, "regressions": regressions, "compared": compared,
            "finding": bool(breaches or regressions), "runs": len(runs)}


# ─────────────────────────────── the report ───────────────────────────────────
def verdict(findings: list[dict], not_run: list[dict]) -> str:
    """``QA_FINDINGS`` when anything stands; ``QA_INCOMPLETE`` when a suite that should have run could not
    (``blocked``: its tool is missing, the app could not be prepared, the ceiling was reached); else
    ``QA_PASSED``. A suite nobody asked for, or that does not apply to this code, is not a gap."""
    if any(f.get("status") in ("confirmed", "intermittent", "partial", "disputed") for f in findings):
        return "QA_FINDINGS"
    return "QA_INCOMPLETE" if any(n.get("blocked") for n in not_run) else "QA_PASSED"


FIX_REQUEST = "Fix the defects a QA run found in this code"
MAX_FIX_DEFECTS = 40


def fixable(report):
    """Unsettled expectations remain in exports and the report, outside automatic repair."""
    report = _mapping(report)
    findings = {str(f.get("id")): _mapping(f) for f in _list(report.get("findings"))
                if f.get("status") not in ("disputed", "partial")}
    defects = [{**d, "tests": [t for t in d.get("tests", []) if t in findings]}
               for d in _list(report.get("defects")) if any(t in findings for t in d.get("tests", []))]
    return findings, defects


def fix_request(report: dict, run: str = "") -> str:
    """A QA report as the request of a build run that fixes what it found ("" when it found nothing): every defect
    with its cause, the requirement it breaks, and the tests that show it and prove the fix. QA itself changes no
    code and starts no fix: a person starts this, from the report."""
    findings, defects = fixable(report)
    if not findings or not defects:
        return ""
    one = lambda text, n=400: " ".join(str(text or "").split())[:n]  # noqa: E731
    out = [f"{FIX_REQUEST}" + (f" (QA run {run[:8]})" if run else "") + f": {len(defects)} defect(s), shown by "
           f"{len(findings)} failing test(s). This branch holds the code QA tested and QA's own folder, `.cc/qa/`: its "
           "tests, its report (`.cc/qa/report.md`) and its baselines.", "",
           "Fix the product code. An agent never changes, weakens or deletes a QA test to make it pass; if it finds a test "
           "wrong, it says so in its report with the proof and leaves it.", "",
           "A QA TEST CAN BE WRONG. You, the lead, in your round review, may remove a test from `.cc/checks.json` when you "
           "have shown it fails while its requirement holds (it throws whatever the result, or it compares against a "
           "screenshot of the broken page). Name each test you remove and its proof in your assessment; leave its script "
           "where it is, for QA. Never remove a test that fails because the product is still wrong. A run that keeps a "
           "test that cannot pass never ends DELIVERED.", "", "Defects, most severe first:"]
    for n, d in enumerate(defects[:MAX_FIX_DEFECTS], 1):
        mine = [findings[t] for t in map(str, _list(d.get("tests"))) if t in findings]
        first = mine[0] if mine else {}
        cause = _mapping(first.get("rootCause"))
        out.append(f"{n}. [{d.get('severity') or 'medium'}] {one(d.get('title'))}")
        if d.get("cause"):
            out.append(f"   Cause: {d.get('cause')}" + (f": {one(cause.get('why'), 300)}" if cause.get("why") else ""))
        if first.get("requirement"):
            out.append(f"   Requirement: {one(first.get('requirement'), 300)} ({first.get('source') or 'stated'})")
        if first.get("observed"):
            out.append(f"   Observed: {one(first.get('observed'), 300)}")
        out.append("   Failing tests: " + "; ".join(f"`{one(inner_command(f.get('command')), 160)}`" for f in mine[:6])
                   + (f" and {len(mine) - 6} more (see the report)" if len(mine) > 6 else ""))
    if len(defects) > MAX_FIX_DEFECTS:
        out.append(f"... and {len(defects) - MAX_FIX_DEFECTS} more in `.cc/qa/report.md`.")
    out += ["", "THIS IS A FIX RUN, NOT A NEW SYSTEM. The design of this code stands: write no design documents, form no "
            "design team and write no spec. Read the code at each cause, plan the fixes, and start building within "
            "minutes: ONE ITEM PER DEFECT, all in parallel, even when several are in the same file (each item names the "
            "function or the lines it changes; the agents share one tree and see each other's edits). One item for all the "
            "defects is done one after another by one agent: the round lasts as long as all of them together. Change an "
            "interface only where a fix requires it. (A run that fixed nine defects in one 300-line file spent 38 of its 48 minutes on a "
            "three-architect design, a TLA+ model and ten new checks before any fix was written.)", "",
            "ACCEPTANCE CHECKS: QA's failing tests ARE the checks. List one check per failing test above, with "
            "`command` `.cc-cache/bin/qa-run --tree -- <the test's command>` and `file` the test's script (it exists: "
            "nothing is authored), and no `fixCommand`: that command is the target that proves the fix. Write no other "
            "check.", "",
            "How a fix is proven: each failing test is a script under `.cc/qa/tests/`; read it for what it drives. Do not "
            "run it yourself: the harness runs the named check for the fix and records its result (`qa-run --tree` makes a "
            "fresh copy of the tree, starts the app the way `.cc/qa/app.json` says and runs the test), and a test that "
            "still fails comes back with its output. Make every test listed above pass, keep passing every test in "
            "`.cc/qa/suites.json` that passes today, and make these tests part of your acceptance checks. When this run "
            "is done, a new QA run on its branch runs them all again."]
    return "\n".join(out)


def suite_counts(results: list[dict], defects: list[dict]) -> dict[str, dict]:
    """Per suite, what the harness's own runs showed: ``{suite: {tests, passed, failing, disputed, unrunnable,
    defects}}``. ``failing`` is confirmed plus intermittent; ``defects`` is how many distinct defects have a
    failing test in the suite (one defect can show in several suites)."""
    out: dict[str, dict] = {}
    suite_of = {}
    for r in map(_mapping, results):
        suite = str(r.get("suite") or "")
        if not suite or r.get("status") == "withdrawn":
            continue
        row = out.setdefault(suite, {"tests": 0, "passed": 0, "failing": 0, "disputed": 0, "unrunnable": 0, "defects": 0})
        row["tests"] += 1
        status = str(r.get("status"))
        key = {"passed": "passed", "confirmed": "failing", "intermittent": "failing", "partial": "failing", "disputed": "disputed"}.get(status, "unrunnable")
        row[key] += 1
        suite_of[str(r.get("id"))] = suite
    for d in map(_mapping, defects):
        for suite in {suite_of[t] for t in map(str, _list(d.get("tests"))) if t in suite_of}:
            out[suite]["defects"] += 1
    return out


def _cell(value) -> str:
    """One CSV cell. A spreadsheet runs a cell that starts with ``=``, ``+``, ``-`` or ``@`` as a formula, and a
    finding quotes whatever the code under test printed: such a cell is written as text."""
    text = " ".join(str(value if value is not None else "").split())
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def export_csv(report: dict, what: str) -> str:
    """The report's defects (``what="defects"``: one row a defect) or its failing tests (``"findings"``: one row
    a test, with the defect it belongs to) as CSV, for sharing outside the console."""
    import csv
    import io
    report = _mapping(report)
    findings = {str(f.get("id")): _mapping(f) for f in _list(report.get("findings"))}
    defects = [_mapping(d) for d in _list(report.get("defects"))]
    out = io.StringIO()
    w = csv.writer(out)
    if what == "defects":
        w.writerow(["#", "Severity", "Defect", "Cause (file:line)", "Suites", "Failing tests", "Test ids", "Requirement", "Reproduce"])
        for n, d in enumerate(defects, 1):
            mine = [findings[t] for t in map(str, _list(d.get("tests"))) if t in findings]
            first = mine[0] if mine else {}
            w.writerow([n, _cell(d.get("severity")), _cell(d.get("title")), _cell(d.get("cause")),
                        _cell(", ".join(sorted({str(f.get("suite")) for f in mine if f.get("suite")}))), len(_list(d.get("tests"))),
                        _cell("; ".join(map(str, _list(d.get("tests"))))), _cell(first.get("requirement")),
                        _cell(".cc-cache/bin/qa-run -- " + str(first.get("command") or "") if first else "")])
        return out.getvalue()
    defect_of = {str(t): (n, d) for n, d in enumerate(defects, 1) for t in _list(d.get("tests"))}
    w.writerow(["Test id", "Status", "Suite", "Technique", "Defect #", "Defect", "Severity", "Requirement", "Stated in", "Expected",
                "Observed", "Runs failed", "Smallest case", "Cause file", "Cause line", "Why", "Challenger", "Reproduce", "Charter", "Round"])
    for fid, f in findings.items():
        n, d = defect_of.get(fid, ("", {}))
        cause = _mapping(f.get("rootCause"))
        w.writerow([_cell(fid), _cell(f.get("status")), _cell(f.get("suite")), _cell(f.get("technique")), n, _cell(d.get("title")),
                    _cell(d.get("severity")), _cell(f.get("requirement")), _cell(f.get("source")), _cell(f.get("expected")),
                    _cell(f.get("observed")), _cell(f.get("runsText")), _cell(f.get("minimal")), _cell(cause.get("file")),
                    _cell(cause.get("line")), _cell(cause.get("why")),
                    _cell(" ".join(x for x in (str(f.get("verdict") or ""), str(f.get("challenge") or "")) if x)),
                    _cell(".cc-cache/bin/qa-run -- " + str(f.get("command") or "")), _cell(f.get("item")), _cell(f.get("round"))])
    return out.getvalue()


def group_defects(findings: list[dict], named: list[dict]) -> list[dict]:
    """The findings as distinct defects: ``[{title, severity, cause, tests: [ids]}]``. The lead's own grouping
    comes first (it names each defect and lists the tests that show it); every finding it left out is grouped
    with the others that name the same line of the code as their cause, so no failing test is dropped from
    the report and none is listed twice."""
    by_id = {str(f.get("id")): f for f in findings}
    used: set[str] = set()
    out = []
    for d in named:
        d = _mapping(d)
        tests = []
        for t in _list(d.get("tests")):
            fid = str(t) if str(t) in by_id else ""
            if fid and fid not in used:
                used.add(fid)
                tests.append(fid)
        if tests:
            out.append({"title": str(d.get("title") or tests[0]).strip(), "tests": tests,
                        "severity": str(d.get("severity") or "medium"), "cause": _cause(by_id[tests[0]])})
    rest: dict[str, list[str]] = {}
    for fid, f in by_id.items():
        if fid not in used:
            rest.setdefault(_cause(f) or fid, []).append(fid)
    for cause, tests in rest.items():
        first = by_id[tests[0]]
        out.append({"title": str(first.get("observed") or first.get("requirement") or tests[0])[:160], "tests": tests,
                    "severity": "medium", "cause": _cause(first)})
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda d: (order.get(d["severity"], 1), -len(d["tests"])))


def _cause(finding: dict) -> str:
    cause = _mapping(finding.get("rootCause"))
    return f"{cause.get('file')}:{cause.get('line')}" if cause.get("file") else ""


def summary_line(report: dict) -> str:
    counts = _mapping(report.get("counts"))
    failing = sum(int(counts.get(k) or 0) for k in ("confirmed", "intermittent", "partial", "disputed"))
    defects = len(_list(report.get("defects")))
    parts = [f"{counts.get(k, 0)} {k.replace('_', ' ')}" for k in ("confirmed", "intermittent", "partial", "disputed") if counts.get(k)]
    found = (f"{defects} defect{'s' if defects != 1 else ''} ({', '.join(parts)} failing test{'s' if failing != 1 else ''})"
             if defects else ", ".join(parts) if parts else "no findings")
    if report.get("gaps"):
        found += f", {len(report['gaps'])} unresolved"
    ran = ", ".join(_list(report.get("suitesRun"))) or "no suite"
    return f"{report.get('verdict')}: {found}; {counts.get('passed', 0)} test(s) passed; suites run: {ran}"


def render(report: dict) -> str:
    """The report as a person reads it (``.cc/qa/report.md``)."""
    out = ["# QA report", "", summary_line(report), ""]
    if report.get("required"):
        out += ["## Required checks", "", "| ID | Decision |", "|---|---|"]
        for tid in report["required"]:
            status = report.get("decisions", {}).get(tid, {}).get("status", "missing")
            out.append(f"| `{tid}` | {status} |")
        out.append("")
    for path in report.get('keptEvidence', []):
        out.append(f"![Previously saved test: {path.split('/')[-2]}]({path.removeprefix(ROOT + '/')})")
    if report.get("target"):
        out += [f"Tested against the deployed target {report['target']}.", ""]
    not_run = _list(report.get("suitesNotRun"))
    if not_run:
        out += ["## Suites not run", ""] + [f"- **{n.get('suite')}**: {n.get('why')}" for n in not_run] + [""]
    defects = _list(report.get("defects"))
    if defects:
        out += ["## Defects", ""]
        for n, d in enumerate(defects, start=1):
            out += [f"{n}. **{d.get('title')}** ({d.get('severity')}"
                    + (f"; `{d.get('cause')}`" if d.get("cause") else "") + f"): {', '.join(f'`{t}`' for t in _list(d.get('tests')))}"]
        out += ["", "Each failing test is described below.", ""]
    for status, title in (("confirmed", "Confirmed findings"), ("intermittent", "Intermittent findings"),
                          ("partial", "Findings with missing evidence"), ("disputed", "Disputed findings")):
        found = [f for f in _list(report.get("findings")) if f.get("status") == status]
        if not found:
            continue
        out += [f"## {title}", ""]
        for f in found:
            cause = _mapping(f.get("rootCause"))
            out += [f"### {f.get('id')} ({f.get('suite')}, {f.get('technique')})", "",
                    f"- **Requirement** ({f.get('source')}): {f.get('requirement')}",
                    f"- **Expected:** {f.get('expected')}", f"- **Observed:** {f.get('observed')}",
                    f"- **Runs:** failed {f.get('runsText') or runs_text(_list(f.get('runs')))}",
                    f"- **Reproduce:** `{f.get('command')}` (through `.cc-cache/bin/qa-run`)"]
            if f.get("minimal"):
                out.append(f"- **Smallest case:** {f.get('minimal')}")
            if cause.get("file"):
                out.append(f"- **Cause:** `{cause.get('file')}:{cause.get('line')}` {cause.get('why')}")
            if f.get("challenge"):
                out.append(f"- **Challenger:** {f.get('challenge')}")
            if f.get("ruling"):
                out.append(f"- **Lead:** {f.get('ruling')}")
            for e in _list(f.get("evidence")):
                if isinstance(e, str) and re.fullmatch(r"\.cc/qa/evidence/[\w-]+/browser-failure\.png", e):
                    out.append(f"![Browser at failure]({e.removeprefix(ROOT + '/')})")
                else:
                    out.append(f"- Evidence: `{e}`")
            out.append("")
    perf = _mapping(report.get("performance"))
    if perf.get("numbers"):
        n = perf["numbers"]
        out += ["## Performance", "",
                f"Median of {perf.get('runs')} runs on {perf.get('host')} (load average {perf.get('load')}): "
                f"p50 {n.get('p50_ms')} ms, p95 {n.get('p95_ms')} ms, p99 {n.get('p99_ms')} ms, "
                f"{n.get('rps')} requests/s, error rate {n.get('error_rate')}.",
                ("Compared with the baseline measured on this machine." if perf.get("compared")
                 else "No comparison: there is no baseline from this machine yet."), ""]
    signals = _list(report.get("signals"))
    if signals:
        out += ["## Signals on tests that passed", ""] + [f"- {s}" for s in signals[:20]] + [""]
    leads = [_mapping(x) for x in _list(report.get("leads"))]
    if leads:
        out += ["## Where a next QA run would dig", "",
                "Charters this run did not take on: the last round's proposals, and charters its budget did not pay "
                "for. Leads for another run.", ""]
        out += [f"- `{x.get('id')}`: {x.get('title')}" + (f" ({x.get('why')})" if x.get("why") else "") for x in leads[:15]] + [""]
    notes = _list(report.get("notes"))
    if notes:
        out += ["## Notes", ""] + [f"- {s}" for s in notes[:20]] + [""]
    return "\n".join(out).rstrip() + "\n"


# ─────────────────────────────── coverage as a map ────────────────────────────
_ERRORISH = re.compile(r"catch|error|throw|reject|status|\b[45]\d\d\b|fail|invalid|missing|too large", re.I)


def uncovered_lines(report: dict, rel_of, read_source) -> dict[str, set[int]]:
    """One run's V8 coverage (the file Node writes for ``NODE_V8_COVERAGE``) as, per source file of the code
    under test, the line numbers no byte of which ran. ``rel_of(url)`` gives a script's path in the code under
    test ("" for anything else: node's own modules, dependencies, the test); ``read_source(rel)`` its text."""
    out: dict[str, set[int]] = {}
    for script in _list(_mapping(report).get("result")):
        rel = rel_of(str(_mapping(script).get("url") or ""))
        text = read_source(rel) if rel else None
        if not text:
            continue
        ran = [False] * (len(text) + 1)
        for fn in _list(script.get("functions")):
            # Ranges are nested, outer first: an inner range's count replaces its parent's for its own bytes.
            for r in _list(_mapping(fn).get("ranges")):
                start, end = max(int(r.get("startOffset") or 0), 0), min(int(r.get("endOffset") or 0), len(text))
                ran[start:end] = [int(r.get("count") or 0) > 0] * max(end - start, 0)
        lines, offset = set(), 0
        for number, line in enumerate(text.split("\n"), start=1):
            body = line.strip()
            code = [i for i, ch in enumerate(line) if not ch.isspace()]
            if body and not body.startswith(("//", "*", "/*", "#")) and body not in ("}", "});", "},", "{", ");", "else {", "} else {") \
                    and not any(ran[offset + i] for i in code):
                lines.add(number)
            offset += len(line) + 1
        out[rel] = lines
    return out


def merge_uncovered(state: dict, runs: list[dict[str, set[int]]]) -> dict:
    """``{file: [lines no run has executed]}`` across every run so far: a line leaves the map the first time any
    test runs it."""
    merged = {rel: set(lines) for rel, lines in _mapping(state).items()}
    for run in runs:
        for rel, lines in run.items():
            merged[rel] = (merged[rel] & lines) if rel in merged else set(lines)
    return {rel: sorted(lines) for rel, lines in merged.items()}


def coverage_gaps(state: dict, read_source, *, limit: int = 20) -> list[str]:
    """The code no test has run, as the lead and the testers read it: ``file:first-last: the first line``.
    Error handling comes first (that is where untested code hides defects), then the longest stretches."""
    gaps = []
    for rel, lines in sorted(_mapping(state).items()):
        text = (read_source(rel) or "").split("\n")
        run: list[int] = []
        for n in list(lines) + [None]:
            if run and (n is None or n != run[-1] + 1):
                body = "\n".join(text[run[0] - 1:run[-1]])
                first = next((line.strip() for line in text[run[0] - 1:run[-1]] if line.strip()), "")
                gaps.append((0 if _ERRORISH.search(body) else 1, -len(run),
                             f"{rel}:{run[0]}" + (f"-{run[-1]}" if run[-1] != run[0] else "") + f": {first[:140]}"))
                run = []
            if n is not None:
                run.append(n)
    return [text for _error, _size, text in sorted(gaps)][:limit]
