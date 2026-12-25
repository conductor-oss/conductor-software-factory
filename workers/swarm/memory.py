"""A run's first step on its repository: ``repo_memory_read`` makes a fresh directory a git repository, hands the
lead and the round's evaluator what earlier runs learned, from the learning board alone, and starts the
retrospectives earlier runs missed.

New runs keep what they learn on the learning board (common/retrospective.py).
The branch's ``.conductor-code/repo_memory.json`` was published nowhere (the console's Open pull request and Merge
leave the factory's own folders out), so a run from ``main`` never read what a follow-up from that branch did."""

from __future__ import annotations


from conductor.client.worker.worker_task import worker_task

from common import git, repo_memory, retrospective
from common.results import fail, ok


@worker_task(task_definition_name="repo_memory_read")
def repo_memory_read(task):
    """Prepare the repository and return the lead's digest (``digest``) and the round evaluator's
    (``evaluatorDigest``) of the learnings on file for this repository, its product domain, its languages, this
    machine and the process, each for its role and the run's request, and what each was handed (``leadGiven``,
    ``evaluatorGiven``: the ``learningsGiven`` input of the session the digest goes to)."""
    i = task.input_data or {}
    try:
        repo = str(i.get("repoPath") or "").strip()
        # A program may start in a fresh directory (greenfield). Every later step needs a git repository
        # with a HEAD; without one the planner failed four times on `git rev-parse HEAD` and the run
        # ended before planning (run edc1c893, an empty directory). Initialize it here, the program's
        # first step on the repo: an empty base commit, the directory's files left as they are.
        prepared = git.ensure_repo(repo)
        request = str(i.get("description") or "")
        domain = retrospective.domain_for(repo, request)
        got = retrospective.handouts(repo, repo, roles=("lead", "evaluator"), tasks=[request], domain=domain,
                                      context=f"run {str(i.get('runId') or '').strip()}")[0]
        lead, evaluator = got["lead"]["text"], got["evaluator"]["text"]
        # Finished runs whose retrospective never started (stopped from the Conductor UI or CLI, or a worker that
        # died) get it now, so every run's lessons reach the runs after it.
        from swarm import retro
        run = str(i.get("runId") or "").strip()
        caught_up = retro.catch_up(current=run) if run else []
        learnings = len(got["lead"]["given"]["ids"])
        return ok(task, {"digest": lead, "evaluatorDigest": evaluator, "learnings": learnings,
                         "leadGiven": got["lead"]["given"], "evaluatorGiven": got["evaluator"]["given"],
                         "retrospectivesStarted": caught_up, "initializedRepo": bool(prepared)},
                  [f"[repo_memory_read] learnings={learnings} retrospectives started={len(caught_up)}"
                   + (f" initialized git repo {repo}" if prepared else "")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "repo_memory_read", e)


def _list(v):
    return v if isinstance(v, list) else ([v] if v else [])


@worker_task(task_definition_name="repo_memory_write")
def repo_memory_write(task):
    """Finish the branch write for executions started under the previous swarm definition.
    Conductor retains their task graph, including this step before swarm_finish."""
    i = task.input_data or {}
    try:
        repo = str(i.get("repoPath") or "").strip()
        cid = str(i.get("correlationId") or "").strip() or None
        new_lessons = _list(i.get("lessons"))
        if cid and not new_lessons:
            from common import team_board
            new_lessons = team_board.fold_board(cid).get("lessons", [])
        invariants = _list(i.get("invariants"))
        mem = repo_memory.read_memory(repo)
        if invariants:
            existing = {str(x) for x in mem.get("invariants", [])}
            mem["invariants"] = list(mem.get("invariants", [])) + [str(x) for x in invariants
                                                                   if str(x) not in existing]
        mem = repo_memory.merge_lessons(mem, new_lessons)
        decayed = repo_memory.decay_lessons(mem, repo)
        mem = decayed["memory"]
        repo_memory.write_memory(repo, mem)
        committed = ""
        try:
            out = git.commit(repo, "repo_memory: persist lessons + decay stale knowledge")
            committed = out.get("commit", "")
        except Exception:  # noqa: BLE001
            pass
        return ok(task, {"written": True, "lessons": len(mem.get("lessons", [])),
                         "invalidated": decayed["invalidated"], "commit": committed},
                  [f"[repo_memory_write] lessons={len(mem.get('lessons', []))} "
                   f"invalidated={decayed['invalidated']} commit={committed[:12]}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "repo_memory_write", e)
