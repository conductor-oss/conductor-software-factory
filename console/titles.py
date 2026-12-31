"""A one-line title for every run, made once by a small model from what was asked, and kept on the run's board.

A run was named by the first line of its request: twenty follow-ups read "good work so far. can you ensure this is
conductor first…", and the run list could not tell them apart (2026-12-03). A title is now generated once per run,
different from the other titles of the same repository, and stored on the board (shared through Postgres, so every
console shows the same one). Without a model it falls back to the request's first line. That title is the line's: a run
that continues another carries it, with its kind and number (``sequel``).
"""
from __future__ import annotations

import os
import re

KIND = "run_title"
MODEL = os.environ.get("SWARM_TITLE_MODEL") or "claude-haiku-5-5"
MAX_LEN = 60
SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"],
          "additionalProperties": False}
SYSTEM = ("You name runs of a software factory: a team of agents building, testing, designing or reviewing software. "
          "Give the run a title of one line, at most 55 characters, that says what this run is for, so a person can find "
          "it in a list: the specific thing it builds, fixes, tests or reviews. No quotes, no trailing period, no "
          "'Run to' or 'Task:'. Never repeat one of the other titles given; make it plainly distinct from them.")


# A line of work has ONE title, its first run's. Every later run of the line is that title, what kind of run it is
# and its number among the line's runs of that kind: "<title> - build 2", "<title> - qa 1". Each follow-up used to get
# a title of its own, so a product run, its two builds and a QA run read as four unrelated jobs (the person's
# rule, 2026-12-03).
LINE_KIND = "run_title_line"   # on the line's first run: the titles its later runs took, so no two are alike
KIND_WORDS = {"swarm": "build", "swarm_coder": "build", "swarm_coder_v3": "build", "qa": "qa", "product": "product", "deploy": "deploy",
              "pr_review": "review"}


def stored_fact(run: str, *, backend=None) -> dict:
    from common import blackboard as bb
    facts = bb.read_facts(run, kind=KIND, backend=backend)
    return dict(facts[-1].get("data") or {}) if facts else {}


def stored(run: str, *, backend=None) -> str:
    return str(stored_fact(run, backend=backend).get("title") or "")


def word(kind: str) -> str:
    return KIND_WORDS.get(str(kind or ""), str(kind or "run").replace("_", " "))


def sequel(line_title: str, kind: str, earlier: int, taken) -> str:
    """``<line title> - <kind> <n>`` (pure): ``n`` is one more than the runs of that kind before this one in its line,
    and one more again for each title already ``taken`` (two follow-ups of the same run)."""
    used = {str(t).strip().lower() for t in taken or [] if t}
    n = max(int(earlier or 0), 0) + 1
    while f"{line_title} - {word(kind)} {n}".lower() in used:
        n += 1
    return f"{line_title} - {word(kind)} {n}"


def line_titles(root: str, *, backend=None) -> dict:
    """``{run: title}``: the titles the later runs of the line that ``root`` began have taken."""
    from common import blackboard as bb
    return {str((f.get("data") or {}).get("run")): str((f.get("data") or {}).get("title") or "")
            for f in bb.read_facts(root, kind=LINE_KIND, backend=backend)}


def ensure_sequel(run: str, *, root: str, line_title: str, kind: str, earlier: int, backend=None) -> str:
    """The title of a run that continues the line ``root`` began: the stored one when it is already of that line, else
    made now (``sequel``) and stored, with the title the run had before kept beside it (``was``)."""
    from common import blackboard as bb
    have = stored_fact(run, backend=backend)
    if have.get("line") == root and str(have.get("title") or "").startswith(line_title + " - "):
        return str(have["title"])
    title = sequel(line_title, kind, earlier, [t for r, t in line_titles(root, backend=backend).items() if r != run])
    bb.post_fact(run, "harness:titles", KIND, {"title": title, "line": root,
                                              **({"was": have["title"]} if have.get("title") else {})}, backend=backend)
    bb.post_fact(root, "harness:titles", LINE_KIND, {"run": run, "title": title}, backend=backend)
    return title


def clean(title: str) -> str:
    t = " ".join(str(title or "").replace("\n", " ").split()).strip(" \"'.")
    return t if len(t) <= MAX_LEN else t[:MAX_LEN - 1].rstrip(" ,;:-") + "…"


def unique(title: str, others) -> str:
    """``title``, with a number added when another run of the repository already has it."""
    taken = {str(o).strip().lower() for o in others or [] if o}
    if title.lower() not in taken:
        return title
    n = 2
    while f"{title} ({n})".lower() in taken:
        n += 1
    return f"{title} ({n})"


def generate(request: str, *, kind: str, repo: str, others, client=None, run='') -> str:
    from common import backend_auth
    import json
    client = client or backend_auth.claude_client()
    content = (f"Kind of run: {kind or 'build'}\nRepository: {repo or '(none)'}\n"
               f"Other titles in this repository (do not repeat): {json.dumps(sorted(set(others or []))[:40])}\n\n"
               f"<request>\n{str(request or '')[:6000]}\n</request>")
    last = None
    for _ in range(2):   # an empty or broken answer is asked once more (five of the first backfill's were, 2026-12-03)
        response = client.messages.create(model=MODEL, max_tokens=200, system=SYSTEM,
                                          output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
                                          messages=[{"role": "user", "content": content}])
        from common import usage
        usage.anthropic_response(response, MODEL, run)
        text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
        try:
            title = clean(json.loads(text).get("title") or "")
        except ValueError as e:
            last = e
            continue
        if title:
            return title
    raise ValueError(f"no title in the model's answer: {last}")


def ensure(run: str, request: str, *, kind: str, repo: str, others, client=None, backend=None) -> str:
    """The run's title: the stored one, else one made now and stored. "" when none can be made (no request, no model)."""
    from common import blackboard as bb
    have = stored(run, backend=backend)
    if have or not str(request or "").strip():
        return have
    title = unique(generate(request, kind=kind, repo=repo, others=others, client=client, run=run), others)
    if not title or not re.search(r"\w", title):
        return ""
    bb.post_fact(run, "harness:titles", KIND, {"title": title}, backend=backend)
    return title
