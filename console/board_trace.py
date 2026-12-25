"""Audit trace of one work item (roadmap §7 open question #6, closure plan WP10).

A nondeterministic swarm must still be explainable to the precise-failure-mechanism bar (AGENTS.md):
*which agent, given which lessons and directives, at which base commit and contract revision, produced
which change, and what happened to it*. Every one of those is already an append-only fact on the board;
this folds them into one ordered timeline for an item. Pure read — a view over the boards (§4.8).
"""

from __future__ import annotations

import sys
from functools import cache
from pathlib import Path

_WORKERS = Path(__file__).resolve().parents[1] / "workers"
if str(_WORKERS) not in sys.path:
    sys.path.insert(0, str(_WORKERS))

from common import actors, blackboard as bb  # noqa: E402

_KINDS = ("item", "state", "dispatch", "swarm_report", "directive", "lesson", "exception", "spend")


def _about(kind: str, author: str, data: dict, item: str) -> bool:
    if kind in ("item",):
        return str(data.get("id")) == item
    if kind == "directive":
        return str(data.get("target")) in (item, "team", f"agent:{item}") or data.get("op") == "lift"
    if kind == "lesson":
        return item in str(data.get("provenance") or "") or author.endswith(item) or author == item
    if kind == "spend":
        a = str(data.get("author") or author)
        return a in (f"implementer:{item}", f"review_{item}", f"acceptance:{item}") or a.startswith(f"implementer:{item}_c")
    return str(data.get("item")) == item


def _summary(kind: str, d: dict, *, author="", label=actors.sender_label) -> str:
    if kind in ("state", "directive"):
        by = label(d.get("by") or author or "")
    if kind == "state":
        return f"{d.get('state')}" + (f" — {d.get('reason')}" if d.get("reason") else "") + f" (by {by})"
    if kind == "dispatch":
        return (f"started in round {d.get('round')} on rung {d.get('rung')} ({d.get('rungReason') or 'no reason given'})"
                + (f"; its reviewer on rung {d.get('reviewRung')} ({d.get('reviewRungReason')})"
                   if d.get("reviewRung") is not None else "")
                + (f"; spend cap ${float(d['capUsd']):.2f} per session" if d.get("capUsd") is not None else ""))
    if kind == "swarm_report":
        return (f"agent: {'done' if d.get('done') else 'not done'}: {d.get('summary') or ''}"
                + (f" ({len(d.get('files') or [])} files)" if d.get("files") else "")
                + f"; review {'accepted' if d.get('accepted') else 'did not accept'}"
                + (f": {d.get('reviewNotes')}" if d.get("reviewNotes") else ""))
    if kind == "directive":
        if d.get("op") == "lift":
            return f"lifted directive {d.get('lifts')} (by {by})"
        if d.get("op") == "exempt":
            return f"{by} exempted {d.get('item')} from directive {d.get('exempts')}: {d.get('reason') or ''}"
        return f"directive [{d.get('urgency') or 'advisory'}] from {by}: {d.get('text')}"
    if kind == "lesson":
        if d.get("op") == "retract":
            return f"retracted lesson: {d.get('text')}"
        return f"lesson [{d.get('kind') or 'verified'}, {d.get('confidence')}]: {d.get('text')}"
    if kind == "exception":
        return f"exception {d.get('kind')} {'resolved' if d.get('resolved') else 'raised'}: {d.get('detail')}"
    if kind == "spend":
        return f"spend ${float(d.get('usd') or 0):.3f} ({d.get('author')})"
    if kind == "item":
        return f"defined: {d.get('title') or d.get('description') or d.get('id')}"
    return str({k: v for k, v in d.items() if k in ("decision", "outcome", "revision", "candidate", "paths")})


def item_timeline(correlation_id: str, item_id: str) -> list[dict]:
    """Every fact about one item, oldest first: ``[{ts, kind, author, summary, data}]``."""
    events = []
    label = cache(actors.sender_label)
    for kind in _KINDS:
        for f in bb.read_facts(correlation_id, kind=kind):
            d = f.get("data") or {}
            if _about(kind, str(f.get("author") or ""), d, item_id):
                events.append({"ts": f.get("ts"), "kind": kind, "author": f.get("author"),
                               "summary": _summary(kind, d, author=f.get("author"), label=label), "data": d})
    events.sort(key=lambda e: e["ts"] or 0)
    return events


_STATUS = {"A": "created", "M": "updated", "D": "deleted", "R": "updated"}


def item_files(correlation_id: str, item_id: str, run_changes: dict[str, str] | None = None) -> dict:
    """The files one item's task created, updated and deleted: ``{"files": [{path, status, by}], "source"}``.

    Each session's own record of what it did to the tree is on the item's reports (``changes`` for its agent,
    ``reviewChanges`` for its reviewer), one per attempt; folded in order they give the item's net effect (a
    file created and then deleted by the same item is not listed). Teammates work in the same tree at the same
    time, so a session's record can hold a path another item changed meanwhile: a path another item reported
    as its own, and this one did not, is left to that item.

    A run from before sessions recorded this has only each agent's own list (``files``, and the reviewer's
    ``fixed``): those paths are shown with what the whole run did to them (``run_changes``, the run's diff
    against where it started), and ``source`` says so."""
    reports = [f.get("data") or {} for f in bb.read_facts(correlation_id, kind="swarm_report")]
    mine = [r for r in reports if str(r.get("item")) == item_id]
    others = {str(p) for r in reports if str(r.get("item")) != item_id for p in (r.get("files") or [])}
    own = {str(p) for r in mine for p in (r.get("files") or []) + (r.get("reviewFixed") or [])}
    net: dict[str, dict] = {}
    recorded = False
    for r in mine:
        for by, key in (("its agent", "changes"), ("its reviewer", "reviewChanges")):
            if key in r:
                recorded = True
            for c in r.get(key) or []:
                path, now = str(c.get("path") or ""), _STATUS.get(str(c.get("status") or "M")[:1], "updated")
                if not path or (path in others and path not in own):
                    continue
                before = net.get(path, {}).get("status")
                if before == "created" and now == "deleted":
                    net.pop(path)          # made and removed by this item: no net change
                    continue
                status = "created" if before == "created" else "updated" if before == "deleted" and now == "created" else now
                net[path] = {"path": path, "status": status, "by": by}
    source = "sessions"
    if not recorded:
        source = "reports"
        for r in mine:
            for by, key in (("its agent", "files"), ("its reviewer", "reviewFixed")):
                for path in r.get(key) or []:
                    path = str(path)
                    status = _STATUS.get(str((run_changes or {}).get(path) or "M")[:1], "updated")
                    net.setdefault(path, {"path": path, "status": status, "by": by})
    order = {"created": 0, "updated": 1, "deleted": 2}
    return {"files": sorted(net.values(), key=lambda f: (order[f["status"]], f["path"])), "source": source,
            "reported": bool(mine)}
