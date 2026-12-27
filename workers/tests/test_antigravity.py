"""The Antigravity driver (common/antigravity.py) against a fake SDK: no network, no runtime.

What the real SDK does on this host was measured live first (Antigravity Step 0, 2026-12-01); these tests hold the
driver's own decisions on top of it: which writes the guard allows, how the runtime's refusals are read, what the
session reports for commands, structured output, budget, quota and a bad credential.
"""
from __future__ import annotations

import asyncio
import os
import types as pytypes

import pytest

from common import antigravity


def run(coro):
    return asyncio.run(coro)


# --- the guard ------------------------------------------------------------------------------------------------------

def test_a_write_inside_the_tree_is_allowed(tmp_path):
    assert antigravity.write_allowed(str(tmp_path / "src" / "a.py"), str(tmp_path))
    assert antigravity.write_allowed("src/a.py", str(tmp_path))


def test_a_write_outside_the_tree_or_into_git_is_refused(tmp_path):
    tree = tmp_path / "tree"
    tree.mkdir()
    assert not antigravity.write_allowed(str(tmp_path / "outside.txt"), str(tree))
    assert not antigravity.write_allowed(str(tree / ".git" / "config"), str(tree))
    assert not antigravity.write_allowed(str(tree / ".git"), str(tree))
    assert not antigravity.write_allowed("", str(tree))


def test_a_write_into_a_granted_root_is_allowed(tmp_path, monkeypatch):
    tree, granted = tmp_path / "tree", tmp_path / "cache"
    tree.mkdir()
    granted.mkdir()
    import common.codex as codex
    monkeypatch.setattr(codex, "writable_roots", lambda wt, roots=None: [os.path.realpath(str(granted))])
    assert antigravity.write_allowed(str(granted / "x"), str(tree), [str(granted)])


def test_the_path_comes_from_canonical_path_else_the_tools_argument():
    call = pytypes.SimpleNamespace(canonical_path="/a/b", args={"TargetFile": "/c"})
    assert antigravity.tool_path(call) == "/a/b"
    assert antigravity.tool_path(pytypes.SimpleNamespace(canonical_path=None, args={"TargetFile": "/c"})) == "/c"
    assert antigravity.tool_path(pytypes.SimpleNamespace(canonical_path="", args={"file_path": "/d"})) == "/d"
    assert antigravity.tool_path(pytypes.SimpleNamespace(args={})) == ""


def test_the_guard_records_every_refusal_and_a_read_only_session_writes_nothing(tmp_path):
    denials: list = []
    guard = antigravity.make_guard(str(tmp_path), True, None, denials)
    inside = pytypes.SimpleNamespace(name="create_file", canonical_path=None, args={"TargetFile": str(tmp_path / "a")})
    git = pytypes.SimpleNamespace(name="edit_file", canonical_path=None, args={"TargetFile": str(tmp_path / ".git/x")})
    assert guard(inside) is True
    assert guard(git) is False
    assert [d["path"] for d in denials] == [str(tmp_path / ".git/x")]
    ro = antigravity.make_guard(str(tmp_path), False, None, denials)
    assert ro(inside) is False


def test_the_runtimes_own_refusals_are_read_from_its_error_steps_once_each():
    err = pytypes.SimpleNamespace(name="ERROR")
    done = pytypes.SimpleNamespace(name="DONE")
    text = 'Access to path "/x/outside.txt" is denied. It is outside the allowed workspace directories: [/x/tree]'
    steps = [pytypes.SimpleNamespace(status=err, error=text), pytypes.SimpleNamespace(status=err, error=text),
             pytypes.SimpleNamespace(status=done, error=text), pytypes.SimpleNamespace(status=err, error="other")]
    out = antigravity.runtime_denials(steps)
    assert [d["path"] for d in out] == ["/x/outside.txt"]


def test_refusals_are_reported_as_lines_and_only_guarded_writes_as_denied_writes():
    lines, writes = antigravity.reported([
        {"tool": "create_file", "path": "/t/.git/a", "reason": "r"},
        {"tool": "edit_file", "path": "/t/.git/a", "reason": "r"},
        {"tool": "file access", "path": "/o", "reason": "outside"},
        {"tool": "run_command", "path": "", "reason": "no sandbox"},
    ])
    assert lines[0] == "create_file: /t/.git/a (r)"
    assert lines[3] == "run_command: (no sandbox)"
    assert writes == ["/t/.git/a"]


def test_thinking_billed_as_output_and_cached_reads_apart():
    meta = pytypes.SimpleNamespace(prompt_token_count=1000, cached_content_token_count=400, candidates_token_count=50,
                                   thoughts_token_count=25)
    assert antigravity._usage(meta) == {"input_tokens": 600, "cache_read_input_tokens": 400, "output_tokens": 75}


# --- a session against a fake SDK -----------------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, calls=(), text="done", structured=None, stop=None, usage=None, raise_structured=False):
        self._calls, self._text, self._structured, self._raise = list(calls), text, structured, raise_structured
        self.stop_reason = stop
        self.usage_metadata = usage or pytypes.SimpleNamespace(prompt_token_count=100, cached_content_token_count=0,
                                                               candidates_token_count=10, thoughts_token_count=0)
        self.cancelled = False

    @property
    def tool_calls(self):
        async def gen():
            for c in self._calls:
                yield c
        return gen()

    async def text(self):
        return self._text

    async def structured_output(self):
        if self._raise:
            raise ValueError("no structured output")
        return self._structured

    async def cancel(self):
        self.cancelled = True


class FakeAgent:
    """An ``Agent`` that answers each ``chat`` with the next prepared response."""
    responses: list = []
    history: list = []
    prompts: list = []
    error: Exception | None = None

    def __init__(self, config):
        self.config = config
        self.conversation = pytypes.SimpleNamespace(history=list(FakeAgent.history))

    async def __aenter__(self):
        if FakeAgent.error:
            raise FakeAgent.error
        return self

    async def __aexit__(self, *a):
        return False

    async def chat(self, prompt):
        FakeAgent.prompts.append(prompt)
        return FakeAgent.responses.pop(0)


@pytest.fixture
def fake_sdk(monkeypatch):
    FakeAgent.responses, FakeAgent.history, FakeAgent.prompts, FakeAgent.error = [], [], [], None
    monkeypatch.setattr(antigravity, "sdk_available", lambda: True)
    monkeypatch.setattr(antigravity, "_agent_class", lambda: FakeAgent)
    monkeypatch.setattr(antigravity, "_config", lambda **kw: kw)

    async def sandboxed(env):
        return True, ""
    monkeypatch.setattr(antigravity, "sandbox_available", sandboxed)
    monkeypatch.setattr(antigravity.backend_auth, "antigravity_auth",
                        lambda *a, **k: {"mode": "key", "source": "GEMINI_API_KEY", "detail": ""})
    monkeypatch.setattr(antigravity.backend_auth, "extra", lambda *a, **k: {})
    return FakeAgent


def call(name, **args):
    return pytypes.SimpleNamespace(name=name, args=args, canonical_path=None)


def test_a_session_reports_its_commands_turns_cost_and_the_runtimes_refusals(fake_sdk, tmp_path):
    seen = []
    fake_sdk.responses = [FakeResponse(calls=[call("run_command", command_line="pytest -q"),
                                              call("view_file", file_path=str(tmp_path / "main.py"), start_line=49, end_line=94),
                                              call("create_file", TargetFile=str(tmp_path / "a.py"))])]
    fake_sdk.history = [pytypes.SimpleNamespace(status=pytypes.SimpleNamespace(name="ERROR"),
                                                error='Access to path "/o.txt" is denied. It is outside the allowed '
                                                      'workspace directories: [/t]')]
    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path), model="gemini-3.8-flash",
                                              on_turn=seen.append))
    assert r["ok"] and r["status"] == "success"
    assert [c for _, c in r["command_times"]] == ["pytest -q", "Read main.py:50-95", f"edit {tmp_path / 'a.py'}"]
    assert seen[1]["turns"][-1]["commands"] == ["Read main.py:50-95"] and seen[1]["toolCalls"] == 2
    # The task reads them as [seconds, command] pairs, as from every driver (a dict per command failed run R129).
    from coding_agent.tasks import timing
    assert timing(r["command_times"])["firstEditSeconds"] is not None
    assert len(r["turn_log"]) == 3
    assert r["num_turns"] == 3 and len(seen) == 3
    assert r["cost_usd"] > 0 and r["tokens"] == 110
    assert r["denials"] == ["file access: /o.txt (outside the session's workspace (refused by the Antigravity runtime))"]
    assert r["denied_writes"] == []


def test_a_missing_structured_answer_gets_one_corrective_turn(fake_sdk, tmp_path):
    fake_sdk.responses = [FakeResponse(raise_structured=True), FakeResponse(structured={"summary": "s"})]
    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path), output_schema={"type": "object"}))
    assert r["ok"] and r["structured"] == {"summary": "s"}
    assert len(fake_sdk.prompts) == 2


def test_a_session_still_without_its_structured_answer_is_not_ok(fake_sdk, tmp_path):
    fake_sdk.responses = [FakeResponse(structured=None), FakeResponse(structured=None)]
    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path), output_schema={"type": "object"}))
    assert not r["ok"] and r["status"] == "antigravity_error" and "structured" in r["error"]


def test_at_run_exhaustion_the_session_pauses_for_a_grant(fake_sdk, tmp_path):
    big = pytypes.SimpleNamespace(prompt_token_count=10_000_000, cached_content_token_count=0,
                                  candidates_token_count=0, thoughts_token_count=0)
    resp = FakeResponse(calls=[call("view_file"), call("view_file")], usage=big)
    fake_sdk.responses = [resp]

    class Exhausted:
        async def observe(self, usd, tokens):
            return False

    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path), model="gemini-3.8-flash",
                                              meter=Exhausted()))
    assert resp.cancelled
    assert not r["ok"] and r["status"] == "budget_pause"


def test_an_exhausted_quota_is_the_usage_limit_the_task_waits_out(fake_sdk, tmp_path):
    from common import usage_limit
    fake_sdk.responses = [FakeResponse(stop=pytypes.SimpleNamespace(name="QUOTA_EXHAUSTED"))]
    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path)))
    assert not r["ok"] and r["error"] == antigravity.QUOTA_TEXT
    assert usage_limit.limited(r["error"])


def test_a_bad_credential_is_an_error_naming_the_credential_mode(fake_sdk, tmp_path):
    class AntigravityConnectionError(Exception):
        pass
    fake_sdk.error = AntigravityConnectionError("400 API_KEY_INVALID")
    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path)))
    assert not r["ok"] and r["status"] == "antigravity_error"
    assert "credential: key from GEMINI_API_KEY" in r["error"]


def test_no_credential_or_no_sdk_never_starts_a_session(fake_sdk, tmp_path, monkeypatch):
    monkeypatch.setattr(antigravity.backend_auth, "antigravity_auth",
                        lambda *a, **k: {"mode": "none", "source": "", "detail": "set GEMINI_API_KEY"})
    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path)))
    assert not r["ok"] and "no credential" in r["error"] and not fake_sdk.prompts
    monkeypatch.setattr(antigravity, "sdk_available", lambda: False)
    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path)))
    assert "not installed" in r["error"]


def test_without_a_sandbox_the_session_runs_no_commands_and_says_why(fake_sdk, tmp_path, monkeypatch):
    async def unsandboxed(env):
        return False, "no seatbelt"
    monkeypatch.setattr(antigravity, "sandbox_available", unsandboxed)
    fake_sdk.responses = [FakeResponse()]
    configs = []
    monkeypatch.setattr(antigravity, "_config", lambda **kw: configs.append(kw) or kw)
    r = run(antigravity.run_antigravity_agent("go", worktree=str(tmp_path)))
    assert configs[0]["sandboxed"] is False
    assert any("sandbox is unavailable" in d for d in r["denials"])


# --- the real SDK's config, built by the driver ---------------------------------------------------------------------

def test_the_config_turns_off_what_the_harness_does_not_allow(tmp_path, monkeypatch):
    pytest.importorskip("google.antigravity")
    from google.antigravity import BuiltinTools
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(antigravity.backend_auth, "antigravity_auth",
                        lambda *a, **k: {"mode": "key", "source": "GEMINI_API_KEY", "detail": ""})
    monkeypatch.setattr(antigravity.backend_auth, "antigravity_key", lambda *a, **k: "k")
    common = dict(worktree=str(tmp_path), model="gemini-3.8-flash", effort="high", output_schema=None,
                  conversation_id="a" * 32, resumed=False, granted_roots=None, web=False, skill_dirs=[],
                  env={}, denials=[])
    write = antigravity._config(write=True, sandboxed=True, **common)
    off = set(write.capabilities.disabled_tools)
    for tool in (BuiltinTools.RUN_WORKFLOW, BuiltinTools.INVOKE_SUBAGENT, BuiltinTools.ASK_QUESTION,
                 BuiltinTools.SEARCH_WEB):
        assert tool in off
    assert BuiltinTools.RUN_COMMAND not in off and BuiltinTools.CREATE_FILE not in off
    assert write.capabilities.enable_subagents is False
    assert write.capabilities.run_command_config.enable_sandbox is True
    assert write.workspaces == [str(tmp_path)]
    assert write.app_data_dir.startswith(str(tmp_path / "home"))
    read_only = set(antigravity._config(write=False, sandboxed=True, **common).capabilities.disabled_tools)
    assert {BuiltinTools.RUN_COMMAND, BuiltinTools.CREATE_FILE, BuiltinTools.EDIT_FILE} <= read_only
    packet = antigravity._config(write=False, sandboxed=True, response_only=True, **common)
    assert set(BuiltinTools) - set(packet.capabilities.disabled_tools) == {BuiltinTools.FINISH}
    no_sandbox = set(antigravity._config(write=True, sandboxed=False, **common).capabilities.disabled_tools)
    assert BuiltinTools.RUN_COMMAND in no_sandbox
