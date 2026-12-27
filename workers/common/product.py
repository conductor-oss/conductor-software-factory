"""Product: a swarm that decides what should be built, and why (docs/PRODUCT.md).

Build (`swarm`) makes what it is asked and QA (`qa`) tests what was built. Product decides what is worth building.
From a request as thin as "build a CRM" it works out, by itself, who the product is for, what the best one of its kind
would be, the bar it must meet, and the experience (screen mocks for a UI, an API sketch for a backend); when a product
already exists it uses it as its users would and critiques it. It builds nothing and tests nothing: its output is the
`product/` folder (markdown and mocks) and a roadmap of build requests. Combining product, build and QA in one loop is
the job of a separate workflow, not this one.

This module is the pure part: the schemas its agents answer in, how a lead's charter becomes a swarm item, the rules
that end a run and share out its budget, and the documents it writes. The tasks are thin wrappers in
`swarm/product.py`; the shared swarm tasks treat an item with ``flow: "product"`` as a report (never reworked, never
smoke-checked), like a QA charter.
"""
from __future__ import annotations

import json
import os
from html.parser import HTMLParser
import re
import time

from common.permissions import SCHEMA as _PERMISSIONS

FLOW = "product"
ROOT = "product"                       # the deliverable: a folder at the repository's root, for people to read
BRIEF = f"{ROOT}/brief.md"
BAR = f"{ROOT}/bar.md"
ROADMAP = f"{ROOT}/roadmap.md"
# The same bar and roadmap as data the next stages read (build, QA), never re-read from the markdown.
JOURNEYS_JSON = f"{ROOT}/journeys.json"
ROADMAP_JSON = f"{ROOT}/roadmap.json"
DECISIONS = f"{ROOT}/decisions.md"
REPORT_MD = f"{ROOT}/README.md"
UX = f"{ROOT}/ux"
SEED = f"{ROOT}/ux/data"
# The design language: the run's UX theme in `.ux-theme/` (common/ux_themes.py). Material 3 when nothing else was chosen
# (the operator's rule, 2026-11-25); a theme chosen when the project started, or the app template's, comes first.
DEFAULT_DESIGN = ("THE DESIGN LANGUAGE is the run's UX theme, in `.ux-theme/` (Material 3 unless the person or the app's "
                  "template chose another): read `.ux-theme/GUIDE.md` first. `{ux}/tokens.css` starts as a copy of "
                  "`.ux-theme/web/tokens.css` (the same names and values, light and dark), with any token the product "
                  "adds named for its role; the mocks are drawn with `.ux-theme/web/components.css` (its components, "
                  "their hover, pressed, focus, empty, loading and error states) and its type scale and spacing. Each screen starts "
                  "from the closest page blueprint in `.ux-theme/pages/` and is composed from the sections and patterns "
                  "`.ux-theme/LIBRARY.md` lists (a website from its sections and tones, an app from its patterns).")
# Where a design lens's scratch HTML goes (ignored, never handed over), and what is not a mock (move_html_mocks).
MOCK_SOURCES = ".cc-cache/mock-sources"
SCREENS = "product/ux/screens"  # each screen as HTML of theme components (its contract) and the PNG the harness renders
NOT_MOCKS = (".html", ".htm", ".js", ".mjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte")
RESEARCH = f"{ROOT}/research"          # each charter's notes and evidence: `product/research/<charter>/`
DOMAIN = ".cc/product/domain"          # one word the retrospective files learnings under (retrospective.DOMAIN_FILE)
KEEP = (ROOT, ".cc/product")           # the only paths a product run ever commits
KIND_PREFIX = "product-"

LENSES = ("research", "market", "analyst", "design", "persona", "usability", "technical", "functional", "ui-review",
          "api-review", "narrative", "coherence", "design-code", "rendering", "benchmark", "vision")
# The lenses that think rather than walk or inventory: who it is for, the landscape, first principles, the bar, the
# experience, and in a review the judgement of its story. They run on the top rung with a real budget (swarm_item_prep): on the cheapest rung with a $1 cap,
# product run R012's research took three minutes a lens and its hand-over restated what the product already had.
DEEP_LENSES = ("research", "market", "vision", "benchmark", "analyst", "design", "narrative")
# What every product review scores, the same each time, so the next review shows whether the product got better.
DIMENSIONS = ("narrative", "coherence", "craft", "implementation", "resilience", "speed", "accessibility", "function")

PRINCIPLES = """THE PRODUCT PRINCIPLES (every decision is checked against them):
1. First principles: start from the job the user hires the product to do, not from competitors' feature lists. Ask
   what is fundamentally hard about that job, what has changed that makes a better answer possible now, and what the
   best product of its kind would be if it were built from scratch today: for a product that exists too, never only
   what to add to what is there.
2. Optimize for delivery: every step of the roadmap ships something that works end to end.
3. 0 to 1: the smallest product someone would really use, made excellent, before breadth.
4. Usability: the core tasks are fast, obvious and forgiving, judged by doing them, never by reading code.
5. Evidence over opinion: every claim cites what the team saw (a screenshot, a time, a failed call, a source).
6. Use it like a real user, with real-looking data (hundreds of records, months of history), never an empty demo.
7. The bar is measurable: journeys with thresholds a program can check.
8. Depth before breadth: five things done very well before ten done adequately.
9. Say no by default: a feature is out unless it serves the core job measurably better.
10. Value against cost: what it adds against what it costs to build and keep; stop when it is not worth it.
11. Never build on a broken floor: what is broken in the core is fixed first, as its own track of the roadmap; floor
   fixes never stand in for the product's direction.
12. Data is sacred: nothing a user entered is ever lost; imports, exports and undo where they matter.
13. Works out of the box: one command to start, sensible defaults, no setup.
14. Opinionated: make the choice for the user instead of adding a setting.
15. Learn every round: what paid off and what did not goes into the decision log and the retrospective."""

_STRINGS = {"type": "array", "items": {"type": "string"}}
_CHARTER = {"type": "object", "properties": {
    "id": {"type": "string"}, "title": {"type": "string"},
    "lens": {"type": "string", "enum": list(LENSES)},
    "brief": {"type": "string"}, "dependsOn": _STRINGS},
    "required": ["id", "title", "lens", "brief", "dependsOn"]}
_JOURNEY = {"type": "object", "properties": {
    "id": {"type": "string"}, "title": {"type": "string"}, "persona": {"type": "string"},
    "steps": {"type": "string"},
    # What must hold, measurably: "a rep logs a call and moves the deal in under 60 s, in at most 6 steps".
    "threshold": {"type": "string"},
    # The same threshold as data a check reads (product/journeys.json): "seconds" "<=" 60 "s".
    "measure": {"type": "object", "properties": {
        "metric": {"type": "string"}, "operator": {"type": "string", "enum": ["<", "<=", "=", ">=", ">"]},
        "value": {"type": "number"}, "unit": {"type": "string"}}, "required": ["metric", "operator", "value", "unit"]}},
    "required": ["id", "title", "persona", "steps", "threshold", "measure"]}
_STEP = {"type": "object", "properties": {
    "title": {"type": "string"},
    "request": {"type": "string"},          # what a build team would be asked, self-contained
    "why": {"type": "string"},              # the evidence and the journeys it moves
    "journeys": _STRINGS,                   # the ids of the journeys of the bar this step moves
    "size": {"type": "string", "enum": ["small", "medium", "large"]}},
    "required": ["title", "request", "why", "journeys", "size"]}

# The lead's first answer: what kind of product this is and the first lenses.
PLAN_SCHEMA = {"type": "object", "properties": {
    "summary": {"type": "string"},
    "domain": {"type": "string"},           # one word for the kind of product: "crm", "todo", "invoicing"
    "kind": {"type": "string", "enum": ["ui", "api", "cli", "library"]},
    "existing": {"type": "boolean"},        # a product is already here to use and critique
    "charters": {"type": "array", "items": _CHARTER}},
    "required": ["summary", "domain", "kind", "existing", "charters"]}

# A lens's report: the swarm's work report plus what it found, with evidence.
FINDING_SCHEMA = {"type": "object", "properties": {
    "summary": {"type": "string"}, "done": {"type": "boolean"}, "files": _STRINGS, "blockers": _STRINGS,
    "lessons": _STRINGS, "permissions": _PERMISSIONS,
    "findings": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "string"},
        "type": {"type": "string", "enum": ["proposal", "friction", "defect", "insight", "risk"]},
        "title": {"type": "string"}, "detail": {"type": "string"},
        "evidence": _STRINGS,               # screenshot paths, timings, a failed call, file:line, a source URL
        "value": {"type": "string", "enum": ["high", "medium", "low"]},
        "cost": {"type": "string", "enum": ["small", "medium", "large"]},
        "journey": {"type": "string"}},
        "required": ["id", "type", "title", "detail", "evidence", "value", "cost", "journey"]}},
    "journeys": {"type": "array", "items": _JOURNEY},
    "sources": _STRINGS},
    "required": ["summary", "done", "files", "findings", "journeys", "sources"]}

# The skeptic's answer to one lens's report.
CHALLENGE_SCHEMA = {"type": "object", "properties": {
    "accepted": {"type": "boolean"}, "notes": {"type": "string"}, "fixed": _STRINGS,
    "verdicts": {"type": "array", "items": {"type": "object", "properties": {
        "finding": {"type": "string"}, "keep": {"type": "boolean"}, "why": {"type": "string"}},
        "required": ["finding", "keep", "why"]}}},
    "required": ["accepted", "notes", "fixed", "verdicts"]}

# The lead's decision at the end of a round.
EVALUATE_SCHEMA = {"type": "object", "properties": {
    "summary": {"type": "string"},
    "domain": {"type": "string"},
    "kind": {"type": "string", "enum": ["ui", "api", "cli", "library"]},
    "brief": {"type": "string"},            # the whole brief, rewritten; "" keeps the one on disk
    "bar": {"type": "array", "items": _JOURNEY},
    "decisions": {"type": "array", "items": {"type": "object", "properties": {
        "finding": {"type": "string"}, "title": {"type": "string"}, "taken": {"type": "boolean"},
        "why": {"type": "string"}},
        "required": ["finding", "title", "taken", "why"]}},
    "roadmap": {"type": "array", "items": _STEP},     # what should be built, in order: the hand-off to a build team
    # A product review's verdict on what was built (``review: true``): its journeys against the bar and its findings.
    "review": {"type": "object", "properties": {
        "verdict": {"type": "string", "enum": ["ready", "ready-with-fixes", "not-ready"]},
        "summary": {"type": "string"},
        "journeys": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "title": {"type": "string"},
            "status": {"type": "string", "enum": ["pass", "partial", "fail", "untested"]},
            "evidence": {"type": "string"}}, "required": ["id", "title", "status", "evidence"]}},
        # The three changes that would matter most to its users: the review's opening.
        "topThree": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "why": {"type": "string"}, "evidence": {"type": "string"},
            "redline": {"type": "string"}}, "required": ["title", "why", "evidence", "redline"]}},
        "narrative": {"type": "string"},    # what the product is to a newcomer, and whether its story holds
        "scorecard": {"type": "array", "items": {"type": "object", "properties": {
            "dimension": {"type": "string", "enum": list(DIMENSIONS)},
            "score": {"type": "integer", "minimum": 1, "maximum": 5}, "why": {"type": "string"}},
            "required": ["dimension", "score", "why"]}},
        # The earlier review's top three and major findings, checked again (empty on a first review).
        "recheck": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "status": {"type": "string", "enum": ["fixed", "open", "worse"]},
            "evidence": {"type": "string"}}, "required": ["title", "status", "evidence"]}},
        "findings": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"},
            "area": {"type": "string", "enum": ["functional", "ux", "ui", "api", "performance", "accessibility", "content",
                                                "narrative", "coherence", "implementation", "resilience"]},
            "severity": {"type": "string", "enum": ["blocker", "major", "minor"]},
            # How much it costs its users: the main path or most of them is high, whatever its severity.
            "impact": {"type": "string", "enum": ["high", "medium", "low"]},
            "expected": {"type": "string"}, "actual": {"type": "string"}, "evidence": {"type": "string"},
            "fix": {"type": "string"}, "redline": {"type": "string"}},
            "required": ["title", "area", "severity", "impact", "expected", "actual", "evidence", "fix", "redline"]}}},
        "required": ["verdict", "summary", "topThree", "narrative", "scorecard", "recheck", "journeys", "findings"]},
    "stop": {"type": "boolean"},
    "stopReason": {"type": "string"},
    "next": {"type": "array", "items": _CHARTER}},
    "required": ["summary", "domain", "kind", "brief", "bar", "decisions", "roadmap", "stop", "stopReason", "next"]}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _mapping(value) -> dict:
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _slug(text, limit: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:limit] or "lens"


def _one(text, n: int = 300) -> str:
    return " ".join(str(text or "").split())[:n]


# ───────────────────────────── charters as swarm items ─────────────────────────
def stamp(charter: dict, *, origin: str) -> dict:
    """A lead's charter as the swarm's dispatch and item workflow take it: ``flow: "product"``, its own folder,
    a ladder kind of its own (never ``design`` or ``core``: both mean something else to the dispatcher)."""
    charter = _mapping(charter)
    cid = _slug(charter.get("id") or charter.get("title"))
    lens = str(charter.get("lens") or "research").lower()
    lens = lens if lens in LENSES else "research"
    return {"id": cid, "title": str(charter.get("title") or cid)[:120], "brief": str(charter.get("brief") or "").strip(),
            "lens": lens, "flow": FLOW, "from": origin, "kind": KIND_PREFIX + lens,
            "dependsOn": [_slug(d) for d in _list(charter.get("dependsOn")) if str(d).strip()],
            "owns": [f"{RESEARCH}/{cid}"], "rung": 1}


def charters(answer: dict, *, origin: str) -> list[dict]:
    """The lead's charters as items: unique ids, dependencies only on charters of the same set. Every charter the lead
    planned is kept: how many run at once is the dispatcher's (`maxWidth`, the rest wait for a slot), and each one's
    spend has its own cap. Cutting the list to what a round's budget "could pay for" dropped the last four charters of
    product run R172 ($30 over three rounds: four kept), both mock charters among them, and it handed over no mocks."""
    out, seen = [], set()
    for c in _list(_mapping(answer).get("charters") or _mapping(answer).get("next")):
        item = stamp(c, origin=origin)
        if item["id"] in seen or not item["brief"]:
            continue
        seen.add(item["id"])
        out.append(item)
    ids = {x["id"] for x in out}
    for x in out:
        x["dependsOn"] = [d for d in x["dependsOn"] if d in ids and d != x["id"]]
    return out


LENS_GUIDE = {
    "research": ("RESEARCH. Work out, from first principles and from the web (cite every source), who this product is "
                 "for, the jobs they hire it to do, how they do those jobs today (the tools, the workarounds, the "
                 "cost in time and errors), what the best products of this kind get right and wrong, and what would "
                 "make ours the best one for its users. Segment the users: who feels the pain most, who pays, who "
                 "decides. Ground it in their own words (forums, issues, reviews, talks), not in guesses."),
    "market": ("THE COMPETITIVE LANDSCAPE. On the web (cite every source), map every serious alternative a user has: "
               "the incumbents, the open-source projects, the new entrants, the adjacent tools people bend to the job "
               "and doing it by hand. For each: who it is for, how it positions itself, its pricing and model, what it "
               "does best and worst, and what its users praise, complain about and switch for, in their own words "
               "(reviews, forums, issue trackers, migration posts, with links). Then: a positioning map (the two axes "
               "that matter most to the users, every alternative placed on them), the switching costs, and the white "
               "space no one serves well. Write `landscape.md` in your folder. Read widely: twenty or more sources, the "
               "vendors' own docs, changelogs and pricing pages beside the users' voice. When a vendor's site refuses "
               "to be fetched, use search results, its public GitHub, mirrors of its docs, talks, videos and analyst "
               "write-ups; mark a fact unverified only when none of those has it."),
    "vision": ("FIRST PRINCIPLES AND 0 TO 1. Derive the product from the job, not from what exists (ours or theirs). "
               "Write `vision.md` in your folder: the job in one sentence and why people hire a product for it; what "
               "is fundamentally hard about it (the constraints of the domain: time, data, scale, trust, cost, people); "
               "what has changed recently (technology, platforms, expectations) that makes a better answer possible; "
               "where the incumbents are stuck by their architecture, their business model or their users' habits; "
               "THE BET: what the best product of its kind would be if it were built from scratch today, the one or "
               "two things it would do that nobody does, the experience a user would tell a colleague about, and why "
               "we can win there; what it would refuse to build; and the riskiest assumption under the bet with the "
               "cheapest way to test it. Use the web for evidence (cite it). Each part of the bet is a `proposal` "
               "finding with its evidence and reasoning."),
    "analyst": ("THE BAR. Write the journeys that decide whether this product is good: each a persona doing a real job, "
                "its steps, and a measurable threshold (time, steps, errors) a program can check. Write realistic sample "
                f"data for the mocks in `{SEED}/` (a believable company: hundreds of records, months of history)."),
    "design": ("THE EXPERIENCE SKETCH. For a product with a UI: every key screen and state of each journey as ONE HTML "
               f"file in `{SCREENS}/`, named in journey order (`01-inbox.html`, `02-assign.html`, a phone-width one ending "
               "`-mobile`), with the sample data from `product/ux/data/` in it. Each screen is made ONLY of the UX "
               "theme's components: every class is a `ui-` class of `.ux-theme/web/components.css` (as the app "
               "template's components render them); it loads only `../tokens.css` and "
               "`../../../.ux-theme/web/components.css`; no `<style>`, no `style=`, no script. Mark a value that changes "
               "with time or user `data-dynamic`, and name the journeys a screen belongs to on its root: "
               "`<html data-journey=\"J1 J2\">`, with the bar's own journey ids (every journey of the bar has at least one screen). The harness renders each screen to its PNG and records its contract: "
               "the build is checked against that contract by code, component by component. And the design's tokens "
               f"as `:root` CSS custom properties in `{UX}/tokens.css`. " + DEFAULT_DESIGN.format(ux=UX)
               + " For an API, SDK or CLI: the surface as an "
               f"OpenAPI sketch or command reference in `{UX}/`, short examples of each journey, and a README-first "
               "quick start. Sketch only what changes when a sketch already exists."),
    "persona": ("A PERSONA USER. Become the persona your charter names and do their real jobs: with the product itself "
                "when one exists (start it yourself, use it in the browser, through its API or its commands), or with the "
                f"mocks before anything is built (the PNG screens in `{UX}/screens/`, in journey order)."
                " Time each journey, count its steps, screenshot where you hesitated or "
                "failed. Report friction with that evidence."),
    "usability": ("A USABILITY CRITIC. Walk every journey (the product, or the mocks) looking for what slows a user "
                  "down or confuses them: extra steps, unclear names, missing empty, error and loading states, keyboard "
                  "and accessibility, mobile width. Each finding with a screenshot and the step it is at."),
    "functional": ("FUNCTIONAL REVIEW. Start the product the way its README says, load the sample data, and do every "
                   f"journey of `{BAR}` (and every feature the build claims) on the real product: for each, pass, fail or "
                   "partial against its threshold, with the evidence (the steps you took, what it answered, a screenshot, "
                   "the time it took). A small script that drives the product (its API, its CLI, a browser) to check a "
                   "journey is evidence: keep it in your folder. Report a failure with what you expected and what you got."),
    "ui-review": ("UI REVIEW. Compare every screen of the built product with its mock (the PNGs under "
                  f"`{UX}/`) and with the UX theme in `.ux-theme/`: layout, hierarchy, type, spacing, colour, the "
                  "components and their hover, focus, empty, loading and error states, light and dark, mobile width. "
                  "Each difference with a screenshot of the product beside the mock, and what it should be."),
    "api-review": ("API REVIEW. Review the product's API (or CLI or SDK) as the developer who integrates with it: the "
                   "contract its docs and code promise, request and response shapes, status codes and errors, validation, "
                   "idempotency, pagination, naming, and the first call a newcomer makes from the README. Call it for "
                   "real; each finding with the request, its answer and what it should have been."),
    "narrative": ("FIRST LOOK AND NARRATIVE. You meet the product as a newcomer does: your starting pack leaves out its "
                  "brief, bar, mocks and README on purpose. Start it (its build files say how), open it in the shared "
                  "browser and, BEFORE you read anything about what it was meant to be, write `first-look.md` in your "
                  "folder: after 10 seconds, what you think it is for and who for; after 5 minutes of using it, what you "
                  "did and where you were lost. Only then read `product/brief.md` and the README, and judge: does the "
                  "first screen make the core job obvious; does each screen lead to the next with one clear next action, "
                  "or do screens exist because the data model has them; does it keep what its README, its landing page "
                  "and its empty states promise; does it have a point of view (sensible defaults, one main path) or is "
                  "it an admin panel in a theme; do its empty states, first run and moments of success teach the "
                  "product. Each finding with the screenshot and the step it is at."),
    "coherence": ("DESIGN COHERENCE across the whole product, not screen by screen. Inventory every button, chip, dialog, "
                  "table, form field, toast, menu and page header on every screen (`inventory.md` in your folder, each "
                  "variant with a screenshot and the screens it is on): the same job with two looks is a finding. Then: "
                  "one primary action per screen; one type scale, spacing rhythm and density everywhere, phone width "
                  "included; the same task done the same way everywhere (create, edit, delete with undo, confirm, "
                  "filter, sort, paging); colour by meaning only (red is danger or error, never a neutral count); one "
                  "name for each thing across the screens, docs, API and messages, one tone, sentence case, error "
                  "messages that say what to do."),
    "design-code": ("THE DESIGN AS IMPLEMENTED. Read the product's styles and components beside the running product: "
                    "colours, sizes and fonts hard-coded instead of the tokens (`product/ux/tokens.css`, "
                    "`.ux-theme/web/tokens.css`); legacy or page-level rules that beat the theme's components (find the "
                    "computed style in the browser and the rule that won: specificity, `!important`, rule order); classes "
                    "the markup uses that no rule styles, and rules nothing uses; one Button and one Dialog component, or "
                    "copies per page; real semantics (a `<button>`, not a clickable `div`; labels, landmarks, heading "
                    "order: an axe pass does not prove them); dark mode through the tokens, the light and dark sets "
                    "alike. Each finding with its file:line and the screenshot where it shows."),
    "rendering": ("HOW IT RENDERS AND FEELS under real conditions, not in one clean screenshot. In the shared browser: a "
                  "cold load on a throttled network (CDP `Network.emulateNetworkConditions`, slow 3G): fonts swapping, "
                  "unstyled flashes, layout shift (measure it), skeletons, spinners or a blank screen; interaction feel: "
                  "the time from a click to visible feedback (over 100 ms is a finding), transitions, frozen screens "
                  "against optimistic updates; stress: 200% zoom, very long names and titles, 0, 1 and thousands of "
                  "rows, tablet width, a high-DPI screen (deviceScaleFactor 2); failure: the server down, a request "
                  "failing, stale data, two tabs editing one record: is each shown, and can the user recover (a retry)? "
                  "Each finding with a number and a screenshot."),
    "benchmark": ("BENCHMARK against the best of its kind. Take the two or three best products of this kind (the brief "
                  "and research name them; else the web) and find, from public sources only (their docs, demo pages, "
                  "published screenshots and videos; never sign up or log in), how each does the bar's core journeys. "
                  "Set them beside ours: steps per journey, what each shows first, how they name things, what they get "
                  "right that we do not, and the reverse. Save the images you cite in your folder, with their source "
                  "URLs."),
    "technical": ("TECHNICAL REALITY. For a product that exists: what will hurt its users soon (speed at realistic sizes, "
                  "data safety, setup, security basics), each with a number or a file:line. Before anything exists: what "
                  "the experience demands of the system (data model, durability, offline, scale) and what it costs."),
}


# A product review (the product workflow's ``review`` input): the product team judges what was built against its own
# hand-over, the way a QA team tests it, but for the product: does each journey work, does it feel and look as
# designed, is the API what a developer would want. Its feedback is `product/review.md` and a fix request for a build.
REVIEW_MD = f"{ROOT}/review.md"
# Every review's verdict, scores and top three, oldest first: what the next review compares itself with.
REVIEW_HISTORY = f"{ROOT}/review-history.json"
FIX_REQUEST = "Fix what the product review found"
# A product review judges the product as a whole (the operator, 2026-11-26: "user experience is not just pixel checks:
# it is how the thing renders, consistency of the design, implementation, overall narrative"). Run R130's lenses
# each held one screen or one journey against a mock, the theme or the bar; none judged what the product is to a
# newcomer or how its design is built, and its worst finding (a Delete button with an invisible label, from a legacy
# CSS rule beating the theme's) was found by chance.
REVIEW_GUIDE = (
    "THIS RUN IS A PRODUCT REVIEW of what has been built: the product's code is in this tree, beside the product "
    f"team's hand-over (`{BRIEF}`, `{BAR}`, `{ROADMAP}`, the mocks under `{UX}/`, the UX theme in `.ux-theme/`). Judge "
    "the product as a whole, as its users and a demanding product team would: not only each screen against its mock, "
    "but what it is to a newcomer, whether it holds together, how its design is built, how it renders and feels, and "
    "how it compares with the best of its kind. Give feedback; do not rewrite the brief, the bar or the roadmap you "
    "judge it by.\n\n"
    "CHARTER THE REVIEW SIDE BY SIDE, in one wave (no lens waits for another):\n"
    "- `narrative`: a blind first look (its starting pack leaves out the hand-over on purpose), then the product's "
    "story, promise and point of view;\n"
    "- `functional`: every journey of the bar on the running product, pass or fail against its threshold;\n"
    "- `usability`: friction, missing states, accessibility, mobile width;\n"
    "- `rendering`: a throttled cold load, interaction feel, stress (zoom, long text, many rows) and failure paths;\n"
    "- `ui-review`: every screen against its mock and the theme;\n"
    "- `coherence`: an inventory of every component across the product, its patterns, colour and words;\n"
    "- `design-code`: the design as the code implements it (tokens, leftover CSS, components, semantics);\n"
    "- `api-review` when the product has an API, CLI or SDK; `benchmark` (the best two or three of its kind on the "
    "same journeys) for a product of real size; `persona` when the bar names a persona whose day it should fit.\n"
    "Size it to the product: a one-screen tool needs `functional`, `narrative`, `coherence` and `rendering`, not nine "
    "lenses. QA's results on this code are in the starting pack: a lens builds on them and does not test again what QA "
    "tested.\n\n"
    f"A FOLLOW-UP REVIEW: when `{REVIEW_MD}` is already in the tree (an earlier review; `{REVIEW_HISTORY}` has its "
    "scores), the starting pack has it and what changed since. Every lens except the first look checks first the "
    "earlier top three and findings in its area, and reports each as fixed, still open or worse, with the evidence.\n\n"
    "AT THE END you are the review's one synthesis: read every lens's report and the screenshots it cites and return "
    "`review`: the `verdict` (`ready`, `ready-with-fixes`, `not-ready`); a `summary`; `topThree`, the three changes "
    "that would matter most to its users, each with why in the users' terms, its evidence and its redline (or \"\"); "
    "`narrative`, what the product is to a newcomer and whether its story holds; `scorecard`, every one of "
    f"{', '.join(DIMENSIONS)} scored 1 to 5 (5 the best of its kind, 4 good, 3 acceptable with clear gaps, 2 in the "
    "users' way, 1 broken) with why; `recheck`, each of the earlier review's top three and major findings as fixed, "
    "open or worse, with evidence ([] on a first review); every journey's status with its evidence; and the findings, "
    "most impact on users first (a cosmetic flaw on the main path outranks a defect on a screen few reach), each with "
    "its area, severity, impact, what was expected, what happened, the evidence, the fix and its redline. One round is "
    "usually enough: stop when the review is complete.")
# The lenses that look at screens draw what each major finding should become: the fix step gets a target, not a
# description.
REDLINE = ("A REDLINE for each major finding you report on a screen: one PNG, `redline-<finding id>.png` in your folder: "
           "the screen as it is (your screenshot) beside the same screen as it should be, drawn with the theme's "
           "components (`.ux-theme/web/components.css`; scratch HTML under `" + MOCK_SOURCES + "/`, shot through the "
           "shared browser), the change marked. Name it in the finding's evidence.")
REDLINE_LENSES = ("ui-review", "coherence", "design-code", "narrative", "usability")
_ORDER = {"blocker": 0, "major": 1, "minor": 2}
_IMPACT = {"high": 0, "medium": 1, "low": 2}


def _ranked(findings) -> list[dict]:
    """Findings by their cost to users first, then by severity."""
    return sorted((_mapping(x) for x in _list(findings)),
                  key=lambda f: (_IMPACT.get(str(f.get("impact")), 1), _ORDER.get(str(f.get("severity")), 3)))


def _image(path) -> str:
    """Redlines as review.md (in `product/`) shows them: each image as an image. A lead may name several in one field
    (review R105: "a.png; b.png; c.png"), which as one link showed nothing."""
    out = []
    for p in (x.strip() for x in re.split(r"[;,\n]+", str(path or "")) if x.strip()):
        if not p.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            out.append(p)
            continue
        rel = p[len(ROOT) + 1:] if p.startswith(ROOT + "/") else p
        out.append(f"![{os.path.basename(p)}]({rel})")
    return " ".join(out)


def read_history(work: str) -> list[dict]:
    try:
        data = json.loads(read_text(work, REVIEW_HISTORY) or "[]")
    except ValueError:
        return []
    return [_mapping(x) for x in _list(data) if _mapping(x)]


def record_review(work: str, run: str, review: dict) -> dict:
    """Add this review to the history (once per run) and return the one before it, the review this one is compared
    with ({} for a first review)."""
    history = [h for h in read_history(work) if h.get("run") != run]
    previous = history[-1] if history else {}
    r = _mapping(review)
    history.append({"run": run, "date": time.strftime("%Y-%m-%d"), "verdict": r.get("verdict"),
                    "scorecard": {str(_mapping(s).get("dimension")): _mapping(s).get("score")
                                  for s in _list(r.get("scorecard"))},
                    "topThree": [str(_mapping(x).get("title")) for x in _list(r.get("topThree"))]})
    write_text(work, REVIEW_HISTORY, json.dumps(history, indent=1))
    return previous


def review_md(review: dict, *, request: str = "", previous: dict | None = None) -> str:
    """`product/review.md`: the review as people read it, the three changes that matter most first."""
    r, previous = _mapping(review), _mapping(previous)
    journeys = _list(r.get("journeys"))
    lines = ["# Product review", "", f"**Verdict:** {r.get('verdict') or 'not given'}", "", str(r.get("summary") or ""), ""]
    top = [_mapping(x) for x in _list(r.get("topThree"))]
    if top:
        lines += ["## The three changes that would matter most", ""]
        for n, x in enumerate(top, 1):
            lines += [f"{n}. **{x.get('title')}**: {x.get('why')}", f"   Evidence: {x.get('evidence')}"]
            if str(x.get("redline") or "").strip():
                lines.append(f"   {_image(x.get('redline'))}")
        lines.append("")
    if str(r.get("narrative") or "").strip():
        lines += ["## What it is to a newcomer", "", str(r["narrative"]).strip(), ""]
    scores = [_mapping(s) for s in _list(r.get("scorecard"))]
    if scores:
        before = _mapping(previous.get("scorecard"))
        lines += ["## Scorecard", "", "1 to 5: 5 the best of its kind, 3 acceptable with clear gaps, 1 broken.", ""]
        lines += ["| Dimension | Score | Last review | Why |", "|---|---|---|---|"] if before else \
                 ["| Dimension | Score | Why |", "|---|---|---|"]
        for s in scores:
            was = before.get(str(s.get("dimension")))
            lines.append(f"| {s.get('dimension')} | {s.get('score')} | " + (f"{was if was is not None else '–'} | "
                         if before else "") + f"{_one(s.get('why'), 300)} |")
        if before:
            lines.append(f"\nLast review: run {str(previous.get('run') or '')[:8]}, {previous.get('date') or ''}, "
                         f"verdict {previous.get('verdict') or 'not given'}.")
        lines.append("")
    rechecks = [_mapping(x) for x in _list(r.get("recheck"))]
    if rechecks:
        lines += ["## Since the last review", "", "| Earlier finding | Now | Evidence |", "|---|---|---|"]
        lines += [f"| {_one(x.get('title'), 160)} | {x.get('status')} | {_one(x.get('evidence'), 300)} |" for x in rechecks]
        lines.append("")
    if journeys:
        lines += ["## Journeys", "", "| Journey | Status | Evidence |", "|---|---|---|"]
        lines += [f"| {_mapping(j).get('id')}: {_mapping(j).get('title')} | {_mapping(j).get('status')} | "
                  f"{_one(_mapping(j).get('evidence'), 300)} |" for j in journeys]
        lines.append("")
    findings = _ranked(r.get("findings"))
    if findings:
        lines += ["## Findings, most impact on users first", ""]
        for n, f in enumerate(findings, 1):
            lines += [f"### {n}. {f.get('title')} ({f.get('impact') or 'medium'} impact, {f.get('severity')}, "
                      f"{f.get('area')})", "",
                      f"- **Expected:** {f.get('expected')}", f"- **Actual:** {f.get('actual')}",
                      f"- **Evidence:** {f.get('evidence')}", f"- **Fix:** {f.get('fix')}"]
            if str(f.get("redline") or "").strip():
                lines.append(f"- **Redline:** {_image(f.get('redline'))}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def fix_request(review: dict, run: str) -> str:
    """A build run's request from a product review: its three most important changes, the failing journeys, then
    every finding by its impact on users."""
    r = _mapping(review)
    findings = _ranked(r.get("findings"))
    failing = [_mapping(j) for j in _list(r.get("journeys")) if _mapping(j).get("status") in ("fail", "partial")]
    top = [_mapping(x) for x in _list(r.get("topThree"))]
    if not findings and not failing and not top:
        return ""
    lines = [f"{FIX_REQUEST} (product review {run[:8]}, verdict {r.get('verdict') or 'not given'}). The product "
             f"team's hand-over (`{BRIEF}`, `{BAR}`, `{UX}/`) is the specification; `{REVIEW_MD}` has the evidence and "
             "each redline is the screen as it should be. Keep `product/` as it is."]
    if top:
        lines += ["", "The three changes that matter most, first:"] + [
            f"{n}. {x.get('title')}: {_one(x.get('why'), 300)}" + (f" (redline `{x.get('redline')}`)"
                                                                     if str(x.get('redline') or '').strip() else "")
            for n, x in enumerate(top, 1)]
    if failing:
        lines += ["", "Journeys that do not pass yet:"] + [f"- {j.get('id')} {j.get('title')}: {j.get('status')} "
                                                            f"({_one(j.get('evidence'), 240)})" for j in failing]
    if findings:
        lines += ["", "Findings, most impact on users first:"] + [
            f"{n}. [{f.get('impact') or 'medium'} impact, {f.get('severity')}, {f.get('area')}] {f.get('title')}: "
            f"expected {_one(f.get('expected'), 200)}; got {_one(f.get('actual'), 200)}. Fix: {_one(f.get('fix'), 240)}"
            + (f" (redline `{f.get('redline')}`)" if str(f.get('redline') or '').strip() else "")
            for n, f in enumerate(findings, 1)]
    return "\n".join(lines)


REVIEW_LENSES = ("functional", "ui-review", "api-review", "narrative", "coherence", "design-code", "rendering",
                 "benchmark")
# In a review, a lens that makes something becomes the lens that judges it: product review R042's lead chartered its
# UI review as `design` (whose guide draws mocks) and its API review as `technical`.
_REVIEW_OF = {"design": "ui-review", "technical": "api-review", "market": "benchmark"}


def as_review(item: dict) -> dict:
    """A charter of a product review, with the lens that reviews what its lens would otherwise make."""
    lens = _REVIEW_OF.get(str(item.get("lens")))
    return {**item, "lens": lens, "kind": KIND_PREFIX + lens} if lens else item


DEPTH = ("GO DEEP: this lens is the product's thinking, and depth is the job. Take the time the question needs "
         "(typically 15 to 30 minutes), read widely, follow the evidence past the first page of results, and reason "
         "from it to a point of view of your own. A summary of what the tree or the first search already says is not "
         "a finding.")


def item_guide(charter: dict) -> str:
    lens = str(charter.get("lens") or "research")
    hands = ("You review; you never change the product's own code. Exercising the product is your work: a script that "
             "drives it to check a journey is evidence and lives in your folder, not in the product's test suite."
             if lens in REVIEW_LENSES else
             "You build nothing and test nothing: you never change the product's own code, and you write no test suite.")
    guide = LENS_GUIDE.get(lens, "") + (" " + REDLINE if lens in REDLINE_LENSES else "") + (" " + DEPTH if lens in DEEP_LENSES else "")
    return (f"YOUR CHARTER `{charter.get('id')}`: lens {lens}. {guide}\n\nYour notes and evidence go "
            f"in `{RESEARCH}/{charter.get('id')}/`; the shared product documents ({BRIEF}, {UX}/) only where your lens "
            f"writes them. {hands} Everything you write goes under `{ROOT}/`.\n\n{PRINCIPLES}")


def challenge_focus(charter: dict) -> str:
    return (f"THIS IS A PRODUCT CHARTER (lens {charter.get('lens')}) and you are its skeptic. For every finding decide "
            "keep or drop: is it real (does the evidence show it?), does it serve the core job, is it worth its cost, "
            "does the product already do it? Drop anything without evidence. A finding you keep goes to the lead. "
            "Judge the evidence and the reasoning, never the ambition: a bold bet the evidence supports is kept, "
            "however large; a timid one that merely restates what exists is the weaker finding. Attack a report that "
            "only inventories what the product already has, or that reads too little (a landscape of a few sources, "
            "a vendor marked unknown without trying its other public sources)."
            f"\n\n{PRINCIPLES}")


def prep(charter: dict, *, review_top: int) -> dict:
    """What ``swarm_item_prep`` changes for a product charter: the lens's and the skeptic's prompts and schemas, web
    search on, no narrowed write area (only `product/` is ever committed), the skeptic on the review ladder's rung (common/rung_policy.py)."""
    return {"templateKey": "product_work", "reviewTemplateKey": "product_challenge", "workSchema": FINDING_SCHEMA,
            "reviewSchema": CHALLENGE_SCHEMA, "writeRoots": [], "web": True,
            "itemGuide": item_guide(charter), "reviewFocus": challenge_focus(charter)}


def release_problem(result: dict) -> str:
    """Why the harness does not accept a lens's report ("" when it does): it must show what it found or made."""
    result = _mapping(result)
    if not _list(result.get("findings")) and not _list(result.get("journeys")) and not _list(result.get("files")):
        return "the charter returned no finding, no journey and no file: a lens that finds nothing still shows its work"
    return ""


def report_extras(result: dict, challenge: dict, lens: str = "") -> dict:
    """What a lens's report on the board carries beyond a build item's: its findings and the skeptic's verdicts."""
    result, challenge = _mapping(result), _mapping(challenge)
    verdicts = {str(_mapping(v).get("finding")): _mapping(v) for v in _list(challenge.get("verdicts"))}
    findings = []
    for f in _list(result.get("findings")):
        f = _mapping(f)
        v = verdicts.get(str(f.get("id")))
        findings.append({**f, "kept": (v.get("keep") is not False) if v else True, "skeptic": (v or {}).get("why", "")})
    return {"flow": FLOW, "lens": lens, "findings": findings, "journeys": _list(result.get("journeys")),
            "sources": [str(s) for s in _list(result.get("sources")) if str(s).strip()]}


def skeptic_held(findings: list[dict], decisions: list[dict]) -> bool | None:
    """Whether a lens's skeptic judged its findings as the lead then did (None when the lead decided none of them):
    a kept finding the lead did not take, or a dropped one it overruled and took, was judged wrong. The evidence
    the review ladder climbs on (common/rung_policy.py), as a QA challenger's is the harness's runs."""
    taken = {str(_mapping(d).get("finding")): _mapping(d).get("taken") is True for d in _list(decisions)}
    judged = [(_mapping(f).get("kept") is not False, taken[str(_mapping(f).get("id"))])
              for f in _list(findings) if str(_mapping(f).get("id")) in taken]
    return None if not judged else all(kept == took for kept, took in judged)


# ───────────────────────────── the round's decision ───────────────────────────
def reopened_charters(reopened: list[dict], *, chartered: set, origin: str) -> list[dict]:
    """A charter for each item the person reopened (``team_board.reopened_by_people``) that the lead did not charter
    again itself: its own id, lens and brief, with the person's words first."""
    out = []
    for it in reopened:
        it = _mapping(it)
        if _slug(it.get("id")) in chartered:
            continue
        kind = str(it.get("kind") or "")
        asks = [a for a in _list(it.get("asks")) if str(a).strip()]
        brief = "\n\n".join(([f"The person reopened this and asked: {' / '.join(asks)}. Do what they asked first."]
                             if asks else ["The person reopened this: it is not done. Finish it."])
                            + [str(it.get("description") or it.get("title") or "").strip()])
        out.append(stamp({"id": it.get("id"), "title": it.get("title"), "brief": brief,
                          "lens": kind[len(KIND_PREFIX):] if kind.startswith(KIND_PREFIX) else "research"},
                         origin=origin))
    return out


def decide(evaluation: dict, *, round_no: int, max_rounds: int, ceiling: float, spent: float,
           owed: list | None = None) -> dict:
    """The rules a round ends by. ``{"stop": bool, "why": str}``: the lead decides when the product is understood well
    enough to hand over; these rules keep it within its rounds and its budget."""
    ev = _mapping(evaluation)
    left = float(ceiling) - float(spent)
    # Work the person reopened is done before the run hands over, past its rounds, unless the budget is spent: the work
    # must complete (product run R183 handed over DELIVERED at its third round, $49 unspent, two reopens untouched).
    if owed and (ceiling <= 0 or left > 0):
        return {"stop": False, "why": f"the person reopened {', '.join(owed)}: the run does that work before it hands over"}
    if ev.get("stop") is True:
        return {"stop": True, "why": _one(ev.get("stopReason") or "the lead judged the product ready to hand over", 400)}
    if round_no >= max(int(max_rounds), 1):
        return {"stop": True, "why": f"round {round_no} of at most {max_rounds}: the run hands over what it has"}
    if ceiling > 0 and left <= 0:
        return {"stop": True, "why": f"${max(left, 0):.2f} is left of ${float(ceiling):.2f}: run budget exhausted"}
    if not _list(ev.get("next")):
        return {"stop": True, "why": "the lead chartered no further round"}
    return {"stop": False, "why": "another round: the lead chartered more work"}


# ───────────────────────────── the documents it writes ────────────────────────
def write_text(work: str, rel: str, text: str) -> None:
    path = os.path.join(work, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text.rstrip() + "\n")


def read_text(work: str, rel: str) -> str:
    try:
        with open(os.path.join(work, rel), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def write_domain(work: str, domain, *, keep: bool = False) -> str:
    """The product's domain in one word: what the retrospective files its learnings under, and what every later run
    on this tree reads them by (common/retrospective.domain_of). ``keep``: an existing one stays. A lead's later answer
    gave a phrase ("crm-for-relationship-led-b2b-service-tea") and replaced the plan's "crm", so its learnings were filed
    where no later CRM run looks (product run R238)."""
    if keep and read_text(work, DOMAIN).strip():
        return read_text(work, DOMAIN).strip()
    word = _slug(domain, 40) if str(domain or "").strip() else ""
    if word:
        write_text(work, DOMAIN, word)
    return word


def brief_skeleton(request: str, plan: dict) -> str:
    plan = _mapping(plan)
    return (f"# Product brief\n\nThe request: {request.strip()}\n\nDomain: {plan.get('domain') or 'unknown'} · "
            f"kind: {plan.get('kind') or 'unknown'}\n\n{_one(plan.get('summary'), 2000)}\n\n"
            "_The research lenses fill in who it is for, their jobs, the thesis, the non-goals and the sources._\n")


def bar_md(bar: list) -> str:
    rows = [_mapping(j) for j in _list(bar) if _mapping(j).get("id")]
    out = ["# The bar", "", "The journeys that decide whether this product is good. Each is a persona doing a real job,",
           "with a threshold a program can check against the product.", ""]
    for j in rows:
        out += [f"## {j.get('title') or j.get('id')} (`{j.get('id')}`)", "", f"**Persona:** {j.get('persona')}", "",
                f"**Threshold:** {j.get('threshold')}", "", str(j.get("steps") or "").strip(), ""]
    return "\n".join(out)


def build_request(steps: list[str], step: int, every: bool) -> str:
    """Canonical roadmap request, also used to recognize previously launched builds."""
    chosen = steps[step - 1] if 0 < step <= len(steps) else ""
    rest = steps[step - 1:] if every and 0 < step <= len(steps) else []
    return ("Build what the product team handed over in `product/`. Read `product/README.md` first, then "
            "`product/brief.md` (who it is for and why), `product/bar.md` (the journeys and thresholds the product must "
            "meet: they are its acceptance criteria) and `product/ux/` (the mocks: build that experience, with the mocks' "
            "own tokens and colours, which the harness checks on every measurement as `design-matches-product`; "
            "`product/ux/data/` is realistic data to load). Keep `product/` as it is: it belongs to the product team."
            + (f"\n\nBuild steps {step} to {len(steps)} of its roadmap (`product/roadmap.md`), all in this one run, in "
               "their order: each step's journeys pass before the run is done.\n\n" + "\n\n".join(rest) if len(rest) > 1 else
               f"\n\nBuild step {step} of its roadmap (`product/roadmap.md`) now:\n\n{chosen}" if chosen else
               "\n\nBuild the product the brief and the bar describe, as the smallest complete version."))


def roadmap_md(roadmap: list, *, request: str) -> str:
    steps = [_mapping(s) for s in _list(roadmap) if _mapping(s).get("title")]
    out = ["# Roadmap", "", f"What should be built for \"{_one(request, 200)}\", in order. Each step is a request a build",
           "team can take as it is: it names what to build, why, and the journeys of the bar it moves.", ""]
    for n, s in enumerate(steps, 1):
        out += [f"## {n}. {s.get('title')} ({s.get('size')})", "", str(s.get("request") or "").strip(), "",
                f"**Why:** {str(s.get('why') or '').strip()}", ""]
        if _list(s.get("journeys")):
            out += [f"**Journeys:** {', '.join(str(j) for j in _list(s.get('journeys')))}", ""]
    return "\n".join(out)


def record_decisions(work: str, round_no: int, evaluation: dict, outcome: dict) -> str:
    """Append the round's decisions to `decisions.md`; return what was appended."""
    ev = _mapping(evaluation)
    lines = [f"## Round {round_no} · {time.strftime('%Y-%m-%d %H:%M')}", "", _one(ev.get("summary"), 1500), ""]
    for d in _list(ev.get("decisions")):
        d = _mapping(d)
        lines.append(f"- {'TAKEN' if d.get('taken') else 'REJECTED'} `{d.get('finding')}` {_one(d.get('title'), 160)}: "
                     f"{_one(d.get('why'), 400)}")
    lines += ["", f"**Next:** {'hand over' if outcome.get('stop') else 'another round'} ({outcome.get('why')})", ""]
    text = "\n".join(lines)
    path = os.path.join(work, DECISIONS)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    head = "" if os.path.isfile(path) else "# Decision log\n\nEvery proposal taken or rejected, and why.\n\n"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(head + text + "\n")
    return text


# Mocks are images: a PNG per screen or state in `product/ux/screens/` (the operator's rule, 2026-11-25: mocks are
# never HTML). HTML a design lens renders them from is scratch, moved out of the hand-over each round. The design's
# tokens stay as CSS (`product/ux/tokens.css`): they are the contract the build is checked against
# (design-matches-product), not a mock.


def move_html_mocks(work: str) -> list[str]:
    """Move every HTML or script file under `product/ux/`, and any HTML anywhere in `product/`, out of the hand-over
    into `.cc-cache/mock-sources/` (kept, ignored). Returns the paths moved."""
    import shutil
    moved = []
    root = os.path.join(work, ROOT)
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        rel_base = os.path.relpath(base, work).replace(os.sep, "/")
        in_ux = rel_base == UX or rel_base.startswith(UX + "/")
        for name in files:
            low = name.lower()
            if rel_base == SCREENS and low.endswith(".html"):
                continue  # a screen's HTML is its contract (compile_screens), handed over beside its PNG
            if low.endswith((".html", ".htm")) or (in_ux and low.endswith(NOT_MOCKS)):
                rel = f"{rel_base}/{name}"
                target = os.path.join(work, MOCK_SOURCES, rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.move(os.path.join(base, name), target)
                moved.append(rel)
    return sorted(moved)


class _ScreenLint(HTMLParser):
    """What a screen's HTML may hold: theme `ui-` classes, the tokens and the theme's components, nothing else."""

    def __init__(self):
        super().__init__()
        self.problems: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("style", "script"):
            self.problems.append(f"a <{tag}> element")
        if "style" in a:
            self.problems.append(f"an inline style on <{tag}>")
        if any(k.startswith("on") for k in a):
            self.problems.append(f"an event handler on <{tag}>")
        if tag == "link" and not str(a.get("href") or "").endswith(("tokens.css", "/web/components.css")):
            self.problems.append(f"a stylesheet other than the tokens and the theme's components ({a.get('href')})")
        own = [c for c in str(a.get("class") or "").split() if not c.startswith("ui-")]
        if own:
            self.problems.append(f"classes that are not the theme's on <{tag}>: {' '.join(sorted(set(own))[:6])}")


def mock_problems(work: str) -> list[str]:
    """Why the screens cannot be the build's contract ("" each when they can). A product run once drew its mocks in
    HTML with classes of its own (`.btn`, `.metric`), kept only the PNGs, and its build matched none of them."""
    folder = os.path.join(work, SCREENS)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    out = []
    htmls = {os.path.splitext(n)[0] for n in names if n.endswith(".html")}
    for n in names:
        stem, ext = os.path.splitext(n)
        if ext == ".png" and stem not in htmls and not stem.endswith(".contract"):
            out.append(f"{SCREENS}/{n} has no HTML source ({stem}.html): a screen is drawn in HTML of theme components")
        if ext != ".html":
            continue
        lint = _ScreenLint()
        lint.feed(read_text(work, f"{SCREENS}/{n}"))
        out += [f"{SCREENS}/{n}: {p}" for p in dict.fromkeys(lint.problems)]
    return out


def compile_screens(work: str) -> dict:
    """Render each screen's HTML to its PNG and record its contract (common/screen_contract.mjs), once per version of
    the HTML, the tokens and the theme: a screen whose sources are unchanged is not rendered again."""
    import hashlib
    from common import browser_service, check_execution
    folder = os.path.join(work, SCREENS)
    try:
        htmls = sorted(n for n in os.listdir(folder) if n.endswith(".html"))
    except OSError:
        return {"rendered": [], "reused": [], "problems": []}
    shared = "".join(read_text(work, p) for p in (f"{UX}/tokens.css", ".ux-theme/web/components.css", f"{UX}/web/components.css"))
    env, rendered, reused, problems = None, [], [], []
    for n in htmls:
        stem = os.path.splitext(n)[0]
        source = hashlib.sha256((read_text(work, f"{SCREENS}/{n}") + shared).encode()).hexdigest()[:16]
        contract_path = os.path.join(folder, f"{stem}.contract.json")
        try:
            with open(contract_path, encoding="utf-8") as fh:
                if json.load(fh).get("source") == source and os.path.isfile(os.path.join(folder, f"{stem}.png")):
                    reused.append(stem)
                    continue
        except (OSError, ValueError):
            pass
        if env is None:
            env = {**check_execution.inherited_environment({}), **browser_service.ensure()}
        if not env.get("PLAYWRIGHT_MODULE"):
            problems.append("the harness has no browser on this host to render the screens")
            break
        width, height = (390, 844) if stem.endswith("-mobile") else (1440, 1000)
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screen_contract.mjs")
        r = check_execution.execute(["node", script, "mock", f"{SCREENS}/{n}", f"{SCREENS}/{stem}", str(width), str(height)],
                                    cwd=work, env=env, stall_after_s=120)
        if r.exit_code != 0:
            problems.append(f"{SCREENS}/{n} did not render: " + ((r.stdout or "") + (r.stderr or "")).strip()[-300:])
            continue
        with open(contract_path, encoding="utf-8") as fh:
            contract = json.load(fh)
        if not contract.get("elements"):
            problems.append(f"{SCREENS}/{n} has no theme component on it")
        contract["source"] = source
        with open(contract_path, "w", encoding="utf-8") as fh:
            json.dump(contract, fh, indent=1)
        rendered.append(stem)
    return {"rendered": rendered, "reused": reused, "problems": problems}


def journey_id(value) -> str:
    """A journey's id, compared by value: `J01`, `j1` and `J1` are one journey. The design lens wrote `J01` (the prompt's
    own example) while the lead's bar said `J1`, so every journey read as having no screen and the hand-over was held
    for a round (product run R002)."""
    return re.sub(r"(?<!\d)0+(?=\d)", "", str(value or "").strip().upper())


def journey_named(text: str, jid: str) -> bool:
    """Whether ``text`` names journey ``jid`` as a whole id, in any of its spellings (`J1`, `J01`, `j1`)."""
    m = re.fullmatch(r"(\D*)0*(\d+)", journey_id(jid))
    pattern = (re.escape(m.group(1)) + r"0*" + m.group(2)) if m else re.escape(journey_id(jid))
    return bool(re.search(r"(?<![\w-])" + pattern + r"(?![\w-])", text or "", re.I))


def screen_journeys(work: str) -> dict[str, list[str]]:
    """Each journey's screens, from the screen HTML: `<html data-journey="J01">` (several ids separated by spaces)."""
    out: dict[str, list[str]] = {}
    folder = os.path.join(work, SCREENS)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".html"))
    except OSError:
        return out
    for n in names:
        m = re.search(r'<html[^>]*\bdata-journey="([^"]+)"', read_text(work, f"{SCREENS}/{n}"))
        for jid in (m.group(1).split() if m else []):
            out.setdefault(journey_id(jid), []).append(os.path.splitext(n)[0])
    return out


def write_contracts(work: str, bar: list, roadmap: list) -> None:
    """`product/journeys.json` and `product/roadmap.json`: the lead's typed bar and roadmap, each journey with its screens
    and each roadmap step with an id. The markdown is written from the same data, for people."""
    shots = screen_journeys(work)
    journeys = [{**_mapping(j), "screens": shots.get(journey_id(_mapping(j).get("id")), [])} for j in _list(bar)
                if _mapping(j).get("id")]
    steps = [{"id": f"step-{n}", **_mapping(s)} for n, s in enumerate(_list(roadmap), 1) if _mapping(s).get("title")]
    write_text(work, JOURNEYS_JSON, json.dumps(journeys, indent=1) + "\n")
    write_text(work, ROADMAP_JSON, json.dumps(steps, indent=1) + "\n")


def contract_problems(work: str) -> list[str]:
    """Why the bar and roadmap cannot be the next stages' contract: a roadmap step naming no journey or an unknown one, a
    journey with no screen when the product has screens, a screen naming an unknown journey."""
    def load(path):
        try:
            return json.loads(read_text(work, path) or "[]")
        except ValueError:
            return []
    journeys, steps = load(JOURNEYS_JSON), load(ROADMAP_JSON)
    ids = {journey_id(_mapping(j).get("id")) for j in journeys}
    out = []
    for s in steps:
        s = _mapping(s)
        named = [str(x) for x in _list(s.get("journeys"))]
        unknown = [x for x in named if journey_id(x) not in ids]
        if not named:
            out.append(f"roadmap step '{s.get('title')}' names no journey of the bar")
        if unknown:
            out.append(f"roadmap step '{s.get('title')}' names journeys the bar does not have: {', '.join(unknown)}")
    folder = os.path.join(work, SCREENS)
    if os.path.isdir(folder) and any(n.endswith(".html") for n in os.listdir(folder)):
        shots = screen_journeys(work)
        out += [f"journey {j} has no screen (a screen names its journeys: <html data-journey=\"{j}\">)"
                for j in sorted(ids) if j not in shots]
        out += [f"screen(s) {', '.join(v)} name journey {k}, which the bar does not have"
                for k, v in shots.items() if k not in ids]
    return out


def screens(work: str) -> list[str]:
    """The mock screenshots (`product/ux/`), for the README and the console: those first, then the research's
    evidence. Sorted all together, 57 research files came before the mocks and the console showed 3 of 11 screens
    (product run R238)."""
    found = []
    for base, _dirs, files in os.walk(os.path.join(work, ROOT)):
        for name in files:
            if name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                found.append(os.path.relpath(os.path.join(base, name), work))
    return sorted(found, key=lambda p: (not p.startswith(UX + "/"), p))[:60]


def render_readme(work: str, *, request: str, why: str, spent: float, ceiling: float) -> str:
    """`product/README.md`: the hand-off. What the product is, the bar, the roadmap, the experience, why it stopped."""
    shots = [s for s in screens(work) if s.startswith(UX)]
    lines = ["# Product", "", f"The request: {request.strip()}", "",
             "This folder is the product team's output: who the product is for and why ours would be the best of its "
             "kind (`brief.md`), the bar it must meet (`bar.md`), the experience (`ux/`), what should be built, in "
             "order (`roadmap.md`), and every decision with its reason (`decisions.md`). The research behind it is in "
             "`research/`.", "", f"**Why the team stopped:** {why}", "", f"**Spent:** ${spent:.2f} of ${ceiling:.2f}", "",
             "## The experience", ""]
    lines += [f"![{os.path.basename(s)}]({os.path.relpath(s, ROOT)})" for s in shots[:20]] or ["(no screen was drawn)"]
    lines += ["", read_text(work, ROADMAP).strip() or "## Roadmap\n\n(none yet)", ""]
    return "\n".join(lines)
