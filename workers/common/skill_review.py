"""The loop of a required review skill: what each pass found, what the lead ruled, and when the loop stops. The
decision (``decide``) is pure: the same passes and rulings give the same decision. The functions under "On the run's
board" read and write the loop's facts; the swarm's tasks call them (``swarm_dispatch`` for the history reviewers are
shown, ``swarm_round`` for the lead's note and the fold) and do nothing else with the loop.

A review skill a run marks required (common/skills.py) runs in every item review. A round's reviews are one pass: the
findings they report, each one counted once. One pass is not enough: on the field validation fix (example-project,
run b184d754) a second team-review pass of the fixed code found new blocking issues. So the findings of a pass are work
for the next round, the way a person's Request changes is: the lead rules on each at its round review, fixing it
(an item that names it in `fixes`) or declining it with a reason, and one it leaves alone is handed out.

The loop stops when one of these holds:
- **clean**: the last pass found nothing at or above the run's threshold (major by default; minor findings and nits
  never hold the loop open);
- **settled**: every finding left at or above it was declined by the lead. A declined finding that comes back (the
  same id, or the reviewer says `sameAs` it) is matched to its ruling and reopens nothing unless it brings new
  evidence;
- **not converging**: the count of open findings has not fallen for two passes in a row, or a finding came back twice
  after it was fixed. The run stops looping and tells the person, with what is open;
- **cap**: the run's maximum number of passes (3 by default), inside its rounds and its ceiling.
"""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

log = logging.getLogger(__name__)

RANK = {"blocking": 0, "major": 1, "minor": 2, "nit": 3}
DEFAULT_THRESHOLD = "major"
DEFAULT_MAX_PASSES = 3
FOR_GOOD = ("not_converging", "cap")  # a loop stopped for these does not start again
GROUP = "finding"  # every finding is one red group: round_rules.group_of names a red by its id up to the first "-"
PREFIX = GROUP + "-"  # a finding's id
PASS_KIND = "skill_pass"  # one fact per round on the run's board: the pass, the rulings, the decision


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(text or "").lower()).split())


def finding_id(skill: str, f: dict) -> str:
    """A finding's id across passes: its skill, its file (without the line, which moves as the code changes) and its
    title, in any case and punctuation."""
    file = re.sub(r"(:\d+)+$", "", str(f.get("file") or "").strip())
    raw = f"{skill}\0{file}\0{_norm(f.get('title'))}"
    return PREFIX + hashlib.sha1(raw.encode()).hexdigest()[:10]


def severity(f: dict) -> str:
    s = str(f.get("severity") or "").strip().lower()
    return s if s in RANK else "major"


def pass_of(round_no: int, entries: list[dict]) -> dict:
    """One round's pass: every finding its reviews reported (``skillFindings`` entries), each once at its worst."""
    found: dict[str, dict] = {}
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        skill = str(e.get("skill") or "")
        for f in e.get("findings") or []:
            if not isinstance(f, dict) or not str(f.get("title") or "").strip():
                continue
            fid = finding_id(skill, f)
            row = {"id": fid, "skill": skill, "severity": severity(f),
                   **{k: str(f.get(k) or "") for k in ("title", "file", "detail", "persona", "sameAs")},
                   "newEvidence": bool(f.get("newEvidence"))}
            if fid not in found or RANK[row["severity"]] < RANK[found[fid]["severity"]]:
                found[fid] = row
    return {"round": int(round_no), "findings": list(found.values())}


def holds(f: dict, threshold: str = DEFAULT_THRESHOLD) -> bool:
    """At or above the threshold, which is never below major."""
    return RANK[severity(f)] <= min(RANK.get(str(threshold or "").lower(), RANK["major"]), RANK["major"])


def settings(required: list[dict]) -> dict:
    """The loop's threshold and pass cap, from the required skills of the run's reviewers (the strictest)."""
    th = [str(e.get("threshold")).lower() for e in required or [] if str(e.get("threshold") or "").lower() in RANK]
    caps = []
    for e in required or []:
        try:
            caps.append(max(1, int(e.get("maxPasses"))))
        except (TypeError, ValueError):
            pass
    return {"threshold": min(th, key=RANK.get) if th else DEFAULT_THRESHOLD,
            "maxPasses": min(caps) if caps else DEFAULT_MAX_PASSES}


def _origin(f: dict, known: set[str]) -> str:
    """The finding a repeat stands for: the earlier one its reviewer named (``sameAs``) when that one is known, else
    itself."""
    return f["sameAs"] if f.get("sameAs") and f["sameAs"] in known else f["id"]


def _declined(f: dict, origin: str, rulings: dict[str, dict]) -> bool:
    """Covered by a decline: the lead declined it (or what it repeats), and it brings no new evidence."""
    return (rulings.get(origin) or {}).get("ruling") == "decline" and not f.get("newEvidence")


def came_back_after_fix(appearances: dict[str, list[int]], rulings: dict[str, dict]) -> bool:
    """A finding the lead ruled fixed that appeared in two passes after that ruling."""
    for origin, rounds in appearances.items():
        r = rulings.get(origin) or {}
        if r.get("ruling") == "fix" and sum(1 for n in rounds if n > int(r.get("round") or 0)) >= 2:
            return True
    return False


def count_not_falling(counts: list[int]) -> bool:
    """The open count has not fallen for two passes in a row."""
    return len(counts) >= 3 and counts[-1] >= counts[-2] >= counts[-3]


def decide(passes: list[dict], rulings: dict[str, dict], *, threshold: str = DEFAULT_THRESHOLD,
           max_passes: int = DEFAULT_MAX_PASSES, stopped: str = "") -> dict:
    """``{"stop", "reason", "open", "declined", "counts", "passes"}``. ``open``: the last pass's findings at or above
    the threshold that are work (no decline covers them); ``declined``: those a decline covers. ``stopped``: the
    reason an earlier round stopped the loop; one of ``FOR_GOOD`` is kept."""
    out = {"stop": False, "reason": "", "open": [], "declined": [], "counts": [], "passes": len(passes)}
    if stopped in FOR_GOOD:
        return {**out, "stop": True, "reason": stopped}
    if not passes:
        return out
    known = set(rulings)               # ids a repeat may name: ruled ones, and every id of an earlier pass
    appearances: dict[str, list[int]] = {}  # each finding (by origin): the rounds it was found in
    counts: list[int] = []
    open_now: list[dict] = []
    declined_now: list[dict] = []
    for p in passes:
        open_now, declined_now = [], []
        for f in (f for f in p.get("findings") or [] if holds(f, threshold)):
            o = _origin(f, known)
            appearances.setdefault(o, []).append(int(p.get("round") or 0))
            (declined_now if _declined(f, o, rulings) else open_now).append(f)
        known |= {f["id"] for f in p.get("findings") or []}
        counts.append(len(open_now))
    out.update(open=open_now, declined=declined_now, counts=counts)
    if not open_now:
        return {**out, "stop": True, "reason": "settled" if declined_now else "clean"}
    if came_back_after_fix(appearances, rulings) or count_not_falling(counts):
        return {**out, "stop": True, "reason": "not_converging"}
    if len(passes) >= max_passes:
        return {**out, "stop": True, "reason": "cap"}
    return out


def rulings(facts: list[dict]) -> dict[str, dict]:
    """Every ruling the run's loop facts (``PASS_KIND``) recorded, a later round's replacing an earlier one's."""
    out: dict[str, dict] = {}
    for f in facts:
        r = f.get("rulings") if isinstance(f, dict) else None
        if isinstance(r, dict):
            out.update(r)
    return out


def rulings_of(verdict: dict, *, round_no: int, known: list[str]) -> dict[str, dict]:
    """The lead's rulings at a round review (``findingRulings``) on findings it was shown: fix or decline."""
    if not isinstance(verdict, dict):
        return {}
    out = {}
    for r in verdict.get("findingRulings") or []:
        if not isinstance(r, dict):
            continue
        fid, ruling = str(r.get("id") or "").strip(), str(r.get("ruling") or "").strip().lower()
        if fid in known and ruling in ("fix", "decline"):
            out[fid] = {"ruling": ruling, "reason": str(r.get("reason") or "")[:600], "round": int(round_no)}
    return out


def reds(open_findings: list[dict]) -> list[dict]:
    """The open findings as reds the round's rules answer (common/round_rules.py): a lead item that names one in
    `fixes`, or the harness hands them out."""
    return [{"id": f["id"], "finding": f, "command": "", "exitCode": None,
             "output": f"[{f['severity']}] {f['title']} ({f.get('file') or 'no file'}): {f.get('detail') or ''}"}
            for f in open_findings]


def text(findings: list[dict], rulings: dict[str, dict] | None = None) -> str:
    """Findings as a list a lead or a reviewer reads, each with its id and any ruling it has."""
    rows = []
    for f in findings:
        r = (rulings or {}).get(f["id"]) or {}
        rows.append(f"- `{f['id']}` [{f['severity']}] {f['title']} ({f.get('file') or 'no file'})"
                    + (f" — {f['persona']}" if f.get("persona") else "") + (f": {f['detail']}" if f.get("detail") else "")
                    + (f" — ruled {r['ruling']} in round {r.get('round')}: {r.get('reason') or ''}" if r else ""))
    return "\n".join(rows)


# A finding in a persona's section: a list item that starts with its severity, as team-review asks each persona to
# write them ("a numbered list with severity (`BLOCKING` / `MAJOR` / `MINOR` / `NIT`)"): `1. **MAJOR** file: why`,
# `- [MINOR] ...`. Prose that names a severity ("No BLOCKING issues found") is not a finding.
_FINDING_LINE = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(?:\*\*|__)?\[?(BLOCKING|MAJOR|MINOR|NIT)\]?(?:\*\*|__)?"
                           r"(?=[\s:]|$)\s*:?\s*")
_MARKUP = re.compile(r"\*\*|__|`")  # the page shows the title as plain text


def personas(entry: dict) -> list[dict]:
    """Each persona's findings in one skill's answer: from the findings it tagged with their persona, else read from
    the skill's saved report (team-review writes one ``## <persona>`` section each, then a cross-persona summary)."""
    findings = [f for f in (entry or {}).get("findings") or [] if isinstance(f, dict)]
    if any(str(f.get("persona") or "").strip() for f in findings):
        out: dict[str, list] = {}
        for f in findings:
            out.setdefault(str(f.get("persona") or "").strip() or "(none)", []).append(
                {"severity": severity(f), "title": str(f.get("title") or ""), "file": str(f.get("file") or "")})
        return [{"persona": p, "findings": fs} for p, fs in out.items()]
    sections: list[dict] = []
    for line in str((entry or {}).get("report") or "").splitlines():
        head = re.match(r"^##\s+(.+?)\s*$", line)
        if head:
            name = head.group(1).strip()
            sections.append({"persona": name, "findings": [], "skip": "summary" in name.lower()})
            continue
        m = _FINDING_LINE.match(line)
        if sections and m:
            title = _MARKUP.sub("", line[m.end():]).strip()
            sections[-1]["findings"].append({"severity": m.group(1).lower(), "title": title, "file": ""})
    return [{"persona": s["persona"], "findings": s["findings"]} for s in sections if not s["skip"]]


STOPS = {"clean": "it found nothing at the threshold", "settled": "the lead ruled on every finding left",
         "not_converging": "its findings stopped falling: the person was told what is open",
         "cap": "it reached its pass cap: the person was told what is open"}


def view(facts: list[dict]) -> dict | None:
    """The loop as the run's page shows it, from its facts (``PASS_KIND``, in the order written): each pass and its
    findings with their rulings, why the loop stopped, each review's personas and the backend it ran on when its
    profile's could not. None when no review had a skill to apply."""
    by_round: dict[int, dict] = {}
    for d in facts:
        if isinstance(d, dict):
            by_round[int(d.get("round") or 0)] = d  # a retried step's fact replaces its round's
    if not by_round:
        return None
    rounds = [by_round[k] for k in sorted(by_round)]
    last = rounds[-1].get("decision") or {}
    ruled = rulings(rounds)
    reason = str(last.get("reason") or "")
    # The round the loop stopped in: the first of the trailing rounds that all stopped for the same reason. Reviews after it still apply
    # the skill (other work goes on), but their findings are no longer handed out (run 430e3bd6 stopped at its cap in
    # round 6 and showed "6 passes of at most 3" after rounds 7 and 8).
    stopped_at = None
    for r in reversed(rounds):
        dec = r.get("decision") or {}
        if not dec.get("stop") or str(dec.get("reason") or "") != reason:
            break
        stopped_at = r["round"]
    return {"settings": rounds[-1].get("settings") or {},
            "passes": [{"round": r["round"], "findings": [{**x, "ruling": ruled.get(x.get("id"))}
                                                          for x in (r.get("pass") or {}).get("findings") or []],
                        "counts": (r.get("decision") or {}).get("counts") or []}
                       for r in rounds if r.get("pass")],
            "stopped": bool(last.get("stop")), "reason": reason, "why": STOPS.get(reason, ""),
            "stoppedRound": stopped_at if last.get("stop") else None,
            "loopPasses": sum(1 for r in rounds if r.get("pass") and (stopped_at is None or r["round"] <= stopped_at)),
            "open": last.get("open") or [],
            "reviews": [{"round": r["round"], **x} for r in rounds for x in r.get("reviews") or []]}


# ───────────────────────── On the run's board ─────────────────────────


def _mapping(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []


def round_pass(rnd: int, reports: list[dict]) -> dict | None:
    """This round's pass: every finding its reviews reported, or None when no review of the round had a skill to
    apply."""
    rows = [r for r in reports if _list(r.get("reviewSkills"))]
    if not rows:
        return None
    return pass_of(rnd, [x for r in rows for x in _list(r.get("skillFindings"))])


def facts(run: str, *, but_round: int | None = None) -> list[dict]:
    """The loop's facts, in the order written. ``but_round``: leave that round's out (a retried step writes its own
    round's again)."""
    from . import blackboard as bb
    return [d for d in (_mapping(f.get("data")) for f in bb.read_facts(run, kind=PASS_KIND))
            if but_round is None or int(d.get("round") or 0) != but_round]


def loop_settings(skills_value: Any) -> dict:
    """The loop's threshold and pass cap from the run's skills (``settings`` of the review role's required ones)."""
    from . import skills as skills_mod
    try:
        return settings(skills_mod.for_role(skills_value, "review")[1])
    except ValueError as e:
        # Setup refuses skills that do not parse, so this is a value changed since: say so rather than loop on defaults
        # unannounced.
        log.warning("skill review: the run's skills do not parse (%s); the loop uses its defaults", e)
        return settings([])


def history(earlier: list[dict]) -> str:
    """What reviewers are told was found before (from ``facts``), with the lead's ruling on each, so they name a
    repeat (``sameAs``) instead of reporting it as new. Read once per round by its dispatch: every item's reviewer
    gets the same text."""
    if not earlier:
        return ""
    seen: dict[str, dict] = {}
    for f in earlier:
        for x in _mapping(f.get("pass")).get("findings") or []:
            seen[x["id"]] = x
    return ("FOUND BEFORE by the run's required review skill (ids, and the lead's ruling on each). When your skill "
            "finds one of these again, report it with `sameAs` set to its id, and `newEvidence` true only when you "
            "bring evidence it did not have:\n" + text(list(seen.values()), rulings(earlier)))


def _disputes_text(disputes: list[dict], known: dict[str, dict]) -> str:
    return "\n".join(
        f"- `{d.get('id')}`" + (f" [{known[d['id']]['severity']}] {known[d['id']]['title']}" if d.get("id") in known else "")
        + f" — {d.get('item')} left it unchanged: {d.get('reason') or 'no reason given'}" for d in disputes)


def pass_note(rnd: int, reports: list[dict], skills_value: Any, earlier: list[dict]) -> dict | None:
    """The round's findings as the lead reads them at its review, each with its id and any earlier ruling, and the
    findings an implementer disputes (left unchanged, with its evidence): the lead rules on those too. ``earlier``:
    the loop's facts before this round."""
    this = round_pass(rnd, reports)
    disputes = [{**_mapping(d), "item": r.get("item")} for r in reports for d in _list(r.get("disputes"))]
    if not (this and this["findings"]) and not disputes:
        return None
    conf = loop_settings(skills_value)
    note: dict = {"item": "harness"}
    if this and this["findings"]:
        note["skillReview"] = text(this["findings"], rulings(earlier))
    if disputes:
        known = {f["id"]: f for p in earlier for f in _mapping(p.get("pass")).get("findings") or []}
        known.update({f["id"]: f for f in (this or {}).get("findings") or []})
        note["skillDisputes"] = _disputes_text(disputes, known)
    note["reason"] = (f"What the run's required review skill found in this round's reviews (pass {len(earlier) + 1} "
                      f"of at most {conf['maxPasses']}). Rule on each finding at {conf['threshold']} or above in "
                      "`findingRulings`: `fix` (an item that names the finding's id in `fixes`) or `decline` with your "
                      "reason (not worth fixing, out of scope, or you disagree). A finding you leave unruled is handed "
                      "out; one you declined before and that comes back without new evidence stays declined. Minor "
                      "findings and nits are yours to take or leave."
                      + (" `skillDisputes`: findings an implementer was handed and left unchanged because it holds them "
                         "wrong, with its evidence. Rule on each: `decline` it if the evidence holds, or `fix` it again "
                         "and say in the item why the implementer is wrong." if disputes else ""))
    return note


def fold(run: str, rnd: int, reports: list[dict], verdict: dict, skills_value: Any) -> list[dict]:
    """Fold this round's pass and the lead's rulings into the loop, record it for the run's page, tell the person when
    it stops without settling, and return the open findings as reds (none once it stops)."""
    from . import blackboard as bb, team_board
    earlier = facts(run, but_round=rnd)
    this = round_pass(rnd, reports)
    passes = [_mapping(f.get("pass")) for f in earlier if f.get("pass")] + ([this] if this else [])
    if not passes:
        return []
    ruled = rulings(earlier)
    new = rulings_of(verdict, round_no=rnd, known=[x["id"] for p in passes for x in p.get("findings") or []])
    ruled.update(new)
    conf = loop_settings(skills_value)
    stopped = next((str(_mapping(f.get("decision")).get("reason") or "") for f in reversed(earlier)
                    if _mapping(f.get("decision")).get("stop")), "")
    d = decide(passes, ruled, threshold=conf["threshold"], max_passes=conf["maxPasses"], stopped=stopped)
    bb.post_fact(run, "harness", PASS_KIND, {
        "round": rnd, "pass": this, "rulings": new, "settings": conf,
        "decision": {"stop": d["stop"], "reason": d["reason"], "counts": d["counts"], "passes": d["passes"],
                     "open": d["open"], "declined": [f["id"] for f in d["declined"]]},
        # Each review's personas (a team review) and the backend it ran on when its profile's could not.
        "reviews": [{"item": r.get("item"), "personas": _list(r.get("skillPersonas")),
                     "backendOverride": r.get("reviewBackendOverride") or ""}
                    for r in reports if _list(r.get("reviewSkills"))]})
    if d["stop"] and d["reason"] in FOR_GOOD and stopped not in FOR_GOOD and d["open"]:
        why = ("its findings are not converging" if d["reason"] == "not_converging"
               else f"it reached its cap of {conf['maxPasses']} pass(es)")
        team_board.post_exception(run, "harness:rounds", f"review skill stopped: {why}", "skill_review",
                                  f"The run's required review skill stopped looping in round {rnd}: {why}. Still open "
                                  f"({len(d['open'])}):\n" + text(d["open"], ruled))
    return reds(d["open"]) if not d["stop"] else []
