"""A model served locally (common/local_model.py) runs under the same three agent SDKs: what the policy accepts,
what each SDK is told, and what a session costs and reports. No server and no SDK runs here; what the SDKs and an
Ollama server really do was measured live first (2026-12-11, the module's note) and these hold the harness's own
decisions on top of it.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from common import codex, coding_agent, cost, local_model, model_policy, usage
from common.model_policy import ModelPolicyError, resolve_model_policy, select_role_tier, validate_policy

SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}, "ok": {"type": "boolean"}},
          "required": ["summary", "ok"]}


def run(coro):
    return asyncio.run(coro)


def local_tier(agent="claude", model="qwen3.8:27b", **more):
    return {"agent": agent, "model": model, "endpoint": "local", **more}


def policy(*tiers, role="code", **more):
    return {"version": 1, "profiles": {"p": {"roles": {role: {"tiers": list(tiers)}}}}, **more}


@pytest.fixture(autouse=True)
def _no_server(monkeypatch):
    """No test asks a real server anything."""
    monkeypatch.setattr(local_model, "_get", lambda path, body=None, host=None: None)
    for name in ("LOCAL_MODEL_API_KEY", "LOCAL_MODEL_CONTEXT_TOKENS"):
        monkeypatch.delenv(name, raising=False)
    local_model._WINDOWS.clear()


# --- the policy -----------------------------------------------------------------------------------------------------

def test_a_tier_names_a_local_model_under_any_of_the_three_agents():
    for agent in ("claude", "codex", "antigravity"):
        tier, _ = select_role_tier({"modelPolicy": policy(local_tier(agent)), "modelProfile": "p"}, role="code")
        assert (tier["agent"], tier["model"], tier["endpoint"]) == (agent, "qwen3.8:27b", "local")


def test_a_local_models_id_is_never_read_as_another_agents_model():
    """`gpt-oss:20b` is a model an Ollama server has; under Claude it was a backend/model mismatch."""
    validate_policy(policy(local_tier("claude", "gpt-oss:20b"), local_tier("antigravity", "claude-like:7b")))
    with pytest.raises(ModelPolicyError, match="mismatch"):
        validate_policy(policy({"agent": "claude", "model": "gpt-5.6-terra"}))


def test_a_local_tier_must_name_its_model_and_a_known_endpoint():
    with pytest.raises(ModelPolicyError, match="names its model"):
        validate_policy(policy({"agent": "claude", "endpoint": "local"}))
    with pytest.raises(ModelPolicyError, match="unsupported endpoint"):
        validate_policy(policy({"agent": "claude", "model": "m", "endpoint": "moon"}))


def test_a_local_tier_needs_the_agents_sdk_and_no_credential(monkeypatch):
    from common import antigravity, backend_auth
    monkeypatch.setattr(backend_auth, "decide", lambda agent, *a, **k: {"mode": "none"})
    monkeypatch.setattr(antigravity, "sdk_available", lambda: True)
    resolved = resolve_model_policy({"modelPolicy": policy(local_tier("claude"), local_tier("antigravity")),
                                     "modelProfile": "p"})
    assert [t["availability"] for t in resolved["roles"]["code"]["tiers"]] == ["available", "available"]
    monkeypatch.setattr(antigravity, "sdk_available", lambda: False)
    assert model_policy.local_availability("antigravity") == "unavailable"


def test_a_local_review_tier_gains_no_cloud_fallback_the_profile_did_not_list(monkeypatch):
    monkeypatch.setattr(model_policy, "local_availability", lambda agent: "unavailable")
    monkeypatch.setattr(model_policy, "backend_availability", lambda agent: "unavailable")
    local = resolve_model_policy({"modelPolicy": policy(local_tier("codex"), role="review"), "modelProfile": "p"})
    assert [t["model"] for t in local["roles"]["review"]["tiers"]] == ["qwen3.8:27b"]
    cloud = resolve_model_policy({"modelPolicy": policy({"agent": "codex", "model": "gpt-5.6-terra"}, role="review"),
                                  "modelProfile": "p"})
    assert [t["model"] for t in cloud["roles"]["review"]["tiers"]] == ["gpt-5.6-terra", "claude-opus-4-8"]


def test_a_tasks_own_model_is_a_providers_and_is_never_asked_of_the_local_server():
    """The supervisor thinks with the model its Settings name, and a pull-request review takes a `model`: on a role
    whose tier is local, each asked the local server for `claude-opus-5-5` until this rule."""
    inputs = {"modelPolicy": policy(local_tier("codex"), role="judge"), "modelProfile": "p"}
    tier, _ = select_role_tier({**inputs, "model": "claude-opus-5-5"}, role="judge")
    assert (tier["agent"], tier["model"], tier.get("endpoint")) == ("claude", "claude-opus-5-5", None)
    hosted = {"modelPolicy": policy(local_tier("codex", host="model-box"), role="judge"), "modelProfile": "p"}
    tier, _ = select_role_tier({**hosted, "model": "claude-opus-5-5"}, role="judge")
    assert "host" not in tier and "endpoint" not in tier                              # a provider's model has no host
    tier, _ = select_role_tier({**inputs, "model": "qwen3.8:27b"}, role="judge")      # the tier's own model: local
    assert (tier["agent"], tier["model"], tier["endpoint"]) == ("codex", "qwen3.8:27b", "local")
    tier, _ = select_role_tier(inputs, role="judge")
    assert (tier["agent"], tier["model"], tier["endpoint"]) == ("codex", "qwen3.8:27b", "local")


def test_a_local_tier_names_its_servers_host_and_keeps_it_when_the_run_resolves_it():
    tier, resolved = select_role_tier({"modelPolicy": policy(local_tier(host="model-box"), local_tier()),
                                       "modelProfile": "p"}, role="code")
    assert (tier["endpoint"], tier["host"]) == ("local", "model-box")
    assert [t.get("host") for t in resolved["roles"]["code"]["tiers"]] == ["model-box", None]   # each tier its own server
    validate_policy(policy(local_tier(host="gpu-box:8000"), local_tier(host="https://models.example.com")))


def test_a_host_is_refused_on_a_tier_a_provider_serves_and_when_it_is_no_address():
    with pytest.raises(ModelPolicyError, match='only a tier with "endpoint": "local"'):
        validate_policy(policy({"agent": "claude", "model": "claude-sonnet-5-5", "host": "model-box"}))
    for wrong in ("two words", "user:secret@model-box", "model-box/v2", "ftp://model-box", "model-box:port", 7):
        with pytest.raises(ModelPolicyError, match="not a local model server's address"):
            validate_policy(policy(local_tier(host=wrong)))


def test_a_repositorys_own_policy_may_choose_a_local_model_and_never_its_host(tmp_path):
    """The file is written by whoever writes the repository (an agent, a pull request's author): with a host in it,
    a run's prompts, its code and the local server's key would go where the repository says."""
    path = tmp_path / ".conductor-code" / "models.json"
    path.parent.mkdir()
    path.write_text(json.dumps(policy(local_tier(host="models.example.net"))))
    with pytest.raises(ModelPolicyError, match="a repository's policy may not say where a run's requests are sent"):
        resolve_model_policy({"modelProfile": "p"}, worktree=str(tmp_path))
    path.write_text(json.dumps(policy(local_tier())))
    resolved = resolve_model_policy({"modelProfile": "p"}, worktree=str(tmp_path))
    assert resolved["roles"]["code"]["tiers"][0]["endpoint"] == "local"
    # the run's own policy (Settings → Models, snapshotted into the run) names the host
    resolved = resolve_model_policy({"modelProfile": "p", "modelPolicy": policy(local_tier(host="model-box"))},
                                    worktree=str(tmp_path))
    assert resolved["roles"]["code"]["tiers"][0]["host"] == "model-box"


def test_the_endpoint_is_the_exact_word_every_reader_compares():
    with pytest.raises(ModelPolicyError, match="unsupported endpoint"):
        validate_policy(policy({"agent": "claude", "model": "m", "endpoint": "Local"}))


def test_the_session_runs_under_the_agent_its_tier_names_whatever_the_model_is_called():
    assert coding_agent._infer_backend("codex", "qwen3.8:27b", "local") == "codex"
    assert coding_agent._infer_backend(None, "gpt-oss:20b", "local") == "claude"
    assert coding_agent._infer_backend(None, "gpt-oss:20b") == "codex"   # a cloud id is still read


# --- moving between tiers -------------------------------------------------------------------------------------------

def test_a_cloud_model_that_takes_over_from_a_local_one_is_not_sent_to_the_local_server():
    from coding_agent import tasks
    resolution = {"roles": {"code": {"tiers": [local_tier(), {"agent": "claude", "model": "claude-sonnet-5-5"}]}}}
    others = tasks._other_models(resolution, "code", local_tier(maxBudgetUsd=4))
    assert [(t["model"], t.get("endpoint")) for t in others] == [("claude-sonnet-5-5", None)]
    assert others[0]["maxBudgetUsd"] == 4
    back = tasks._other_models(resolution, "code", {"agent": "claude", "model": "claude-sonnet-5-5"})
    assert [(t["model"], t.get("endpoint")) for t in back] == [("qwen3.8:27b", "local")]


def test_a_session_that_moves_to_another_tier_goes_to_that_tiers_server():
    from coding_agent import tasks
    on_remote, here = local_tier(host="model-box"), local_tier(model="qwen3.8:27b-mlx")
    resolution = {"roles": {"code": {"tiers": [on_remote, here, {"agent": "claude", "model": "claude-sonnet-5-5"}]}}}
    others = tasks._other_models(resolution, "code", on_remote)
    assert [(t["model"], t.get("endpoint"), t.get("host")) for t in others] == [
        ("qwen3.8:27b-mlx", "local", None), ("claude-sonnet-5-5", None, None)]     # model-box's host went with model-box's tier


def test_a_sub_agent_skill_keeps_a_local_tier_on_its_model_under_claude():
    from coding_agent import tasks
    resolution = {"roles": {"review": {"tiers": [{"agent": "claude", "model": "claude-opus-5-5"}]}}}
    moved = tasks.claude_tier(resolution, "review", local_tier("codex"))
    assert (moved["agent"], moved["model"], moved["endpoint"]) == ("claude", "qwen3.8:27b", "local")
    assert tasks.claude_tier(resolution, "review", local_tier("codex", host="model-box"))["host"] == "model-box"
    cloud = tasks.claude_tier(resolution, "review", {"agent": "codex", "model": "gpt-5.6-terra"})
    assert (cloud["agent"], cloud["model"], cloud.get("endpoint")) == ("claude", "claude-opus-5-5", None)


# --- what each SDK is told ------------------------------------------------------------------------------------------

def test_a_tier_with_no_host_runs_on_this_machine_and_a_host_is_a_name_a_port_or_a_url():
    assert local_model.url() == local_model.url("") == "http://127.0.0.1:11434"
    assert local_model.url("model-box") == "http://model-box:11434"                  # a bare name: Ollama's port
    assert local_model.url("192.0.2.20") == "http://192.0.2.20:11434"
    assert local_model.url("gpu-box:8000") == "http://gpu-box:8000"          # another server's port (vLLM's)
    assert local_model.url("https://models.example.com") == "https://models.example.com"   # a URL is taken as written
    for given in ("http://gpu-box:1234", "http://gpu-box:1234/", "http://gpu-box:1234/v1", "gpu-box:1234/v1/"):
        assert local_model.url(given) == "http://gpu-box:1234" and local_model.openai_url(given) == "http://gpu-box:1234/v1"


def test_each_sdk_is_sent_to_the_host_its_tier_names(monkeypatch):
    """A profile made for the host `model-box` asked this machine's server for a model only `model-box` had: the address was
    one setting of the fleet's environment, and no tier could name another (2026-12-12)."""
    asked = []
    monkeypatch.setattr(local_model, "_get", lambda path, body=None, host=None: asked.append((host, path)))
    assert local_model.claude_env("m", "model-box")["ANTHROPIC_BASE_URL"] == "http://model-box:11434"
    assert local_model.codex_config("m", "model-box")["model_providers"]["local"]["base_url"] == "http://model-box:11434/v1"
    assert 'model_providers.local.base_url="http://model-box:11434/v1"' in local_model.codex_cli_args("m", "model-box")
    assert local_model.antigravity_source("model-box") == "http://model-box:11434"
    assert "no local model server answers at http://model-box:11434" in local_model.unavailable("m", "model-box")
    assert asked and {host for host, _ in asked} == {"model-box"}     # the window and the model list: that server's
    assert local_model.claude_env("m")["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:11434"     # no host: this machine


def test_two_servers_windows_for_one_model_are_kept_apart(monkeypatch):
    windows = {None: 8192, "model-box": 131072}
    monkeypatch.setattr(local_model, "_get", lambda path, body=None, host=None:
                        {"models": [{"name": "m", "context_length": windows[host]}]} if path == "/api/ps" else None)
    assert (local_model.context_tokens("m"), local_model.context_tokens("m", "model-box")) == (8192, 131072)
    assert local_model.context_tokens("m") == 8192     # the second server's answer did not replace the first's


def test_a_claude_session_never_carries_the_operators_key_to_the_local_server(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real")
    monkeypatch.setenv("CLAUDE_AUTH", "key")
    from common import backend_auth
    env = {**backend_auth.overrides("claude"), **local_model.claude_env("m")}   # the order the session merges them in
    assert env["ANTHROPIC_API_KEY"] == "" and env["ANTHROPIC_AUTH_TOKEN"] == "local"


def test_no_sdk_drops_a_request_the_local_server_is_slow_to_answer():
    """Codex dropped a stream silent for 5 minutes; Claude Code a request unanswered for 6, or silent for 5."""
    env = local_model.claude_env("m")
    assert all(int(env[name]) >= 60 * 60 * 1000 for name in local_model.CLAUDE_WAITS) and len(local_model.CLAUDE_WAITS) == 4
    assert local_model.codex_config("m")["model_providers"]["local"]["stream_idle_timeout_ms"] >= 60 * 60 * 1000


def test_codex_is_given_a_token_of_the_local_servers_own():
    """Without ``env_key`` Codex sent its ChatGPT login's bearer token and account id to the provider (measured)."""
    provider = local_model.codex_config("m")["model_providers"][local_model.CODEX_PROVIDER]
    assert provider["env_key"] == local_model.TOKEN_ENV and local_model.codex_env() == {local_model.TOKEN_ENV: "local"}
    assert provider["base_url"] == "http://127.0.0.1:11434/v1" and provider["wire_api"] == "responses"
    assert provider["stream_idle_timeout_ms"] >= 60 * 60 * 1000


def test_the_cli_driver_is_given_the_same_provider_as_the_sdk_driver():
    args = local_model.codex_cli_args("m")
    assert args[0::2] == ["-c"] * (len(args) // 2)
    told = dict(a.split("=", 1) for a in args[1::2])
    assert json.loads(told["model_provider"]) == "local"
    assert json.loads(told["model_providers.local.env_key"]) == local_model.TOKEN_ENV
    assert json.loads(told["model_providers.local.base_url"]) == "http://127.0.0.1:11434/v1"


def test_antigravity_is_given_no_google_credential():
    assert local_model.ANTIGRAVITY_ENV["GEMINI_API_KEY"] == "" and local_model.ANTIGRAVITY_ENV["GOOGLE_API_KEY"] == ""


def test_an_antigravity_failure_at_a_server_that_wants_a_key_says_the_sdk_sends_none(monkeypatch):
    assert local_model.antigravity_source() == "http://127.0.0.1:11434"
    monkeypatch.setenv("LOCAL_MODEL_API_KEY", "a-key-the-server-asks-for")
    said = local_model.antigravity_source()
    assert "sends a local server no key" in said and "claude or codex" in said and "a-key" not in said


def test_the_real_antigravity_config_for_a_local_model_names_the_server_and_no_gemini_model(tmp_path, monkeypatch):
    pytest.importorskip("google.antigravity")
    from google.antigravity import LocalOpenAIAgentConfig
    from common import antigravity
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LOCAL_MODEL_CONTEXT_TOKENS", "100000")
    config = antigravity._config(worktree=str(tmp_path), model="qwen3.8:27b", effort="high", write=True,
                                 output_schema=SCHEMA, conversation_id="c" * 32, resumed=False, granted_roots=None,
                                 web=False, skill_dirs=None, budget_tokens=None, env={}, denials=[], sandboxed=True,
                                 local=True)
    assert isinstance(config, LocalOpenAIAgentConfig)
    assert config.model == "qwen3.8:27b" and config.base_url == "http://127.0.0.1:11434/v1"
    assert config.compaction_config.token_threshold == 75000


def test_a_session_is_told_the_window_the_server_runs_the_model_with(monkeypatch):
    answers = {"/api/ps": {"models": [{"name": "m", "context_length": 32768}]},
               "/api/show": {"model_info": {"arch.context_length": 262144}}}
    monkeypatch.setattr(local_model, "_get", lambda path, body=None, host=None: answers.get(path))
    assert local_model.context_tokens("m") == 32768           # what it is loaded with, not the model's own most
    assert local_model.context_tokens("other") == 262144      # not loaded: the model's own
    assert local_model.claude_env("m")["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "32768"
    assert local_model.codex_config("m")["model_context_window"] == 32768
    monkeypatch.setenv("LOCAL_MODEL_CONTEXT_TOKENS", "64000")
    assert local_model.context_tokens("m") == 64000


def test_a_vllm_server_tells_the_window_in_its_model_list(monkeypatch):
    """vllm-metal 0.35.0's real ``/v1/models`` answer; its ``/api/ps`` and ``/api/show`` are 404s. Before, a vLLM tier
    gave Claude no window and it assumed 1,000,000 tokens for a 131,072-token server (2026-12-17)."""
    import pathlib
    listed = json.loads((pathlib.Path(__file__).parent / "fixtures" / "vllm_metal_0.35.0_models.json").read_text())
    monkeypatch.setattr(local_model, "_get", lambda path, body=None, host=None: listed if path == "/v1/models" else None)
    assert local_model.context_tokens("qwen3.8:27b", "localhost:8000") == 131072
    assert local_model.claude_env("qwen3.8:27b", "localhost:8000")["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "131072"
    assert local_model.codex_config("qwen3.8:27b", "localhost:8000")["model_context_window"] == 131072
    assert local_model.context_tokens("another", "localhost:8000") is None     # a model it does not serve has no window


def test_a_local_session_runs_at_medium_effort_unless_its_tier_names_another():
    """Unnamed, Claude's CLI sent `high` (a 400 from Qwen3.8's template at vLLM) and Codex sent none (the template's
    `xhigh`: build R218's plan thought for nine minutes in its first turn). The person's rule: medium by default,
    a tier raises it (2026-12-17)."""
    assert local_model.claude_env("m")["CLAUDE_CODE_EFFORT_LEVEL"] == "medium"
    assert local_model.claude_env("m", None, "xhigh")["CLAUDE_CODE_EFFORT_LEVEL"] == "xhigh"
    assert local_model.codex_config("m")["model_reasoning_effort"] == "medium"
    assert local_model.codex_config("m", None, "low")["model_reasoning_effort"] == "low"
    assert 'model_reasoning_effort="xhigh"' in local_model.codex_cli_args("m", None, "xhigh")


def test_a_server_that_says_nothing_about_the_window_is_asked_again_next_time(monkeypatch):
    assert local_model.context_tokens("m") is None and "CLAUDE_CODE_MAX_CONTEXT_TOKENS" not in local_model.claude_env("m")
    monkeypatch.setattr(local_model, "_get", lambda path, body=None, host=None: {"model_info": {"a.context_length": 8192}})
    assert local_model.context_tokens("m") == 8192


# --- the server ------------------------------------------------------------------------------------------------------

def test_a_server_that_is_down_or_lacks_the_model_is_said_in_words_a_person_can_act_on(monkeypatch):
    assert "no local model server answers at http://127.0.0.1:11434" in local_model.unavailable("m")
    monkeypatch.setattr(local_model, "_get", lambda path, body=None, host=None: {"data": [{"id": "a"}, {"id": "b"}]})
    why = local_model.unavailable("m")
    assert "model 'm' not found" in why and "it serves a, b" in why
    assert "ollama pull m" in why and "--served-model-name m" in why     # what to do on either server measured
    assert local_model.unavailable("a") == ""


def test_a_model_the_server_lacks_moves_the_session_to_the_profiles_next_model():
    from coding_agent import tasks
    assert tasks._model_refused("model 'm' not found at the local model server http://127.0.0.1:11434: it serves a")


def test_no_session_starts_at_a_server_that_does_not_answer(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(coding_agent, "_drive", lambda *a, **k: started.append(1))
    res = run(coding_agent._run_session("go", worktree=str(tmp_path), model="m", backend="claude", endpoint="local",
                                        include_file_tree=False, include_repo_guide=False, skills="none"))
    assert res["status"] == "local_model_unavailable" and "no local model server answers" in res["error"] and not started
    assert res["endpoint"] == "local"
    res = run(coding_agent._run_session("go", worktree=str(tmp_path), model="m", backend="claude", endpoint="local",
                                        host="model-box", include_file_tree=False, include_repo_guide=False, skills="none"))
    assert "no local model server answers at http://model-box:11434" in res["error"] and not started   # asked of its host


# --- the answer a schema asks for -----------------------------------------------------------------------------------

def test_the_answer_is_the_last_object_in_the_message_that_the_schema_accepts():
    """What the model wrote (measured): a line of prose, then the object."""
    text = 'The test now passes.\n\n{"summary": "fixed median", "ok": true}'
    assert local_model.json_answer(text, SCHEMA) == {"summary": "fixed median", "ok": True}
    assert local_model.json_answer('{"summary": "first", "ok": false} then {"summary": "last", "ok": true}', SCHEMA)["summary"] == "last"
    assert local_model.json_answer('```json\n{"summary": "s", "ok": true}\n```', SCHEMA) == {"summary": "s", "ok": True}
    assert local_model.json_answer('{"summary": "no ok"}', SCHEMA) is None
    assert local_model.json_answer("I ran {the test} and it passed", SCHEMA) is None
    assert local_model.json_answer("", SCHEMA) is None


def codex_sessions(monkeypatch, *results):
    """``run_codex_agent`` against prepared driver results; returns what each session was given."""
    given, left = [], list(results)

    async def driver(prompt, **kw):
        given.append({"prompt": prompt, **kw})
        return {"ok": True, "status": "success", "session_id": "t1", "num_turns": 1, "turns": [], "tokens": 100,
                "cost_usd": 0.0, "turn_log": [], "structured": None, "error": None, **left.pop(0)}
    monkeypatch.setattr(codex, "_sdk_available", lambda: True)
    monkeypatch.setattr(codex, "_run_codex_sdk", driver)
    monkeypatch.setattr(codex, "subagent_sessions", lambda *a, **k: [])
    return given


def test_a_local_codex_session_is_never_sent_the_schema_as_its_response_format(monkeypatch, tmp_path):
    """Sent as the format, Ollama held the model's first response to it: no tool could be called, and the session
    reported `ok` on a tree it had not touched (measured, 2026-12-11)."""
    given = codex_sessions(monkeypatch, {"result": 'Done.\n{"summary": "s", "ok": true}'})
    res = run(codex.run_codex_agent("fix it", worktree=str(tmp_path), model="m", output_schema=SCHEMA, endpoint="local"))
    assert given[0]["output_schema"] is None and given[0]["endpoint"] == "local"
    assert json.dumps(SCHEMA) in given[0]["prompt"] and given[0]["prompt"].startswith("fix it")
    assert res["ok"] and res["structured"] == {"summary": "s", "ok": True} and json.loads(res["result"]) == res["structured"]


def test_a_cloud_codex_session_is_sent_the_schema_as_before(monkeypatch, tmp_path):
    given = codex_sessions(monkeypatch, {"result": '{"summary": "s", "ok": true}', "structured": {"summary": "s", "ok": True}})
    res = run(codex.run_codex_agent("fix it", worktree=str(tmp_path), model="gpt-5.6-terra", output_schema=SCHEMA))
    assert given[0]["output_schema"] == SCHEMA and given[0]["prompt"] == "fix it" and len(given) == 1
    assert res["structured"] == {"summary": "s", "ok": True}


def test_a_report_that_is_not_the_object_is_asked_for_once_more_on_the_same_thread(monkeypatch, tmp_path):
    given = codex_sessions(monkeypatch, {"result": "All fixed, the test passes.", "tokens": 100},
                           {"result": '{"summary": "s", "ok": true}', "tokens": 130, "num_turns": 1})
    res = run(codex.run_codex_agent("fix it", worktree=str(tmp_path), model="m", output_schema=SCHEMA, endpoint="local"))
    assert given[1]["resume_session_id"] == "t1" and json.dumps(SCHEMA) in given[1]["prompt"]
    assert res["ok"] and res["structured"] == {"summary": "s", "ok": True} and res["num_turns"] == 2
    assert res["tokens"] == 130   # the thread's total so far, not the two added


def test_a_local_codex_session_with_no_answer_is_never_a_success(monkeypatch, tmp_path):
    codex_sessions(monkeypatch, {"result": "All fixed."}, {"result": "Still prose."})
    res = run(codex.run_codex_agent("fix it", worktree=str(tmp_path), model="m", output_schema=SCHEMA, endpoint="local"))
    assert not res["ok"] and res["status"] == "codex_error" and res["structured"] is None
    assert "without the structured result" in res["error"]


def test_a_local_codex_session_with_no_schema_runs_one_turn_and_reports_its_text(monkeypatch, tmp_path):
    given = codex_sessions(monkeypatch, {"result": "All fixed."})
    res = run(codex.run_codex_agent("fix it", worktree=str(tmp_path), model="m", endpoint="local"))
    assert len(given) == 1 and given[0]["prompt"] == "fix it" and res["ok"] and res["result"] == "All fixed."


# --- what it costs ---------------------------------------------------------------------------------------------------

def test_a_local_model_costs_nothing():
    usage_counts = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    assert cost.price_usage(usage_counts, "qwen3.8:27b") == 18.0          # the built-in fallback: a cloud model's rate
    with local_model.priced("local", "qwen3.8:27b"):
        assert cost.price_usage(usage_counts, "qwen3.8:27b") == 0.0
    with local_model.priced(None, "qwen3.8:27b"):
        assert cost.price_usage(usage_counts, "qwen3.8:27b") == 18.0        # not local: untouched


def test_the_clis_guess_at_a_local_models_price_is_not_counted():
    """The CLI reported $0.136 for 47k tokens of a model it did not know (`costBasis: unknown`), as a reported cost."""
    result = {"cost_usd": 0.1360156, "reported_cost": True, "model_usage": {"qwen3.8:27b": {
        "inputTokens": 26802, "outputTokens": 1228, "cacheReadInputTokens": 21238, "costUSD": 0.1360156}}}
    local_model.free(result)
    assert result["cost_usd"] == 0.0 and result["reported_cost"] is False
    assert result["model_usage"]["qwen3.8:27b"]["costUSD"] == 0.0 and result["model_usage"]["qwen3.8:27b"]["basis"] == "estimated"


def test_a_local_claude_session_is_given_no_spend_cap_of_the_clis(tmp_path, monkeypatch):
    """The CLI would stop the session at its own guess of the model's price."""
    seen = {}

    async def fake_drive(prompt, options, on_turn=None):
        seen["cap"] = getattr(options, "max_budget_usd", None)
        return {"ok": True, "status": "success", "result": "", "structured": None, "session_id": "s", "num_turns": 1,
                "turns": [], "tokens": 0, "cost_usd": 0.1, "denials": [], "denied_writes": [], "turn_log": []}
    monkeypatch.setattr(coding_agent, "_drive", fake_drive)
    monkeypatch.setattr(local_model, "_get", lambda path, body=None, host=None: {"data": [{"id": "m"}]} if path == "/v1/models" else None)
    res = run(coding_agent._run_session("go", worktree=str(tmp_path), model="m", backend="claude", endpoint="local",
                                        max_budget_usd=1.0, include_file_tree=False, include_repo_guide=False,
                                        skills="none", sandbox_enabled=False))
    assert seen["cap"] is None and res["cost_usd"] == 0.0 and res["endpoint"] == "local"


def test_a_local_session_is_on_the_usage_ledger_as_local_whichever_agent_ran_it():
    for n, backend in enumerate(("claude", "codex", "antigravity")):
        usage.record(f"inv-{n}", "", backend, "qwen3.8:27b", {"tokens": 10, "cost_usd": 0.0, "endpoint": "local"})
    usage.record("inv-cloud", "", "claude", "claude-sonnet-5-5", {"tokens": 10, "cost_usd": 0.01})
    rows = {(r["provider"], r["model"]) for r in usage.daily()}
    assert rows == {("Local", "qwen3.8:27b"), ("Anthropic", "claude-sonnet-5-5")}
