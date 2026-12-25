"""A session's work answered in one completion: for a lead whose prompt already holds the whole project.

The todo lead of run dafabddf planned in a Claude Code session: nine requests, each sending its whole context again
(65k to 97k tokens, 291k in all), for 479 s and $1.98, with nothing left to read. The same prompt sent once to the
Messages API took 139 s and $0.50 at medium effort, 251 s and $0.70 at high, and returned a valid plan both times
(2026-12-19). A completion has no tools: the files the instructions ask the lead to write (`.cc/design.md`, a check it
writes itself, a direct request's code) come back in the answer, and this module writes them. What the instructions
ask it to run, the harness runs when it measures.

The answer is asked for as JSON in the text, and checked here against the step's schema: the plan's schema compiles
to a grammar larger than the API takes for an enforced format ("The compiled grammar is too large"). An answer that
does not parse or does not match is sent back with what is wrong, as the Claude Code CLI does with StructuredOutput.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid

log = logging.getLogger(__name__)

ATTEMPTS = 3
MAX_TOKENS = 64_000
FILES_FIELD = {"type": "array", "description": "Every file you write, whole: its path from the repository root and its content.",
               "items": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                         "required": ["path", "content"]}}
SYSTEM = ("You answer in ONE reply and have no tools: everything you need is in the prompt, so read nothing more. Where "
          "the instructions say to write a file, put its whole content in `files` (its path from the repository root, "
          "and the content), and the harness writes it before anything else runs. Where they say to run something, do "
          "not: the harness runs every check when it measures. Your whole reply is ONE JSON object, no prose before or "
          "after it and no code fence, that matches this JSON schema:\n")


def answer_schema(schema: dict) -> dict:
    out = json.loads(json.dumps(schema or {"type": "object"}))
    out.setdefault("properties", {})["files"] = FILES_FIELD
    return out


def parse(text: str, schema: dict) -> tuple[dict | None, list[str]]:
    """The JSON object in an answer, and what in it does not match the schema."""
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text or "").strip())
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        return None, ["the reply holds no JSON object"]
    try:
        value = json.loads(body[start:end + 1])
    except ValueError as e:
        return None, [f"the reply is not valid JSON: {e}"]
    if not isinstance(value, dict):
        return None, ["the reply is not a JSON object"]
    import jsonschema
    errors = [f"{'/'.join(str(p) for p in e.absolute_path) or '(top)'}: {e.message[:300]}"
              for e in jsonschema.Draft202012Validator(schema).iter_errors(value)]
    return value, errors[:10]


def safe_path(worktree: str, path: str) -> str | None:
    """Where a returned file goes, or None for one outside the tree or in git's own folder."""
    raw = str(path or "").strip()
    rel = os.path.normpath(raw) if raw else ""
    if not rel or rel == "." or os.path.isabs(rel) or rel.startswith("..") or rel.split(os.sep)[0] == ".git":
        return None
    return os.path.join(worktree, rel)


def write_files(worktree: str, files) -> tuple[list[str], list[str]]:
    written, refused = [], []
    for entry in files if isinstance(files, list) else []:
        path = str((entry or {}).get("path") or "") if isinstance(entry, dict) else ""
        target = safe_path(worktree, path)
        if target is None:
            refused.append(path or "(no path)")
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(str(entry.get("content") or ""))
        written.append(os.path.relpath(target, worktree))
    return written, refused


def _result(ok: bool, **kw) -> dict:
    """The shape `run_coding_agent` returns, so the step reports, records spend and gates the same way."""
    base = {"ok": ok, "status": "completed" if ok else "error", "error": None, "model": "", "endpoint": "",
            "structured": None, "structured_attempts": [], "structured_salvaged": False, "result": "",
            "session_id": "", "turns": [], "num_turns": 0, "tokens": 0, "cost_usd": 0.0, "denials": [],
            "command_times": [], "turn_log": []}
    return {**base, **kw}


def run(prompt: str, *, worktree: str, model: str, schema: dict, effort: str | None = None, usage_run: str = "",
        author: str | None = None, max_budget_usd: float | None = None, on_turn=None, client=None) -> dict:
    """The step's answer in one completion (and up to two more when it does not match the schema), its files written."""
    from common import backend_auth, cost, usage
    client = client or backend_auth.claude_client()
    full = answer_schema(schema)
    messages = [{"role": "user", "content": prompt}]
    turns, attempts, tokens, usd, last = [], [], 0, 0.0, None
    session = uuid.uuid4().hex
    for n in range(1, ATTEMPTS + 1):
        if max_budget_usd is not None and usd >= max_budget_usd:
            return _result(False, error=f"the completion spent ${usd:.2f} of its ${max_budget_usd:.2f} without a valid "
                                        f"answer", model=model, tokens=tokens, cost_usd=usd, turns=turns, num_turns=n - 1,
                           structured_attempts=attempts, session_id=session)
        started = time.time()
        with client.messages.stream(model=model, max_tokens=MAX_TOKENS, system=SYSTEM + json.dumps(full),
                                    thinking={"type": "adaptive"}, output_config={"effort": effort or "high"},
                                    messages=messages) as stream:
            response = stream.get_final_message()
        counts = response.usage.model_dump() if hasattr(response.usage, "model_dump") else dict(vars(response.usage))
        usage.anthropic_response(response, model, usage_run, author)
        tokens += cost.usage_tokens(counts)
        usd += cost.price_usage(counts, getattr(response, "model", None) or model)
        text = "".join(getattr(b, "text", "") for b in response.content if getattr(b, "type", "") == "text")
        value, errors = parse(text, full)
        attempts.append(text[-20_000:])
        turns.append({"turn": n, "tokens": cost.usage_tokens(counts), "tools": [], "commands": [],
                      "seconds": round(time.time() - started, 1), "stop": getattr(response, "stop_reason", ""),
                      "text": "" if value is not None and not errors else "; ".join(errors)[:500]})
        if on_turn:
            on_turn({"status": "IN_PROGRESS", "turns": list(turns), "numTurns": n, "tokenUsed": tokens,
                     "sessionId": session})
        if value is not None and not errors:
            written, refused = write_files(worktree, value.pop("files", []))
            denials = [f"completion file outside the tree, not written: {p}" for p in refused]
            return _result(True, model=getattr(response, "model", None) or model, structured=value,
                           structured_attempts=attempts, tokens=tokens, cost_usd=usd, turns=turns, num_turns=n,
                           session_id=session, denials=denials, result=f"answered in {n} completion(s); wrote "
                                                                       f"{len(written)} file(s): {', '.join(written)}",
                           turn_log=[f"completion {t['turn']}: {t['seconds']} s, {t['tokens']} tokens" for t in turns])
        last = errors
        log.warning("completion %d of %d did not match the schema: %s", n, ATTEMPTS, "; ".join(errors)[:400])
        messages += [{"role": "assistant", "content": [b.model_dump() if hasattr(b, "model_dump") else b
                                                       for b in response.content]},
                     {"role": "user", "content": "Your reply does not match the schema: " + "; ".join(errors)
                      + ". Reply again with the whole JSON object, corrected, and nothing else."}]
    return _result(False, error="no answer matched the schema: " + "; ".join(last or []), model=model, tokens=tokens,
                   cost_usd=usd, turns=turns, num_turns=ATTEMPTS, structured_attempts=attempts, session_id=session)


def run_or_report(prompt: str, **kw) -> dict:
    """`run`, with an error the API raised (no credential, a refusal, a dropped connection) as a result: the step then
    runs as a session."""
    try:
        return run(prompt, **kw)
    except Exception as e:  # noqa: BLE001 — the session is the fallback, whatever the cause
        log.warning("completion failed: %s", e)
        return _result(False, error=f"{type(e).__name__}: {e}")
