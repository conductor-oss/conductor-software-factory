"""Does a screen of the app match its mock? Decided by code, from two contracts made by the same extractor
(common/screen_contract.mjs): the product team's mock HTML and the live page.

Every theme component of the mock must be on the page:
- the same component classes, ignoring `--` modifiers, which are compared as a variant;
- the same text, unless the mock marks it `data-dynamic`;
- in the same document order;
- a large component keeps its width and horizontal place, within a tolerance.

Each difference is named the way a builder fixes it. Build 9e3d4d7d's screens were handed back round after round
because a model asked to compare two images never opened them (UI template RCA, 2026-11-30); this decides the same
question the same way every time, in milliseconds.
"""
from __future__ import annotations

import json
import os

POSITION_TOLERANCE = 0.08   # of the viewport's width
SIZE_TOLERANCE = 0.15       # relative width
LARGE = 0.2                 # a component this wide (of the viewport) keeps its width and place
MAX_DIFFERENCES = 25


def _base(classes: list[str]) -> tuple[str, ...]:
    return tuple(sorted(c for c in classes if "--" not in c))


def _variants(classes: list[str]) -> tuple[str, ...]:
    return tuple(sorted(c for c in classes if "--" in c))


def _label(e: dict) -> str:
    name = " ".join(_base(e.get("classes") or [])) or e.get("tag") or "?"
    text = e.get("text")
    return f"{name} '{text[:60]}'" if text else name


def compare(mock: dict, app: dict) -> dict:
    """``{"ok", "differences", "matched", "of"}``: every mock component found on the page, or why not."""
    want = [e for e in mock.get("elements") or [] if e.get("visible", True)]
    have = [e for e in app.get("elements") or [] if e.get("visible", True)]
    used: set[int] = set()
    differences: list[str] = []
    last = -1
    matched = 0
    for m in want:
        base, text = _base(m.get("classes") or []), m.get("text")

        def fits(a: dict) -> bool:
            return _base(a.get("classes") or []) == base and (text is None or (a.get("text") or "") == text)
        j = next((k for k in range(last + 1, len(have)) if k not in used and fits(have[k])), None)
        out_of_order = False
        if j is None:
            j = next((k for k in range(len(have)) if k not in used and fits(have[k])), None)
            out_of_order = j is not None
        if j is None:
            same_kind = next((k for k in range(last + 1, len(have)) if k not in used
                              and _base(have[k].get("classes") or []) == base), None)
            if same_kind is not None and text is not None:
                differences.append(f"text: {_label(m)} is '{(have[same_kind].get('text') or '')[:60]}' on the page")
                used.add(same_kind)
                last = same_kind
            else:
                differences.append(f"missing: {_label(m)}")
            continue
        used.add(j)
        matched += 1
        a = have[j]
        if out_of_order:
            differences.append(f"order: {_label(m)} is out of place (it comes earlier or later than in the mock)")
        else:
            last = j
        if _variants(m.get("classes") or []) != _variants(a.get("classes") or []):
            differences.append(f"variant: {_label(m)} is {list(_variants(a.get('classes') or [])) or 'plain'}, "
                               f"the mock's is {list(_variants(m.get('classes') or [])) or 'plain'}")
        mb, ab = m.get("box") or [0, 0, 0, 0], a.get("box") or [0, 0, 0, 0]
        if mb[2] >= LARGE:
            if abs(ab[2] - mb[2]) > SIZE_TOLERANCE * mb[2]:
                differences.append(f"width: {_label(m)} is {ab[2]:.0%} of the screen's width, the mock's is {mb[2]:.0%}")
            if abs(ab[0] - mb[0]) > POSITION_TOLERANCE:
                differences.append(f"place: {_label(m)} starts at {ab[0]:.0%} of the width, the mock's at {mb[0]:.0%}")
    return {"ok": not differences, "differences": differences[:MAX_DIFFERENCES], "more": max(0, len(differences) - MAX_DIFFERENCES),
            "matched": matched, "of": len(want)}


def _read(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def results(work: str, screens: list[dict], *, mocks_dir: str, shots_dir: str) -> list[dict]:
    """One harness result per screen of the table (``screen:<mock name>``), in the measurement's result shape."""
    out = []
    for e in screens:
        name = os.path.splitext(os.path.basename(str(e.get("mock") or "")))[0]
        # ``retired``: the lead ruled its remaining differences accepted (seed data, stale mock copy): it is not compared
        # any more, while screens-render still opens its route (a page that errors still fails that check).
        if not name or e.get("skip") or e.get("retired"):
            continue
        mock = _read(os.path.join(work, mocks_dir, f"{name}.contract.json"))
        app = _read(os.path.join(work, shots_dir, f"{name}.json"))
        route = str(e.get("route") or "")
        cmd = f"harness: the screen at {route or name} matches its mock ({name})"
        if mock is None:
            continue  # a hand-over without screen contracts (PNG-only mocks): nothing to compare by code
        if app is None:
            out.append({"id": f"screen:{name}", "command": cmd, "exitCode": 1, "seconds": 0, "stalled": False,
                        "route": route, "output": f"FAIL: the screen at {route or '?'} was not rendered "
                                                  f"(no {shots_dir}/{name}.json): see the screens-render check"})
            continue
        r = compare(mock, app)
        lines = ([f"PASS: all {r['of']} theme components of the mock are on the page"] if r["ok"] else
                 [f"FAIL: {len(r['differences']) + r['more']} difference(s) from {mocks_dir}/{name}.html "
                  f"({r['matched']} of {r['of']} components found):"] + [f"- {d}" for d in r["differences"]]
                 + ([f"- … and {r['more']} more"] if r["more"] else []))
        out.append({"id": f"screen:{name}", "command": cmd, "exitCode": 0 if r["ok"] else 1, "seconds": 0,
                    "stalled": False, "route": route, "output": "\n".join(lines)})
    return out
