"""Each round of a run as its dependency graph, and how well it used its width: for the run page.

A round runs as its dependency graph compiled into one workflow (swarm/tasks.py ``_compile_round``). Whether that
works is read off the board, round by round: how many items ran at once, how long items queued before they started,
and how many were held. Run face0176's round 5, the last before the graph, ran 2 items in a width of 10 while ten
waited, three of them held (2026-12-03); this is how the next rounds are compared with it.
"""
from __future__ import annotations

# New graphs use a single name. Conductor preserves the inline definition
# on running and historical executions, including their original child name.
WORK_GRAPH = "swarm_coder_work_graph"
CODING_LOOP = "swarm_coder_coding_loop"
PLAN_GRAPH = "swarm_coder_plan_graph"
WORK_GRAPH_NAMES = frozenset({WORK_GRAPH, "swarm_coder_revision"})

ROUND_KIND, REPORT_KIND, DISPATCH_KIND, STATE_KIND = "swarm_round", "swarm_report", "dispatch", "state"


def levels(ids: list[str], deps: dict[str, list[str]]) -> dict[str, int]:
    memo: dict[str, int] = {}

    def lv(x: str, path: frozenset = frozenset()) -> int:
        if x not in memo:
            memo[x] = 1 + max((lv(d, path | {x}) for d in deps.get(x, []) if d in deps and d not in path), default=0)
        return memo[x]
    for x in ids:
        lv(x)
    return memo


def peak(spans: list[tuple[float, float]]) -> int:
    """The most spans open at one moment (pure)."""
    events = sorted([(a, 1) for a, _ in spans] + [(b, -1) for _, b in spans], key=lambda e: (e[0], e[1]))
    now = best = 0
    for _, step in events:
        now += step
        best = max(best, now)
    return best


def rounds(facts: list[dict], board: dict, *, now: float) -> list[dict]:
    """Every round of the run (pure, from its board facts): its graph (waves of items with their dependencies and
    board states) and its numbers: items, waves, width, the most items at work at once, the longest an item queued
    after the round started, and the items held during it."""
    by_round: dict[int, dict] = {}
    for f in facts:
        if f.get("kind") == ROUND_KIND:
            d = f.get("data") or {}
            if d.get("seededFrom"):
                continue   # a follow-up's board seeded with the earlier run's open plan: not a round that ran
            try:
                n = int(d.get("round"))
            except (TypeError, ValueError):
                continue
            by_round[n] = {**d, "_ts": float(d.get("startedAt") or f.get("ts") or 0)}
    order = sorted(by_round)
    out = []
    for k, n in enumerate(order):
        g = by_round[n]
        start = g["_ts"]
        end = by_round[order[k + 1]]["_ts"] if k + 1 < len(order) else now
        items = [x for x in g.get("items") or [] if isinstance(x, dict) and x.get("id")]
        ids = [str(x["id"]) for x in items]
        deps = {i: [str(d) for d in (g.get("deps") or {}).get(i, []) if str(d) in ids] for i in ids}
        lv = levels(ids, deps)
        budget = {str(x) for x in g.get("waitingForBudget") or []}
        waves = [[i for i in ids if lv[i] == w] for w in range(1, max(lv.values(), default=0) + 1)]
        # Sessions of the round: each dispatch to its report (or now, while it runs).
        started: dict[str, list[float]] = {}
        ended: dict[str, list[float]] = {}
        held = set()
        for f in facts:
            d = f.get("data") or {}
            ts = float(f.get("ts") or 0)
            if not (start <= ts < end):
                continue
            if f.get("kind") == DISPATCH_KIND and str(d.get("round")) == str(n):
                started.setdefault(str(d.get("item")), []).append(ts)
            elif f.get("kind") == REPORT_KIND and str(d.get("round")) == str(n):
                ended.setdefault(str(d.get("item")), []).append(ts)
            elif f.get("kind") == STATE_KIND and d.get("state") == "blocked":
                held.add(str(d.get("item")))
        spans = []
        for item, starts in started.items():
            ends = sorted(ended.get(item, []))
            for s in sorted(starts):
                e = next((x for x in ends if x >= s), None)
                if e is not None:
                    ends.remove(e)
                spans.append((s, e if e is not None else end))
        first = {i: min(v) for i, v in started.items()}
        states = {i: (board.get(i) or {}).get("state") or "" for i in ids}
        running = k + 1 == len(order)
        unstarted = [i for i in ids if i not in first]
        # In a running round an item not started yet is waiting for what it depends on; only an ended round's unstarted
        # items never started. Round 7 of run face0176 showed its waiting item as "never started" in red.
        waiting = [i for i in unstarted if running and any(states.get(d) != "done" for d in deps[i])]
        never = [i for i in unstarted if i not in waiting]
        # How long items queued: from the round's start, or from when their last dependency was done, to their start.
        done_at = {i: min(ended[i]) for i in ended}
        waits = []
        for i in ids:
            if i in first:
                if any(d not in done_at for d in deps[i]):
                    continue   # it started on its dependency's build, before that item was reported: it waited for nothing
                ready = max([start] + [done_at[d] for d in deps[i]])
                waits.append(max(first[i] - ready, 0))
        stages = g.get("batches") if g.get("compiled") and g.get("batches") else waves
        out.append({
            "round": n, "compiled": bool(g.get("compiled")), "width": int(g.get("width") or 0),
            "startedAt": start, "endedAt": end if k + 1 < len(order) else None,
            # An item the round's budget did not pay for (swarm/tasks.py _compile_round) is in the next round's graph:
            # run R134's board showed two of them as "Queued" under dependencies that were done (2026-12-04).
            "items": [{"id": i, "title": str(next(x for x in items if str(x["id"]) == i).get("title") or i),
                       "state": states[i], "dependsOn": deps[i], "wave": lv[i],
                       "waitsForBudget": i in budget and states[i] != "done"} for i in ids],
            "waves": waves,
            "running": running,
            "numbers": {"items": len(ids), "stages": len(stages), "peakAtOnce": peak(spans),
                        "longestQueueSeconds": round(max(waits, default=0)), "neverStarted": len(never),
                        "waiting": len(waiting), "held": len(held), "sessions": len(spans)},
        })
    return out


def for_run(run: str) -> list[dict]:
    import time
    from common import blackboard as bb, team_board
    return rounds(bb.read_facts(run), team_board.fold_board(run)["items"], now=time.time())
