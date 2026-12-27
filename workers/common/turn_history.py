"""Caller-visible A2A turns. Serialize writers per run so a cursor never skips an uncommitted event."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import os
import re
import sqlite3
from uuid import UUID, uuid4

from common import csf_home, factory_db

URI = "urn:conductor:a2a:turn-history:v1"
PAGE = 100
DDL = """CREATE TABLE IF NOT EXISTS factory_a2a_turns (
    run TEXT NOT NULL, sequence BIGINT NOT NULL, occurred TEXT NOT NULL, text TEXT NOT NULL,
    PRIMARY KEY(run,sequence))"""
_current = ContextVar("factory_turn_session", default=None)
_TOOLS = frozenset("Read Write Edit Glob Grep Bash StructuredOutput view_file create_file edit_file run_command "
                   "commandExecution fileChange mcpToolCall webSearch command_execution file_change mcp_tool_call "
                   "web_search apply_patch".split())


@contextmanager
def _db():
    if factory_db.backend() == "sqlite":
        with factory_db.sqlite_db() as db:
            db.execute(DDL)
            yield db, "?"
    elif factory_db.dsn():
        with factory_db.connect() as db:
            if not db.execute("SELECT to_regclass('factory_a2a_turns')").fetchone()[0]:
                db.execute("SELECT pg_advisory_xact_lock(hashtext('factory_a2a_turns'))")
                db.execute(DDL)
            yield db, "%s"
    else:
        path = Path(os.getenv("SWARM_BLACKBOARD_DIR") or csf_home.home()) / "turn-history.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path)
        try:
            with db:
                db.execute(DDL)
                yield db, "?"
        finally:
            db.close()


def append(run, text, *, turn_id=None, kind="event"):
    # The existing journal stores text. A tagged row adds producer-supplied fields without
    # guessing turn boundaries for plain entries written by an earlier worker.
    if turn_id:
        text = "\x1e" + json.dumps({"turnId": turn_id, "kind": kind, "text": text})

    with _db() as (db, p):
        if p == "?":
            db.execute("BEGIN IMMEDIATE")
        else:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (run,))
        db.execute(f"INSERT INTO factory_a2a_turns SELECT {p},COALESCE(MAX(sequence),0)+1,{p},{p} "
                   f"FROM factory_a2a_turns WHERE run={p}",
                   (run, datetime.now(timezone.utc).isoformat(), text, run))


def page(run, after=None, limit=PAGE):
    with _db() as (db, p):
        cols = "SELECT sequence,occurred,text FROM factory_a2a_turns"
        if after is None:
            rows = db.execute(f"{cols} WHERE run={p} ORDER BY sequence DESC LIMIT {p}", (run, limit)).fetchall()[::-1]
        else:
            rows = db.execute(f"{cols} WHERE run={p} AND sequence>{p} ORDER BY sequence LIMIT {p}",
                              (run, after, limit+1)).fetchall()
    events = []
    for n, stamp, text in rows[:limit]:
        fields = json.loads(text[1:]) if text.startswith("\x1e") else {"text": text}
        events.append(dict(sequence=n, timestamp=stamp, **fields))
    return {"events": events, "hasMore": len(rows) > limit}


@lru_cache(maxsize=2048)
def _traced_root(wid):
    # Resolve trusted parent links, including generated round graphs. Workflow inputs are immutable.
    from common import conductor_config
    wf = conductor_config.api("GET", f"/workflow/{UUID(wid)}?includeTasks=false")
    if (wf.get("input") or {}).get("a2aTurnHistory") is True:
        return wid
    parent = wf.get("parentWorkflowId")
    return _traced_root(parent) if parent else None


def current_run():
    from conductor.client.context.task_context import get_task_context
    try:
        ctx = get_task_context()
    except RuntimeError:
        return None
    return _traced_root(ctx.get_workflow_instance_id())


@contextmanager
def session(run, backend, worktree=""):
    token = _current.set((run, backend, uuid4().hex[:12], worktree) if run else None)
    try:
        yield
    finally:
        _current.reset(token)


def recorder():
    return _current.get()


def event(turn, tool=None, outcome=None, *, call_id="", path="", current=None):
    current = current or _current.get()
    if current:
        run, backend, session_id, worktree = current
        text = f"{backend} {session_id} · turn {turn}"
        if tool:
            text += " · " + (tool if tool in _TOOLS else "tool")
        if path and worktree and isinstance(path, str):
            base = Path(worktree).absolute()
            file = Path(os.path.normpath(base / path))
            if file.is_relative_to(base):
                rel = file.relative_to(base).as_posix()
                if (re.fullmatch(r"[a-zA-Z0-9_/-][a-zA-Z0-9_./-]{0,140}", rel)
                        and all(not part.startswith(".") for part in Path(rel).parts)):
                    text += " " + rel
        if call_id:
            text += " [" + hashlib.sha256(str(call_id).encode()).hexdigest()[:12] + "]"
        if outcome:
            text += " · " + outcome
        append(run, text, turn_id=f"{session_id}/{turn}", kind="tool" if tool else "started")


def session_started(on_turn, session_id):
    """Persist the provider handle immediately, including sessions with no tool calls."""
    if on_turn and session_id:
        try:
            on_turn({"status": "IN_PROGRESS", "sessionId": session_id, "numTurns": 0, "turns": [], "tokenUsed": 0})
        except Exception:
            # A failed progress callback must not interrupt agent execution.
            pass
