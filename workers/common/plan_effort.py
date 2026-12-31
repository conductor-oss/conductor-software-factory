"""Size the decision before allocating effort to the architect's sessions.

Run R097 used xhigh for all eleven turns, including reading code and writing
seven scripts. Keep the hard decisions in the kickoff and parallel check authors.

The same call names the request's stacks, its spec kind and the skills it uses, so the plan is given the rules of
those only: a console Tetris in Go was planned reading every stack's split rules, the iOS platform rule and the TLA+
and OpenSpec formats, and offered Conductor scaffolding and front-end design skills (run R301, 2026-12-19). The
rest stays one file away (`.cc-cache/`), and a person's own choices are never trimmed (swarm_setup).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

log = logging.getLogger(__name__)

EFFORTS = ("low", "medium", "high", "xhigh")
# R279 treated a caller-supplied cursor as mutable service state. Reasoning
# effort and the need for a generated specification are independent decisions.
SPEC_CHOICE = (
    'Choose "none" when the acceptance client states the behavior completely. This includes simple tools, '
    'ordinary CRUD, pure transformations and read-only operations on caller-supplied data. A sorted result '
    'or a cursor passed back as an argument does not itself require a state machine. '
    'A single utility that reads files and reports a result gets "none". Parsing, comparison, formatting '
    'and exit status are steps of one operation, not separate parts. Illustrate edge cases in its client. '
    'Choose "openspec" for requirements shared across independently implemented parts that examples alone '
    'would leave ambiguous. '
    'Choose "tla" for a stateful core where correctness depends on histories the checks cannot exhaust, '
    'such as concurrent writes, transaction ordering or recovery after a crash. '
    'Keep "none" for a follow-up or a round of fixes on code that exists and has no spec unless requested.')
RULE = ("Choose planning effort by the hardest decision the request requires. "
        "`low` for an obvious result with no design decision, like Hello World or a mechanical edit. "
        "`medium` for ordinary tools, pages, CRUD and changes following an existing example. "
        "Stay at `medium` when a stateless utility just needs sensible defaults for ordinary inputs, "
        "duplicates, ordering, output and errors. Count the decisions, not the pipeline stages. "
        "`high` for interacting rules, data integrity, state transitions, protocols, algorithms or a design team. "
        "`xhigh` when the requested change makes several parts jointly uphold difficult guarantees, "
        "such as concurrent updates that must survive recovery across storage and public clients. "
        "In why, name the hardest guarantee and the affected parts from the request, supplied contract or repository. "
        "Repository size, the number of files and the length of the request alone never increase effort. "
        "A short request or a single file can still involve hard guarantees. "
        "Use a TEAM of architects only when several subsystems require independent design or must agree on new seams. "
        "Otherwise set `team` false. "
        "`stacks`: the stacks the requested work uses, and the ones the repository already shows. `spec`: " + SPEC_CHOICE + " `skills`: "
        "of the skills offered, the ones this request's work would actually use; none when none applies. "
        "For high or xhigh changes to existing code, assign parallel reads independent of team size. "
        "One short question per independent issue or subsystem, covering ALL requested changes, even for a solo lead. "
        "Give each its own batch of relevant tracked source files. Use exact paths from the inventory or request. "
        "Include :line or :start-end for cited locations, multiple ranges per file if needed. Include relevant "
        "public callers and integration examples when known. Do not invent paths. "
        "Use reads=[] for simple work, a single focused question, or an empty project. "
        "Answer with the JSON object only.")
SPECS = ("none", "openspec", "tla")


def schema(skills: list[str] | None = None) -> dict:
    from common import stacks
    props = {"effort": {"type": "string", "enum": list(EFFORTS)}, "team": {"type": "boolean"},
             "stacks": {"type": "array", "items": {"type": "string", "enum": stacks.ids()}},
             "spec": {"type": "string", "enum": list(SPECS)}, "why": {"type": "string"}}
    props["reads"] = {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["question", "files"],
        "properties": {"question": {"type": "string"}, "files": {"type": "array", "items": {"type": "string"}}}}}
    if skills:
        props["skills"] = {"type": "array", "items": {"type": "string", "enum": list(skills)}}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


SCHEMA = schema()
FILES_SHOWN = 400


def stages(judged: dict, *, new_project: bool, team: bool) -> dict:
    """Keep straightforward work in one session even on an empty tree."""
    level = judged.get("effort")
    direct = not team and level in ("low", "medium")
    hard = "xhigh" if new_project or level == "xhigh" else "high"
    return {"initial": "" if direct else hard, "plan": "low" if direct and level == "low" else "medium",
            "checks": hard}


def brief(work: str) -> str:
    """Give sizing and kickoff the same evidence without dumping the entire project."""
    from common import context_pack
    parts = [context_pack.given_part(work)[:6000]]
    for name in context_pack.product_sources(work):
        parts.append(f"Supplied product context ({name})\n" + context_pack._doc_text(work, name)[:4000])
    return "\n".join(parts)[:16000]


def inventory(files: list[str]) -> str:
    # A sorted prefix can show nothing but the first package in a monorepo.
    if len(files) <= FILES_SHOWN:
        return "\n".join(files)
    return f"Sample of {len(files)} tracked files\n" + "\n".join(
        files[i * len(files) // FILES_SHOWN] for i in range(FILES_SHOWN))


def judge(request: str, files: list[str], *, model: str, usage_run: str = "", author: str | None = None,
          client=None, backend: str = "claude", work: str = "", skills: list[tuple[str, str]] | None = None) -> dict:
    """``{"effort", "team", "stacks", "spec", "skills", "reads", "why", "costUsd"}``. ``skills`` are the offered ones
    (name, description). When the call failed ``effort`` and ``spec`` are "", ``team``, ``stacks`` and ``skills``
    None: then everything is given and decided as before."""
    from common import backend_auth, cost, usage
    try:
        listing = inventory(files)
        names = [n for n, _ in (skills or [])]
        offered = "".join(f"- {n}: {str(d or '')[:300]}\n" for n, d in (skills or []))
        prompt = (f"{RULE}\n\n<request>\n{request}\n</request>\n\n"
                  f"<repository files>\n{listing}\n</repository files>"
                  + (f"\n\n<skills offered>\n{offered}</skills offered>" if names else ""))
        if backend == "claude":
            client = client or backend_auth.claude_client()
            from common.run_budget import Meter
            meter = Meter(usage_run, author, model)
            meter.require()
            response = client.messages.create(
                model=model, max_tokens=4096,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema(names)}},
                messages=[{"role": "user", "content": prompt}])
            usage.anthropic_response(response, model, usage_run, author)
            counts = response.usage.model_dump() if hasattr(response.usage, "model_dump") else dict(vars(response.usage))
            usd = cost.price_usage(counts, model)
            meter.update(usd, cost.usage_tokens(counts), final=True)
            answer = json.loads("".join(b.text for b in response.content if getattr(b, "type", "") == "text"))
        else:
            # Same single sizing response on backends without a Messages API.
            # No tools, repository exploration or writes during classification.
            from common.coding_agent import run_coding_agent
            result = asyncio.run(run_coding_agent(
                prompt, worktree=work, model=model, backend=backend, effort="low", output_schema=schema(names),
                tools=[], allowed_tools=[], include_file_tree=False, include_repo_guide=False, usage_run=usage_run, spend_author=author))
            answer = result.get("structured")
            if not isinstance(answer, dict):
                raise ValueError("no structured sizing response")
            usd = result.get("cost_usd") or 0.0
        effort = str(answer.get("effort") or "")
        team = answer.get("team")
        stacks = answer.get("stacks")
        picked = answer.get("skills") if names else []
        return {"effort": effort if effort in EFFORTS else "", "team": team if isinstance(team, bool) else None,
                "stacks": [str(s) for s in stacks] if isinstance(stacks, list) else None,
                "spec": str(answer.get("spec") or "") if answer.get("spec") in SPECS else "",
                "skills": [str(s) for s in picked if s in names] if isinstance(picked, list) else None,
                "reads": answer.get("reads") if isinstance(answer.get("reads"), list) else [],
                "why": str(answer.get("why") or ""), "costUsd": usd}
    except Exception as e:  # noqa: BLE001 — kickoff still runs with the complete guidance
        log.warning("the plan's effort was not judged: %s", e)
        return {"effort": "", "team": None, "stacks": None, "spec": "", "skills": None,
                "why": f"not judged: {type(e).__name__}: {e}", "costUsd": 0.0}


def before_planning(inputs: dict, work: str, request: str, run: str,
                    skills: list[tuple[str, str]] | None = None) -> dict:
    """Use the design role's first cloud tier. Local tiers retain their own effort."""
    from common import git
    from common.model_policy import ModelPolicyError, select_role_tier
    try:
        tier, _ = select_role_tier({**inputs, "modelTier": 0}, role="design", worktree=work)
    except (ModelPolicyError, ValueError) as e:
        log.warning("no judgement before planning: %s", e)
        return {}
    backend = tier.get("agent")
    if backend not in ("claude", "codex", "antigravity") or tier.get("endpoint") == "local" or not tier.get("model"):
        return {}
    files = [f for f in git.git(work, "ls-files", check=False).stdout.splitlines() if f]
    if len(request) > 24000:
        request = request[:16000] + "\n…\n" + request[-8000:]
    request += "\n" + brief(work)
    judged = judge(request, files, model=str(tier["model"]), usage_run=run, author="lead:plan-judge",
                   skills=skills, work=work, backend=backend)
    if judged.get("effort") in ("high", "xhigh"):
        judged["reads"] = context_reads(files, judged.get("reads") or [])
    else:
        judged["reads"] = []
    return judged


def context_reads(files, reads):
    """Resolve a short citation only when it names exactly one tracked file."""
    from common import context_pack
    paths = set(files)
    jobs = {}
    for read in reads:
        if not isinstance(read, dict) or not isinstance(read.get("files"), list):
            continue
        question = str(read.get("question") or "").strip()
        batch = []
        for name in read["files"]:
            path, _, lines = str(name).partition(":")
            if path not in paths:
                matches = [f for f in paths if f.endswith("/" + path)]
                if len(matches) != 1:
                    continue
                path = matches[0]
            if (not re.fullmatch(r"[\w./@+-]+", path)
                    # A tracked client under .cc/checks is source too (R071). Other hidden files stay out.
                    or any(p.startswith(".") for p in path.removeprefix(".cc/checks/").split("/"))
                    or path.rpartition(".")[2] not in context_pack._SOURCE | {"toml", "sql", "md", "sh"}
                    or context_pack._words(path) & {"secret", "secrets", "credentials", "privatekey", "keystore"}):
                continue
            batch.append(path + (":" + lines if re.fullmatch(r"[0-9]{1,8}(-[0-9]{1,8})?", lines) else ""))
        if question:
            jobs[question] = list(dict.fromkeys(batch))
    # A tiny SDK (R055) had one readable module and a question with no source.
    # Leave it to the lead. Keep empty questions as explicit gaps on larger investigations.
    batches = {}
    for question, batch in jobs.items():
        batches.setdefault(tuple(sorted(batch)), []).append(question)
    if sum(bool(batch) for batch in batches) < 2:
        return []
    return [{"question": " ".join(questions), "files": list(batch)} for batch, questions in batches.items()]
