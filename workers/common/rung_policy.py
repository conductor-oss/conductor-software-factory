"""Hill-climbing over a role's model ladder: which rung (model + effort) an agent starts on.

A role's tiers in the model profile are a ladder, cheapest first (Sonnet at medium effort, Sonnet at
high, Opus at high). Inside one item the rescue ladder climbs a rung each time an agent fails in a way
an agent can fix (a red test, review findings, a failed check). Across items this module remembers what
worked: every finished item records the rung it was done on and every agent-fixable failure the rung it
failed on, per repository, role and kind of item. The next item of that kind starts on the rung with the
lowest expected cost per finished item (its session cost over its recent success rate, ``choose_start``),
a barely tried cheaper rung first, so the swarm drifts to the cheapest rung that still gets the work done
and comes back down when a stronger model does not help.

Failures that are not the agent's (the session never ran, the harness could not see the files, the
reviewer never answered) never move the ladder: a stronger model cannot fix them. Before this, a
harness fault that hid written files sent 32 sessions of one run up to Opus at high effort (run
a87e9ddb).
"""

from __future__ import annotations

import os
from pathlib import Path

OUTCOME_RUN = "_rung_outcomes"
OUTCOME_KIND = "rung_outcome"

# Reasons an item is reopened that no stronger agent can fix: they retry on the same rung.
INFRA_CAUSES = frozenset({"agent_unavailable", "audit_unavailable", "staging_fault", "reviewer_unavailable",
                          "cap_reached", "interrupted", "needs_permission", "waiting"})

# Which rung an item starts on: the one with the lowest expected cost per finished item, from each rung's recent record
# for this kind of item. The last-outcome rule before it pinned a kind to the top rung once the top rung failed ("rung 2
# failed and none has worked yet: start on rung 2"): fix build 9159e0bc started all 35 items on Opus at high effort,
# though over 4,410 recorded outcomes the top rung finished 32% of what reached it and the cheapest 79%.
WINDOW = 20          # a rung's recent outcomes that count: the code, the prompts and the models change
MIN_TRIES = 3        # a cheaper rung with fewer recent outcomes than this is tried before trusting the estimate
# A session's cost per rung relative to rung 0, measured over 1,286 work sessions (Sonnet medium $0.50, Sonnet high
# $0.80, Opus high $1.49); a rung above the table costs twice the one below it.
RUNG_COST = (1.0, 1.6, 3.0)


def rung_cost(rung: int) -> float:
    return RUNG_COST[rung] if rung < len(RUNG_COST) else RUNG_COST[-1] * 2 ** (rung - len(RUNG_COST) + 1)


def agent_fixable(cause: str) -> bool:
    return str(cause or "").strip() not in INFRA_CAUSES


def repo_key(path: str) -> str:
    """The repository a worktree belongs to: every run of one repository shares its outcomes."""
    from common import git
    try:
        out = git.git(str(path), "rev-parse", "--path-format=absolute", "--git-common-dir", check=False).stdout.strip()
    except OSError:
        out = ""
    if out:
        common = Path(out)
        return str(common.parent if common.name == ".git" else common)
    return os.path.realpath(str(path or ""))


def record(repo: str, *, role: str, kind: str, rung: int, ok: bool, cause: str = "", item: str = "",
           run: str = "", backend=None) -> str:
    """One finished attempt: done on ``rung`` (``ok``) or failed there for an agent-fixable ``cause``."""
    from common import blackboard as bb
    return bb.post_fact(OUTCOME_RUN, f"team:{run}", OUTCOME_KIND,
                        {"repo": repo, "role": role, "kind": kind, "rung": int(rung), "ok": bool(ok),
                         "cause": str(cause or ""), "item": str(item or ""), "run": str(run or "")},
                        backend=backend)


def history(repo: str, *, role: str, kind: str, backend=None) -> list[dict]:
    """Recorded outcomes for this repository, role and kind, oldest first."""
    from common import blackboard as bb
    rows = []
    for f in bb.read_facts(OUTCOME_RUN, kind=OUTCOME_KIND, backend=backend):
        d = f.get("data") or {}
        if d.get("repo") == repo and d.get("role") == role and d.get("kind") == kind and agent_fixable(d.get("cause")):
            rows.append({**d, "ts": f.get("ts") or 0})
    return sorted(rows, key=lambda r: r["ts"])


def choose_start(rows: list[dict], *, top: int) -> tuple[int, str]:
    """The rung to start the next item of this kind on, and why. ``top`` is the highest rung index.

    Each rung's chance of getting such an item done is its recent record with one success and one failure of prior
    belief, ``(wins + 1) / (tries + 2)``; its expected cost per finished item is its session cost over that chance. The
    cheapest by that measure wins, a cheaper rung that has barely been tried is tried first, and nothing pins a kind to
    a rung: a failing expensive rung only grows its own expected cost."""
    top = max(int(top), 0)
    if not rows:
        return 0, "no history for this kind of item: start on the cheapest rung"
    by: dict[int, list[bool]] = {}
    for r in sorted(rows, key=lambda r: r.get("ts") or 0):
        rung = int(r["rung"])
        if 0 <= rung <= top:
            by.setdefault(rung, []).append(bool(r.get("ok")))
    stats = {}
    for rung in range(top + 1):
        recent = by.get(rung, [])[-WINDOW:]
        wins = sum(recent)
        chance = (wins + 1) / (len(recent) + 2)
        stats[rung] = (len(recent), wins, chance, rung_cost(rung) / chance)
    best = min(stats, key=lambda r: (stats[r][3], r))
    untried = [r for r in range(best) if stats[r][0] < MIN_TRIES]
    if untried:
        r = untried[0]
        n = stats[r][0]
        return r, (f"rung {r} has {n} recent outcome{'s' if n != 1 else ''} for this kind of item, too few to judge: "
                   f"try it before rung {best}")
    n, wins, chance, per = stats[best]
    if not n:
        return best, f"rung {best} has no recent outcome for this kind of item and the rungs above it cost more per success"
    others = [f"rung {r} {stats[r][1]}/{stats[r][0]}" for r in range(top + 1) if r != best and stats[r][0]]
    return best, (f"rung {best} has the lowest expected cost per finished item: {wins} of its last {n} done "
                  f"({chance:.0%} with the prior), {per:.2f}× rung 0's session cost per success"
                  + (f" (recent: {', '.join(others)})" if others else ""))


def start_rung(repo: str, *, role: str, kind: str, top: int, backend=None) -> tuple[int, str]:
    return choose_start(history(repo, role=role, kind=kind, backend=backend), top=top)


