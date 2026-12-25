"""A repeatedly cited process learning proposed as a change to the factory's role prompts (``run_retrospective``'s ``retro_propose``).

A learning handed to agents at run time did not stop a mistake recurring: a test writer repeated one its prompt
held word for word. A learning agents listed as applied in two or more runs (``retrospective.proven``) is written
into the prompts that carried it, on a branch of the factory pushed for a person to review as a pull request
(``pr_create``). Nothing is merged or pushed to the default branch, and the live checkout the workers run from is
never edited: workers reload when ``workers/**`` changes, and a run in flight would read the half-made change.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile

from common import git
from common.retrospective import whole_sentences

# The checkout of the factory a candidate learning is proposed to: a path; unset, this checkout; "off", none.
REPO_ENV = "FACTORY_PROMPTS_REPO"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROMPTS = os.path.join("workers", "defaults", "prompts")
LEGACY_HEAD = "PROVEN IN EARLIER RUNS (rules agents applied in several runs, reviewed by a person; follow them):"
HEAD = "LESSONS FROM EARLIER RUNS (apply when their conditions hold):"
SUMMARY_CHARS = 500  # the pull request description policy's bound on the one Summary paragraph
# Why ``propose`` pushed nothing: no agent of the roles the learning names applied it through a prompt (``keys``:
# known without touching git), no prompt that carried it is on the default branch (it may be later), or every one
# already says it (so it is marked proposed and never tried again). The first two stay proven: a later run can
# add the use or the prompt.
NO_USE, NO_PROMPT, CARRIED = "no prompt for its roles", "no prompt", "carried"


def factory() -> str:
    """The factory checkout proposals go to ("" when proposals are off)."""
    value = os.environ.get(REPO_ENV, "").strip()
    return "" if value.lower() == "off" else (value or ROOT)


def keys(learning: dict) -> list[str]:
    """The template keys of the prompts that carried the learning to an agent that applied it, of the roles the
    learning names (of any role when it names none). A learning tagged for the lead and applied only by
    implementers has none."""
    roles = [str(r) for r in learning.get("roles") or []]
    found = {str(u.get("prompt") or "") for u in learning.get("uses") or [] if isinstance(u, dict)
             and (not roles or str(u.get("role")) in roles)}
    return sorted(k for k in found if k)


def targets(learning: dict, *, root: str = ROOT) -> list[str]:
    """Of ``keys``, the prompts the tree at ``root`` ships: the prompts to change."""
    return [k for k in keys(learning) if os.path.isfile(os.path.join(root, PROMPTS, f"{k}.md"))]


def with_rule(text: str, rule: str) -> str:
    """``text`` with ``rule`` added under the one ``HEAD`` at its end (the heading made when there is none)."""
    rule = " ".join(str(rule).split())
    if f"- {rule}\n" in text:
        return text
    body = text.rstrip("\n")
    if HEAD not in body:
        return f"{body}\n\n{HEAD}\n- {rule}\n"
    return f"{body}\n- {rule}\n"


def describe(learning: dict, files: list[str]) -> tuple[str, str]:
    """The pull request's title and its one Summary paragraph: the learning, its id, the prompts and the runs."""
    lid, runs = str(learning.get("id")), [str(r)[:8] for r in learning.get("runs") or []]
    names = ", ".join(os.path.splitext(os.path.basename(f))[0] for f in files)
    tail = f" Cited in {', '.join(runs)}. A paired behavior eval is required for release."
    plural = "s" if len(files) != 1 else ""
    head = f"Adds candidate learning {lid} to the {names} prompt{plural}: "
    rule = whole_sentences(str(learning.get("text") or ""), SUMMARY_CHARS - len(head) - len(tail) - 2)
    return f"Evaluate learning {lid} for the {names} prompt{plural}", f"{head}\"{rule}\"{tail}"


def open_proposal(factory: str) -> tuple[str, str]:
    """A learning's pull request still open on ``factory``'s origin (a ``learning/`` branch): its URL, "" when there is
    none, and why that could not be told ("" when it could). One is proposed at a time, by any factory that pushes
    here: each proposal opened its own pull request and none was reviewed, and on 2026-12-18 thirteen were open,
    three proposing one rule in other words, one a rule main already had, all adding the same heading at the end
    of the same prompts, so that each merge would conflict with the rest."""
    from common.exec import run
    listed = run(["gh", "pr", "list", "--state", "open", "--limit", "200", "--json", "headRefName,url"],
                 cwd=factory, check=False)
    if listed.code != 0:
        return "", f"gh could not list the factory's pull requests: {(listed.stderr or listed.stdout).strip()[:200]}"
    try:
        found = json.loads(listed.stdout or "[]")
    except ValueError:
        return "", "gh's list of the factory's pull requests was not JSON"
    for pr in found if isinstance(found, list) else []:
        if isinstance(pr, dict) and str(pr.get("headRefName") or "").startswith("learning/"):
            return str(pr.get("url") or pr.get("headRefName")), ""
    return "", ""


def _default_branch(repo: str) -> str:
    found = git.git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False).stdout.strip()
    return found.split("/", 1)[1] if found.startswith("origin/") else "main"


def prepare(factory: str) -> str:
    """Fetch ``factory``'s origin and return its default branch: once per step, however many learnings it tries."""
    git.git(factory, "fetch", "-q", "origin")
    return _default_branch(factory)


def propose(learning: dict, *, factory: str, base: str = "") -> dict:
    """Push a branch ``learning/<id>`` of ``factory``'s origin that adds the learning to its prompts (``targets``),
    made in a worktree of its own from the default branch, and return what the pull request needs: ``branch``,
    ``base``, ``files``, ``title`` and ``summary``. The prompts are found in that worktree, the tree that is edited,
    not in the checkout the workers run from, which may be on a branch with prompts the default branch lacks. A
    branch already on the origin is the proposal as it stands (a retried step, or a retrospective beside this one).
    When there is nothing to push, ``skip`` says why: ``no prompt`` (the default branch has none of the prompts that
    carried it) or ``carried`` (each of those prompts already says it), or ``no prompt for its roles`` (decided
    before any git command). ``base``: the default branch ``prepare`` returned; fetched here when not given."""
    lid = str(learning.get("id") or "")
    if not lid or not keys(learning):
        return {"skip": NO_USE}
    branch = f"learning/{lid}"
    base = base or prepare(factory)
    if branch == base:
        raise ValueError(f"a proposal never goes to the default branch {base}")
    if git.git(factory, "ls-remote", "--heads", "origin", branch, check=False).stdout.strip():
        git.git(factory, "fetch", "-q", "origin", f"refs/heads/{branch}:refs/remotes/origin/{branch}")
        files = git.git(factory, "diff", "--name-only", f"origin/{base}...origin/{branch}", "--", PROMPTS).stdout.split()
        return _out(learning, branch, base, files)
    tree = tempfile.mkdtemp(prefix=f"proposal-{lid}-")
    try:
        git.git(factory, "worktree", "add", "-q", "--detach", tree, f"origin/{base}")
        files = [os.path.join(PROMPTS, f"{k}.md") for k in targets(learning, root=tree)]
        if not files:
            return {"skip": NO_PROMPT}
        for path in files:
            full = os.path.join(tree, path)
            with open(full, encoding="utf-8") as fh:
                text = fh.read()
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(with_rule(text, str(learning.get("text") or "")))
        git.git(tree, "add", "--", *files)
        files = git.git(tree, "diff", "--cached", "--name-only").stdout.split()
        if not files:
            return {"skip": CARRIED}
        out = _out(learning, branch, base, files)
        who = [] if git.git(tree, "config", "user.email", check=False).stdout.strip() else [
            "-c", "user.name=Software Factory", "-c", "user.email=software-factory@localhost"]
        git.git(tree, *who, "commit", "-q", "-m", out["title"], "-m", out["summary"])
        git.git(tree, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        return out
    finally:
        git.git(factory, "worktree", "remove", "--force", tree, check=False)
        shutil.rmtree(tree, ignore_errors=True)


def _out(learning: dict, branch: str, base: str, files: list[str]) -> dict:
    title, summary = describe(learning, files)
    return {"branch": branch, "base": base, "files": files, "title": title, "summary": summary}
