"""The construction read model — the tracking / learning / review boards (roadmap Phase 2, §4.2).

``common/blackboard.py`` holds only the generic append-log mechanics and deliberately
encodes **no** construction semantics ("the construction read model is built later (roadmap Phase
2)"). This module is that read model: it names the construction fact kinds, provides thin writers for
them, and — the part that makes a pile of append-only facts into *a team's shared state* — **folds**
the log into the current tracking-board kanban, the learning board, and the review board.

Three boards, one append-only log (§4.2 "mixing them is a defect" — they are *kinds*, not stores):

  * **Tracking board** — the living backlog. An ``item`` fact defines a work item; a ``state`` fact
    records a transition (``backlog → ready → in_progress → review → done``, or ``blocked`` /
    ``reopened``). The current board is the fold: the latest state per item wins, so the Lead mutates
    the board by appending, never by rewriting — consistent with the lock-free substrate guarantee.
  * **Learning board** — ``lesson`` facts (text + provenance + confidence, H10/H15). Shared live
    within a run and foldable across runs.
  * **Review / feedback board** — ``review`` facts (a peer-review verdict on an item, H8) and
    ``directive`` facts (steering/constraints, H16: the author field *is* the authority).

Everything here is pure except the thin writers and ``fold_board`` (which reads the board then folds
with the pure ``_fold``). The ``@worker_task`` wrappers live in ``campaign/tasks.py``. File ownership
(``file_ownership``), spend (``budget_gate``), and reopen/retry (convergence) are separate kinds on
the same log and are folded by their own modules; this module references their verdicts, not their
storage.

**One steering channel.** The substrate also offers an agent-to-agent message bus (``send_message`` /
``read_inbox``), which the security swarm uses. The construction team deliberately has ONE channel —
directives on this board — because every directive needs an author-derived authority, a lifecycle, a
place in the audit trail and delivery into running sessions (H11/H16); a second, unaccounted channel
would bypass all four (simplicity policy).
"""

from __future__ import annotations

import uuid

from common import blackboard as bb

# ─────────────────────────── fact kinds (the three boards) ────────────────────
ITEM_KIND = "item"          # tracking board: a work-item definition
STATE_KIND = "state"        # tracking board: an item state transition
LESSON_KIND = "lesson"      # learning board: a lesson/gotcha/invariant
REVIEW_KIND = "review"      # review board: a peer-review verdict on an item
DIRECTIVE_KIND = "directive"  # review board: steering/constraint (author = authority)
EXCEPTION_KIND = "exception"  # review board: an escalation notice for awareness (H7); never awaits a human

# ─────────────────────────── tracking-board states ───────────────────────────
BACKLOG = "backlog"
READY = "ready"
IN_PROGRESS = "in_progress"
REVIEW = "review"
BLOCKED = "blocked"
REOPENED = "reopened"
DONE = "done"
# Its attempt waits in its round for money (swarm/tasks.py _budget_gate): an approver has been asked for what the
# waiting work lacks, and it starts the moment the money is there. It was "backlog" with a reason saying so, and run
# R134's board showed two such items as "Queued" under dependencies that were done (2026-12-04).
BUDGET = "budget"

# States that still need work done on them (the board is not drained while any item is here).
OPEN_STATES = frozenset({BACKLOG, BUDGET, READY, IN_PROGRESS, REVIEW, REOPENED})
# Not started, waiting: for what it depends on (backlog), held (blocked), or for budget.
WAITING_STATES = (BACKLOG, BUDGET, BLOCKED)


from common.shapes import lines as _lines


def _mapping(value: object) -> dict:
    return {str(k): v for k, v in value.items()} if isinstance(value, dict) else {}


def _listed(value: object) -> list:
    return value if isinstance(value, list) else []


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


DOC_SUFFIXES = (".md", ".markdown", ".rst", ".txt", ".adoc")
_DOC_WORDS = {"docs", "doc", "documentation", "design", "spec", "specification", "research", "adr", "report"}


def deliverable_of(item: dict) -> str:
    """What an item produces: ``code`` (source + tests) or ``docs`` (design docs, specs, ADRs, research
    notes). Agents are not always asked to build code — a design item's output is documents, which need
    no executable acceptance tests and are reviewed against their criteria. Taken from the planner's
    ``deliverable`` when given; otherwise inferred: an item whose every file is a document is ``docs``."""
    item = _mapping(item)
    declared = _str(item.get("deliverable")).strip().lower()
    if declared:
        return "docs" if declared in _DOC_WORDS else "code"
    files = [str(f) for f in _listed(item.get("files")) if str(f).strip()]
    return "docs" if files and all(f.lower().endswith(DOC_SUFFIXES) for f in files) else "code"


# ─────────────────────────── thin writers (append one fact) ───────────────────
def post_item(correlation_id: str, author: str, item: dict, *, backend=None) -> str:
    """Append a work-item definition to the tracking board. ``item`` carries the durable fields
    (id, title, kind, dependsOn, files, acceptanceCriteria, checks, priority); its live *state* is a
    separate transition fact, so re-defining an item never clobbers its progress."""
    item = _mapping(item)
    data = {
        "id": _str(item.get("id")).strip(),
        "title": _str(item.get("title")).strip() or _str(item.get("description")).strip(),
        "description": _str(item.get("description")).strip(),
        "kind": _str(item.get("kind")).strip() or "feature",
        "deliverable": deliverable_of(item),
        "dependsOn": [str(d).strip() for d in _listed(item.get("dependsOn")) if str(d).strip()],
        "replaceDependsOn": item.get("replaceDependsOn") is True,  # an empty list alone means "unchanged"
        "files": [str(f).strip() for f in _listed(item.get("files")) if str(f).strip()],
        # Criteria written as one text (a planner's paragraph) are criteria, not nothing (run R160).
        "acceptanceCriteria": _lines(item.get("acceptanceCriteria")),
        # reviewCriteria are the peer reviewer's CHECK (H8/H13): checked at review, deliberately NOT
        # shown to the implementer, so the author cannot teach to the test and review catches what the
        # shared spec + automated tests do not.
        "reviewCriteria": _lines(item.get("reviewCriteria")),
        "checks": _listed(item.get("checks")),
        "priority": item.get("priority") if isinstance(item.get("priority"), (int, float)) else 0,
        # Frozen acceptance tests written for this item by a DIFFERENT agent before implementation
        # (H13, closure plan WP6), and the commands that run them (the item's own green gate).
        "acceptanceTests": [str(p) for p in _listed(item.get("acceptanceTests")) if str(p).strip()],
        "testCommands": _listed(item.get("testCommands")),
        # The frozen test passed before any work while the item's files already existed: kept as the
        # gate, the implementer confirms the criteria are met (or strengthens it) instead of rebuilding.
        "greenBeforeWork": item.get("greenBeforeWork") is True,
    }
    return bb.post_fact(correlation_id, author, ITEM_KIND, data, backend=backend)


def set_state(correlation_id: str, author: str, item_id: str, state: str, *,
              reason: str = "", attempt: int | None = None, assignee: str = "",
              waiting_for: str = "", backend=None) -> str:
    """Append a state transition for one item. The current board is the latest transition per item."""
    data = {"item": str(item_id), "state": str(state), "by": str(author), "reason": str(reason)}
    data["waitingFor"] = waiting_for
    if attempt is not None:
        data["attempt"] = int(attempt)
    if assignee:
        data["assignee"] = str(assignee)
    return bb.post_fact(correlation_id, author, STATE_KIND, data, backend=backend)


def post_lesson(correlation_id: str, author: str, text: str, *, confidence: str = "medium",
                provenance: str = "", refs: list | None = None, kind: str = "verified",
                backend=None) -> str:
    """Append a lesson to the learning board (H10/H15: provenance + confidence travel with it so a
    reader can distrust an unverified opinion and a later check can invalidate a stale one). ``kind`` is
    ``verified`` (derived from an outcome: integrated, green, reviewed) or ``opinion`` (an agent's own
    assertion — capped at medium confidence and never promoted to a constraint)."""
    kind = "opinion" if str(kind) == "opinion" else "verified"
    if kind == "opinion" and str(confidence) == "high":
        confidence = "medium"
    data = {"text": str(text), "confidence": str(confidence), "provenance": str(provenance),
            "refs": [str(r) for r in (refs or [])], "kind": kind}
    return bb.post_fact(correlation_id, author, LESSON_KIND, data, backend=backend)


def post_exception(correlation_id: str, author: str, item: str, kind: str, detail: str, *, backend=None) -> str:
    """An escalation notice for the people watching (the console's board, WhatsApp): for awareness, never awaited."""
    return bb.post_fact(correlation_id, author, EXCEPTION_KIND,
                        {"item": str(item), "kind": str(kind), "detail": str(detail), "resolved": False}, backend=backend)


def post_directive(correlation_id: str, author: str, target: str, text: str, *,
                   authority: str = "agent", sticky: bool = True, urgency: str = "advisory",
                   expires_after_waves: int | None = None, supersedes: str = "",
                   backend=None) -> str:
    """Append a steering directive/constraint (§4.4, H16). ``author`` is who said it = its authority;
    ``target`` is an item id, ``agent:<id>``, ``role:<name>``, or ``team``. ``urgency`` is
    ``advisory`` (injected into a running agent at its next tool boundary) or ``blocking`` (stops the
    running agent; the item is re-opened with the directive, H11)."""
    data = {"id": uuid.uuid4().hex[:12], "target": str(target), "text": str(text), "by": str(author),
            "authority": str(authority), "sticky": bool(sticky),
            "urgency": "blocking" if str(urgency) == "blocking" else "advisory"}
    # Constraint lifecycle (H16): a constraint can lapse after N waves, replace an earlier one, or be
    # lifted — sticky is the default, never "forever by construction".
    if expires_after_waves:
        data["expiresAfterWaves"] = int(expires_after_waves)
    if supersedes:
        data["supersedes"] = str(supersedes)
    return bb.post_fact(correlation_id, author, DIRECTIVE_KIND, data, backend=backend)


def lift_directive(correlation_id: str, author: str, directive_id: str, reason: str = "", *,
                   backend=None) -> str:
    """Lift (retire) a sticky directive/constraint by id (H16 lifecycle)."""
    return bb.post_fact(correlation_id, author, DIRECTIVE_KIND,
                        {"op": "lift", "lifts": str(directive_id), "by": str(author), "reason": str(reason),
                         "target": ""}, backend=backend)


def with_authority(directives: list, *, humans: set | None = None) -> list[dict]:
    """Directives with authority DERIVED from their author (H16): a directive claiming ``human`` from an
    author who is not a registered human ranks as an agent's. Monitor/agent authors keep theirs."""
    from common import actors
    humans = actors.human_emails() if humans is None else humans
    out = []
    for d in directives or []:
        d = _mapping(d)
        by = str(d.get("by") or "")
        out.append({**d, "claimedAuthority": str(d.get("authority") or "agent"),
                    "authority": actors.authority_of(by, humans=humans)})
    return out


def active_directives(directives: list, *, wave_ts: list | None = None) -> list[dict]:
    """The directives still in force (H16 lifecycle): drop lift records, lifted or superseded
    directives, and any whose ``expiresAfterWaves`` have elapsed (counted in waves started after it was
    posted). Oldest first."""
    ds = [_mapping(d) for d in directives or []]
    dead = {str(d.get("lifts")) for d in ds if d.get("op") == "lift"}
    exempt: dict[str, list[str]] = {}
    for d in ds:
        if d.get("op") == "exempt":
            exempt.setdefault(str(d.get("exempts")), []).append(str(d.get("item")))
    dead |= {str(d.get("supersedes")) for d in ds if d.get("supersedes")}
    waves = sorted(float(t) for t in (wave_ts or []))
    out = []
    for d in ds:
        if d.get("op") in ("lift", "exempt") or (d.get("id") and str(d.get("id")) in dead):
            continue
        if str(d.get("id")) in exempt:
            d = {**d, "exempt": exempt[str(d.get("id"))]}
        n = d.get("expiresAfterWaves")
        if isinstance(n, int) and n > 0 and sum(1 for t in waves if t > float(d.get("ts") or 0)) > n:
            continue
        out.append(d)
    return out


def obsolete_install_lesson(text: str) -> bool:
    """Exclude the previous installer's automatic advice, including on resumed runs."""
    return (text.startswith("`") and "` could not be installed: " in text
            and "Make the work and its checks run without it." in text)


def live_lessons(lessons: list, *, repo: str | None = None) -> list[dict]:
    """Lessons safe to feed agents (H10/H15): drop retracted ones (swarm-wide) and, when the shared repo
    is given, any whose refs no longer resolve there (file gone, or ``path::symbol`` symbol gone)."""
    from common import lesson_refs
    ls = [_mapping(x) for x in lessons or []]
    retracted = {str(x.get("text")) for x in ls if x.get("op") == "retract"}
    out = []
    for x in ls:
        if obsolete_install_lesson(str(x.get("text"))) or x.get("op") == "retract" or str(x.get("text")) in retracted:
            continue
        if repo and lesson_refs.stale_refs(repo, x.get("refs")):
            continue
        out.append(x)
    return out


def open_exceptions(exceptions: list) -> list[dict]:
    """Fold the exception log by (item, kind): the latest fact wins, keep only the still-open ones."""
    latest: dict[tuple, dict] = {}
    for ex in exceptions:
        ex = _mapping(ex)
        latest[(str(ex.get("item")), str(ex.get("kind")))] = ex
    return [ex for ex in latest.values() if not ex.get("resolved")]


# ─────────────────────────── the fold (pure) ─────────────────────────────────
def _fold(item_facts: list[dict], state_facts: list[dict]) -> dict:
    """Pure fold: item definitions + state transitions -> ``{item_id: current item}``.

    An item's durable fields come from its latest ``item`` fact; its live state from its latest
    ``state`` transition (facts arrive oldest-first, so the last write wins). An item with no state
    transition yet sits in ``backlog``."""
    items: dict[str, dict] = {}
    for fact in item_facts:
        data = _mapping(fact.get("data"))
        iid = _str(data.get("id")).strip()
        if not iid:
            continue
        prev = items.get(iid, {})
        items[iid] = {
            **prev,
            "id": iid,
            "title": _str(data.get("title")) or prev.get("title", ""),
            "description": _str(data.get("description")) or prev.get("description", ""),
            "kind": _str(data.get("kind")) or prev.get("kind", "feature"),
            "deliverable": _str(data.get("deliverable")) or prev.get("deliverable") or deliverable_of(data),
            "dependsOn": (_listed(data.get("dependsOn")) if data.get("replaceDependsOn")
                          else _listed(data.get("dependsOn")) or prev.get("dependsOn", [])),
            "files": _listed(data.get("files")) or prev.get("files", []),
            "acceptanceCriteria": _lines(data.get("acceptanceCriteria")) or prev.get("acceptanceCriteria", []),
            "reviewCriteria": _lines(data.get("reviewCriteria")) or prev.get("reviewCriteria", []),
            "checks": _listed(data.get("checks")) or prev.get("checks", []),
            "priority": data.get("priority", prev.get("priority", 0)),
            "acceptanceTests": _listed(data.get("acceptanceTests")) or prev.get("acceptanceTests", []),
            "testCommands": _listed(data.get("testCommands")) or prev.get("testCommands", []),
            "greenBeforeWork": bool(data.get("greenBeforeWork")) or bool(prev.get("greenBeforeWork")),
            "state": prev.get("state", BACKLOG),
            "attempt": prev.get("attempt", 0),
            "assignee": prev.get("assignee", ""),
            "reason": prev.get("reason", ""),
        }
    for fact in state_facts:
        data = _mapping(fact.get("data"))
        iid = _str(data.get("item")).strip()
        if iid not in items:
            # A transition may reference an item defined later in the same list or not at all; keep a
            # minimal shell so the board never silently drops a referenced item.
            items[iid] = {"id": iid, "title": "", "description": "", "kind": "feature",
                          "dependsOn": [], "files": [], "acceptanceCriteria": [], "reviewCriteria": [],
                          "checks": [], "priority": 0, "state": BACKLOG, "attempt": 0, "assignee": "", "reason": ""}
        cur = items[iid]
        cur["state"] = _str(data.get("state")) or cur["state"]
        if isinstance(data.get("attempt"), (int, float)):
            cur["attempt"] = int(data["attempt"])
        if data.get("assignee"):
            cur["assignee"] = _str(data.get("assignee"))
        cur["waitingFor"] = _str(data.get("waitingFor"))
        cur["reason"] = _str(data.get("reason"))
        cur["by"] = _str(data.get("by"))  # who moved it last: a person's reopen is work to do (reopened_by_people)
    return items


def fold_board(correlation_id: str, *, backend=None) -> dict:
    """Read the board and fold it into ``{items, lessons, reviews, directives}``. Items is a map
    ``{id: current item}``; the others are oldest-first lists of their fact data."""
    item_facts = bb.read_facts(correlation_id, kind=ITEM_KIND, backend=backend)
    state_facts = bb.read_facts(correlation_id, kind=STATE_KIND, backend=backend)
    lessons = [{**(f.get("data") or {}), "author": f.get("author"), "ts": f.get("ts")}
               for f in bb.read_facts(correlation_id, kind=LESSON_KIND, backend=backend)
               if not obsolete_install_lesson(str((f.get("data") or {}).get("text")))]
    reviews = [{**(f.get("data") or {}), "ts": f.get("ts")}
               for f in bb.read_facts(correlation_id, kind=REVIEW_KIND, backend=backend)]
    directives = [{**(f.get("data") or {}), "ts": f.get("ts")}
                  for f in bb.read_facts(correlation_id, kind=DIRECTIVE_KIND, backend=backend)]
    exceptions = [f.get("data") or {} for f in bb.read_facts(correlation_id, kind=EXCEPTION_KIND, backend=backend)]
    return {"items": _fold(item_facts, state_facts), "lessons": lessons,
            "reviews": reviews, "directives": directives, "exceptions": exceptions}


def reopened_by_people(board: dict, *, humans: set | None = None) -> list[dict]:
    """The items a person reopened that are still open: each item with ``asks``, what the person said to it.
    A reopen is the person asking for that work again, and nothing dispatched it: product run R183 handed
    over DELIVERED with `scene-frames` and `character-bible` still "reopened" by the person at minute 181,
    their directive ("I asked for REAL people…") aimed at items no session was working."""
    from common import actors
    humans = actors.human_emails() if humans is None else humans
    out = []
    for iid, it in (_mapping(board).get("items") or {}).items():
        it = _mapping(it)
        if it.get("state") != REOPENED or actors.authority_of(str(it.get("by") or ""), humans=humans) != "human":
            continue
        asks = [str(d.get("text") or "").strip() for d in _mapping(board).get("directives") or []
                if _mapping(d).get("target") == iid and str(d.get("text") or "").strip()
                and actors.authority_of(str(d.get("by") or ""), humans=humans) == "human"]
        out.append({**it, "id": str(iid), "asks": asks})
    return out


def all_done(items: dict) -> bool:
    """Every defined item reached ``done`` (the system-level 'done', H2)."""
    return bool(items) and all(it.get("state") == DONE for it in items.values())


def is_drained(items: dict) -> bool:
    """No item is in an open state — the cycle has nothing left to do (all items are ``done`` or
    terminally ``blocked``). Distinct from ``all_done``: a drained board may still have blocked items,
    which is an honest NO-GO, not convergence."""
    return not any(it.get("state") in OPEN_STATES for it in items.values())


QA_HANDOFF = "QA's:"   # the reason an item planned in a build carries when its work is QA's (swarm/tasks.py open_planned)


def for_qa(item: dict) -> bool:
    """Whether a planned item is QA's work (a journey, load or screen check): it never runs in a build, so a build's
    board neither shows nor counts it. Run face0176's board showed repair-j5-native-undo-completion as queued work all
    day, and counted it in the build's progress (2026-12-03)."""
    return str(_mapping(item).get("reason") or "").startswith(QA_HANDOFF)


def board_rollup(board: dict) -> dict:
    """A human-digestible summary of the board (H7 — the thing a monitor maintains and a human reads
    instead of the raw firehose). Counts per state, progress, and open review/learning volume."""
    items = _mapping(board.get("items"))
    counts: dict[str, int] = {}
    for it in items.values():
        st = str(it.get("state") or BACKLOG)
        counts[st] = counts.get(st, 0) + 1
    total = len(items)
    done = counts.get(DONE, 0)
    open_reviews = sum(1 for r in _listed(board.get("reviews")) if _str(_mapping(r).get("verdict")) == "changes")
    open_exc = open_exceptions(_listed(board.get("exceptions")))
    return {
        "total": total, "done": done,
        "counts": counts,
        "openStates": {s: counts.get(s, 0) for s in OPEN_STATES if counts.get(s)},
        "blocked": counts.get(BLOCKED, 0),
        "lessons": len(_listed(board.get("lessons"))),
        "openReviews": open_reviews,
        "directives": len(_listed(board.get("directives"))),
        "openExceptions": len(open_exc),
        "allDone": all_done(items),
        "drained": is_drained(items),
        "progress": (done / total) if total else 0.0,
    }
