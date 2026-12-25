"""Where a run's Claude spend went, from the sessions' own transcripts (one row per session, then the run's totals).

    PYTHONPATH=workers python scripts/cost_report.py <run-id or prefix>... [--projects ~/.claude/projects]

Every Claude session of a run leaves a transcript under the worker's Claude projects folder, named for its worktree
(``…cc-worktrees-swarm-<run>…``), with each model call's usage. The report prices that usage with common.cost (the
same rates the budget gate uses) and splits it into cache writes, cache reads and output, so a change to caching or
model routing can be measured against a baseline: compare the totals of two runs of the same task. Two numbers say
whether sessions reuse each other's cache: the first-call cache hit (how much of a new session's opening context was
read, not written) and the overall cache hit.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os

from common.cost import price_usage


def session_calls(path: str) -> list[tuple[str, dict]]:
    """(model, usage) per model call; a call streamed over several transcript lines is counted once."""
    calls: dict[str, tuple[str, dict]] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get("message") or {}
            if d.get("type") == "assistant" and m.get("usage"):
                calls[m.get("id") or str(len(calls))] = (m.get("model") or "", m["usage"])
    return list(calls.values())


def split(model: str, u: dict) -> dict[str, float]:
    """One call's cost by bucket, each priced by common.cost.price_usage."""
    writes = {k: u[k] for k in ("cache_creation_input_tokens", "cache_creation") if k in u}
    return {"write": price_usage(writes, model),
            "read": price_usage({"cache_read_input_tokens": u.get("cache_read_input_tokens", 0)}, model),
            "output": price_usage({"output_tokens": u.get("output_tokens", 0)}, model),
            "input": price_usage({"input_tokens": u.get("input_tokens", 0)}, model)}


def context(u: dict) -> int:
    return sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))


def report(prefixes: list[str], projects: str) -> dict:
    tot = collections.Counter()
    for prefix in prefixes:
        files = sorted(glob.glob(os.path.join(projects, f"*cc-worktrees-swarm-{prefix}*", "*.jsonl")), key=os.path.getmtime)
        print(f"== run {prefix}: {len(files)} sessions")
        print(f"{'model':20}{'calls':>6}{'firstCtx':>9}{'write$':>8}{'read$':>7}{'out$':>7}{'total$':>8}")
        for path in files:
            calls = session_calls(path)
            if not calls:
                continue
            b = collections.Counter()
            for model, u in calls:
                b.update(split(model, u))
                tot["readTok"] += int(u.get("cache_read_input_tokens") or 0)
                tot["writeTok"] += int(u.get("cache_creation_input_tokens") or 0)
            first = calls[0][1]
            tot["firstCtx"] += context(first)
            tot["firstRead"] += int(first.get("cache_read_input_tokens") or 0)
            tot["sessions"] += 1
            tot["calls"] += len(calls)
            tot.update(b)
            print(f"{calls[0][0][-20:]:20}{len(calls):6}{context(first):9}{b['write']:8.2f}{b['read']:7.2f}"
                  f"{b['output']:7.2f}{sum(b.values()):8.2f}")
    total = sum(tot[k] for k in ("write", "read", "output", "input"))
    print(f"\n{tot['sessions']} sessions, {tot['calls']} model calls: ${total:.2f}")
    for k in ("write", "read", "output", "input"):
        print(f"  {k:7} ${tot[k]:7.2f}  {100 * tot[k] / total if total else 0:4.0f}%")
    first_hit = 100 * tot["firstRead"] / max(tot["firstCtx"], 1)
    hit = 100 * tot["readTok"] / max(tot["readTok"] + tot["writeTok"], 1)
    print(f"first-call cache hit {first_hit:.0f}% | overall cache hit {hit:.0f}% | "
          f"${total / max(tot['sessions'], 1):.2f} per session")
    return {"usd": round(total, 6), "sessions": tot["sessions"], "firstCallHitPct": round(first_hit),
            **{k: round(tot[k], 6) for k in ("write", "read", "output", "input")}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("runs", nargs="+", help="run ids or id prefixes")
    ap.add_argument("--projects", default=os.path.expanduser("~/.claude/projects"))
    a = ap.parse_args()
    report(a.runs, a.projects)
