"""What a build round decides once its work is measured and its lead has reviewed it: delivered, the next round's items,
or a question to an approver. Pure: the same inputs give the same decision. `swarm_round` gathers the inputs and
applies the decision; formal/rounds models these rules and replays them against this module (`make prove-rounds`).

The rules:
- **Delivered** when every check and every screen is green and the lead names no more work.
- **Every red is answered:** a lead item that names it (`fixes`), a check the lead settles itself in its review
  (`lead_retired`: one it retires, or one whose own script it changed, which the next measurement runs), or an item the
  harness hands out. Reds were handed out only when the lead named nothing, so screen items blocked journey reds (R177,
  round 5).
- **Fair hand-out:** reds are grouped (screens by route, checks by diagnostic evidence). The groups handed out least
  often go first, and a group handed out again goes one rung up. The same 8 screens went out six rounds running
  (R177).
- **No empty round:** a round with no item does not run. The run asks instead.
- **Planned work is work:** items planned earlier and still open (left out of a round for budget, or never started)
  are in the next round's graph, so the run carries on with them and asks nobody. Run R098's first round planned
  33 items, built the 26 its budget reserved for, and then asked an approver for "rounds" at round 1 of 8 "with nothing
  it can hand out", the other 7 waiting (2026-12-03).
- **Never INCOMPLETE with work left:** out of rounds or out of money with work left, the run asks an approver for more
  and waits. It ends without delivering only when the approver says no. R177 ended INCOMPLETE at its round cap with
  4 reds and $0 asked.
"""
from __future__ import annotations

import hashlib
import math
import re

SCREEN_PREFIX = "screen:"


def group_of(red: dict) -> str:
    """The group a red belongs to: a screen by its route (its desktop and phone views together), a check by its area."""
    rid = str(red.get("id") or "check")
    if rid.startswith(SCREEN_PREFIX):
        return SCREEN_PREFIX + (str(red.get("route") or "").split("?")[0] or rid[len(SCREEN_PREFIX):])
    from common.check_outcomes import diagnosis
    kind, evidence = diagnosis(red)
    if kind and not red.get("finding"):
        return kind + "-" + hashlib.sha256(evidence.encode()).hexdigest()[:16]
    return rid.split("-")[0]


def hand_out(reds: list[dict], *, handed: dict[str, int], slots: int) -> list[dict]:
    """The groups of ``reds`` to hand out, at most ``slots`` of them: least handed out first, then screens after checks
    (a check is a journey that does not work; a screen is how it looks), then by name. Each group says how often it was
    handed out before, so its item runs a rung up."""
    groups: dict[str, list[dict]] = {}
    for r in reds:
        groups.setdefault(group_of(r), []).append(r)
    order = sorted(groups, key=lambda g: (handed.get(g, 0), g.startswith(SCREEN_PREFIX), g))
    return [{"group": g, "reds": groups[g], "before": handed.get(g, 0)} for g in order[:max(slots, 0)]]


def decide(*, all_green: bool, reds: list[dict], lead_items: list[dict], lead_retired: list[str], round_no: int,
           max_rounds: int, spent: float, ceiling: float, width: int, handed: dict[str, int], carried: int = 0) -> dict:
    """``{"delivered", "groups", "ask", "stop"}``.

    ``carried``: how many planned items are still open and go into the next round's graph (they are work, though
    neither the lead nor a red names them). Only exhaustion of the total pauses work for funding.

    ``groups``: the reds the harness hands out (``hand_out``) beside ``lead_items``. ``ask``: "" or "budget" or "rounds",
    a question for an approver before the next round (the run waits for it; a no ends the run). ``stop``: only a
    delivered run stops by itself."""
    delivered = all_green and not lead_items
    if delivered:
        return {"delivered": True, "groups": [], "ask": "", "stop": True}
    # A red is the lead's when an item names it in `fixes`, or when its id is written in an item's id, title or brief:
    # a lead that forgot `fixes` would otherwise have its work handed out a second time.
    text = " ".join(f"{x.get('id', '')} {x.get('title', '')} {x.get('brief', '')}" for x in lead_items)
    named = {str(f) for x in lead_items for f in (x.get("fixes") or [])} | {
        str(r.get("id")) for r in reds if str(r.get("id") or "")
        and re.search(r"(?<![\w:-])" + re.escape(str(r.get("id"))) + r"(?![\w:-])", text)}  # the whole id, not inside a word
    open_reds = [r for r in reds if str(r.get("id")) not in named and str(r.get("id")) not in set(lead_retired)]
    # The harness's share of the round: what the lead's items leave, and never less than half the width, so the
    # lead's items cannot starve the reds (nor the reds the lead).
    slots = max(width - len(lead_items), math.ceil(width / 2)) if width > 0 else len(open_reds)
    groups = hand_out(open_reds, handed=handed, slots=slots)
    work_left = bool(lead_items or groups or carried > 0)
    ask = ""
    if not work_left:
        ask = "rounds"  # not green, nothing to hand out: a person looks (a round would repeat the last one)
    elif ceiling > 0 and spent >= ceiling:
        ask = "budget"
    elif round_no >= max_rounds:
        ask = "rounds"
    return {"delivered": False, "groups": groups, "ask": ask, "stop": False}
