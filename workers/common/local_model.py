"""A model served on this machine or network (Ollama, LM Studio, llama.cpp, vLLM), run by the same three agent SDKs.

A tier of a model profile that says ``"endpoint": "local"`` runs its ``model`` at the server its ``host`` names, this
machine's when it names none (``url``). The tier's
``agent`` still picks the SDK that drives the session (claude, codex or antigravity): its tools, its sandbox, its
session and its result are the ones a cloud session has. Only the model requests go somewhere else, each SDK by its
own setting (measured on Ollama 0.40.22 with qwen3.8:27b-mlx, 2026-12-11, and on vllm-metal 0.35.0 with
mlx-community/Qwen3.8-27B-4bit, 2026-12-17):

- Claude Agent SDK: ``ANTHROPIC_BASE_URL`` in the session's ``env`` (the server's ``/v1/messages``).
- Codex SDK: a ``model_provider`` in the thread's ``config`` (the server's ``/v1/responses``).
- Antigravity SDK: ``LocalOpenAIAgentConfig`` in place of ``LocalAgentConfig`` (the server's ``/v1/chat/completions``).

What each rule below rests on:

- No credential of the operator's reaches the server. Codex sent its ChatGPT login's bearer token and account id to
  a provider that named no key of its own, ``requires_openai_auth = false`` or not; with ``env_key`` it sends that
  variable's value and nothing else. Claude sends ``ANTHROPIC_AUTH_TOKEN`` (the API key is blanked whatever
  ``CLAUDE_AUTH`` says); Antigravity sends none.
- A local model costs nothing. The Claude CLI priced 47k tokens of a model it did not know at $0.136
  (``costBasis: unknown``) and the other two drivers fell back to $3 / $15 per million tokens: a run's budget would
  have been spent on money nobody paid.
- A session is told the model's real context window. The Claude CLI assumed 1,000,000 tokens for a 262,144 window,
  so it would compact long after the server had started dropping the conversation's beginning.
- No SDK drops a request the server is slow to answer (``UNTIL_IT_ANSWERS_MS``). The server queues what it cannot
  answer yet: eight sessions started together all finished, with no session limit of the harness's own.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("coding_agent.local_model")

LOCAL = "local"
ENDPOINTS = (LOCAL,)
DEFAULT_URL = "http://127.0.0.1:11434"   # this machine (localhost), Ollama's port
DEFAULT_PORT = 11434
DEFAULT_TOKEN = "local"                  # a server that checks no token ignores it
# The variable Codex reads its bearer token from (the provider's ``env_key``); set on the Codex process only.
TOKEN_ENV = "CONDUCTOR_LOCAL_MODEL_TOKEN"
CODEX_PROVIDER = "local"
# How long Codex lets a request's stream stay silent before it drops the request and sends it again (its own default
# is five minutes). A local server is silent while it reads the prompt (2m10s for Codex's own ~49k tokens of
# instructions, cold, on an M5 Max) and while the request waits its turn there; a dropped request's answer is still
# generated, for nobody. A day is "until it answers" (AGENTS.md, Conductor Timeout Policy: no execution deadlines).
UNTIL_IT_ANSWERS_MS = 24 * 60 * 60 * 1000
# The same for Claude Code. Left alone it closed a request that had no response after 360 s, and one whose stream
# had been silent for 300 s, and sent each again (measured against a server that never answers, 2026-12-11); with
# these four at a day it held both past those marks. One at a time: API_TIMEOUT_MS is the wait for a response,
# CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS the silent stream; the other two changed nothing alone and are set as measured.
CLAUDE_WAITS = ("API_TIMEOUT_MS", "CLAUDE_STREAM_FIRST_BYTE_TIMEOUT_MS", "CLAUDE_STREAM_IDLE_TIMEOUT_MS",
                "CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS")
FREE = {"input": 0.0, "output": 0.0}
# The effort a local session runs at when its tier names none; a tier raises it with its own `effort` (the person's
# rule, 2026-12-17). With none sent, Qwen3.8's template at vLLM thinks at `xhigh`: build c1ca60e1's plan session
# reasoned for nine minutes at 18 tokens/s in its first turn, without one tool call. medium is a word every server
# measured accepts (Ollama ignores the field).
DEFAULT_EFFORT = "medium"


def is_local(endpoint) -> bool:
    return endpoint == LOCAL


def url(host: str | None = None) -> str:
    """The server's address, without a trailing ``/v1``: each SDK adds the path its wire format has. ``host`` is what
    the tier names (docs/model-profiles.md, "Local models"): a name or address (``model-box``), with a port when it is not
    Ollama's (``gpu-box:8000``), or a whole URL, taken as written (``https://models.internal``). None is this
    machine. The address was one setting of the whole fleet's, read from its environment, until 2026-12-12: a profile
    made for the host ``model-box`` asked this machine's server for a model only ``model-box`` had, and pointing the fleet
    there took an ``.env`` and a restart."""
    given = str(host or "").strip().rstrip("/")
    if given.endswith("/v1"):
        given = given[:-3].rstrip("/")
    if not given:
        return DEFAULT_URL
    if "://" in given:
        return given
    try:
        port = urllib.parse.urlsplit("//" + given).port
    except ValueError:
        port = None   # not an address: ``host_problem`` says so before any session is given it
    return f"http://{given}" + ("" if port else f":{DEFAULT_PORT}")


def host_problem(host) -> str:
    """Why ``host`` cannot be a tier's server ("" when it can), for the policy's validator."""
    if host in (None, ""):
        return ""
    wrong = (f"{host!r} is not a local model server's address: give a host name or address, with a port when it is "
             f"not Ollama's {DEFAULT_PORT} (model-box, gpu-box:8000), or an http(s) URL")
    if not isinstance(host, str) or not host.strip() or any(c.isspace() for c in host.strip()):
        return wrong
    try:
        parts = urllib.parse.urlsplit(url(host))
        ok = (parts.scheme in ("http", "https") and bool(parts.hostname) and parts.port != 0
              and not (parts.username or parts.password or parts.path or parts.query or parts.fragment))
    except ValueError:
        ok = False
    return "" if ok else wrong


def openai_url(host: str | None = None) -> str:
    return url(host) + "/v1"


def token() -> str:
    return (os.environ.get("LOCAL_MODEL_API_KEY") or "").strip() or DEFAULT_TOKEN


# --------------------------------------------------------------------------- what the server says

def _get(path: str, body: dict | None = None, host: str | None = None):
    """The server's JSON answer to ``path``, or None when it gives none (down, or it has no such route)."""
    request = urllib.request.Request(url(host) + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"content-type": "application/json", "authorization": f"Bearer {token()}"})
    try:
        with urllib.request.urlopen(request) as response:  # noqa: S310 - the server the run's own policy names
            return json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _listed(host: str | None = None) -> list[dict] | None:
    """The server's ``/v1/models`` entries (every OpenAI-compatible server has the route); None when no server
    answers at the address."""
    answer = _get("/v1/models", host=host)
    if not isinstance(answer, dict):
        return None
    return [m for m in answer.get("data") or [] if isinstance(m, dict) and m.get("id")]


def served(host: str | None = None) -> list[str] | None:
    """The model ids the server lists; None when no server answers at the address."""
    listed = _listed(host)
    return None if listed is None else sorted(str(m["id"]) for m in listed)


def unavailable(model: str, host: str | None = None) -> str:
    """Why ``model`` cannot run at the server ("" when it can), in words a person can act on. The hints name Ollama
    and vLLM, the two servers measured (docs/model-profiles.md, "Measured")."""
    listed = served(host)
    if listed is None:
        return (f"no local model server answers at {url(host)}: start it (Ollama: `ollama serve`; vLLM: "
                f"`vllm serve <model>`) or correct the tier's host in Settings → Models")
    if model not in listed:
        return (f"model {model!r} not found at the local model server {url(host)}: it serves "
                f"{', '.join(listed) or 'no model'} (Ollama: `ollama pull {model}`; vLLM: start it with "
                f"`--served-model-name {model}`)")
    return ""


_WINDOWS: dict[tuple[str, str], int] = {}


def context_tokens(model: str, host: str | None = None) -> int | None:
    """The model's context window in tokens: ``LOCAL_MODEL_CONTEXT_TOKENS`` when set, else what the server says. vLLM
    lists it as the model's ``max_model_len`` in ``/v1/models`` (vllm-metal 0.35.0, 2026-12-17; its ``/api/ps`` and
    ``/api/show`` are 404s, so until then a vLLM tier gave Claude no window and it assumed 1,000,000 tokens for a
    131,072-token server). Ollama says it through its own routes: the window it loaded the model with, else the
    model's own. None when no route says: the SDK's own assumption then stands, and LOCAL_MODEL_CONTEXT_TOKENS is how
    to correct it."""
    try:
        named = int(os.environ.get("LOCAL_MODEL_CONTEXT_TOKENS") or 0)
    except ValueError:
        named = 0
    if named > 0:
        return named
    key = (url(host), model)
    if key in _WINDOWS:
        return _WINDOWS[key]
    found = None
    for entry in _listed(host) or []:
        if entry["id"] == model and isinstance(entry.get("max_model_len"), int) and entry["max_model_len"] > 0:
            found = entry["max_model_len"]
    running = None if found else _get("/api/ps", host=host)
    loaded = running.get("models") if isinstance(running, dict) else None
    for entry in loaded or []:
        if isinstance(entry, dict) and model in (entry.get("name"), entry.get("model")) and entry.get("context_length"):
            found = int(entry["context_length"])
    if not found:
        shown = _get("/api/show", {"model": model}, host=host)
        info = shown.get("model_info") if isinstance(shown, dict) else None
        for name, value in (info or {}).items():
            if str(name).endswith(".context_length") and isinstance(value, int) and value > 0:
                found = value
    if found:
        _WINDOWS[key] = found   # only what a server said: one that was down is asked again
    return found


# --------------------------------------------------------------------------- each SDK's settings

def claude_env(model: str, host: str | None = None, effort: str | None = None) -> dict[str, str]:
    """What a Claude Agent SDK session's ``env`` adds so its requests go to the server. Merged after the credential
    overrides: the API key is blank whatever CLAUDE_AUTH says, so the server is never sent it."""
    env = {"ANTHROPIC_BASE_URL": url(host), "ANTHROPIC_AUTH_TOKEN": token(), "ANTHROPIC_API_KEY": "",
           # Only the session's own requests: with it unset the CLI also asked the server to title the session
           # (one more generation on a server that answers one at a time) and pinged `/api/hello` on it.
           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
           # The effort the tier names, else DEFAULT_EFFORT. Left to itself the CLI sent `output_config.effort: high`
           # for a model it does not know; vLLM hands that to the model's chat template, and Qwen3.8's accepts only
           # xhigh, medium and low: every Claude session at vLLM failed on its first request with a 400 (2026-12-17;
           # Ollama ignores the field). This variable outranks the CLI's `--effort`, so it carries the tier's.
           "CLAUDE_CODE_EFFORT_LEVEL": str(effort or DEFAULT_EFFORT),
           **{name: str(UNTIL_IT_ANSWERS_MS) for name in CLAUDE_WAITS}}
    window = context_tokens(model, host)
    if window:
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(window)
    return env


def codex_config(model: str, host: str | None = None, effort: str | None = None) -> dict:
    """The Codex thread ``config`` that sends its requests to the server. ``env_key`` is what keeps the operator's
    ChatGPT login off them (see the module's note). The effort goes in ``model_reasoning_effort``: the turn's own
    ``effort`` never reached the request for a model Codex does not know (``reasoning: null``, measured 2026-12-17)."""
    config: dict = {"model_provider": CODEX_PROVIDER, "model_reasoning_effort": str(effort or DEFAULT_EFFORT),
                    "model_providers": {CODEX_PROVIDER: {"name": "Local model server", "base_url": openai_url(host),
                                                         "wire_api": "responses", "env_key": TOKEN_ENV,
                                                         "stream_idle_timeout_ms": UNTIL_IT_ANSWERS_MS}}}
    window = context_tokens(model, host)
    if window:
        config["model_context_window"] = window
    return config


def codex_env() -> dict[str, str]:
    return {TOKEN_ENV: token()}


def codex_cli_args(model: str, host: str | None = None, effort: str | None = None) -> list[str]:
    """``codex_config`` as the CLI driver's ``-c key=value`` arguments (a JSON string or number is TOML's)."""
    args: list[str] = []

    def walk(prefix: str, value) -> None:
        if isinstance(value, dict):
            for key, inner in value.items():
                walk(f"{prefix}.{key}" if prefix else key, inner)
        else:
            args.extend(["-c", f"{prefix}={json.dumps(value)}"])

    walk("", codex_config(model, host, effort))
    return args


# Antigravity's runtime is given no Google credential in a local session, whatever the host holds.
ANTIGRAVITY_ENV = {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": "", "GOOGLE_GENAI_USE_VERTEXAI": "",
                   "GOOGLE_GENAI_USE_ENTERPRISE": ""}
# Antigravity compacts a conversation past this share of the window, leaving the rest for the answer.
ANTIGRAVITY_COMPACT_AT = 0.75


def antigravity_source(host: str | None = None) -> str:
    """Where an Antigravity session's requests go, as its error text names it. The SDK's configuration for an
    OpenAI-compatible server (google-antigravity 0.1.24: `LocalOpenAIAgentConfig`, the runtime's `GemmaEndpoint`) has
    a base URL and no key, and its requests carry no credential header (measured, 2026-12-11). A server that asks for
    LOCAL_MODEL_API_KEY therefore refuses them: the error says so, and which agents do send the key."""
    keyed = bool((os.environ.get("LOCAL_MODEL_API_KEY") or "").strip())
    return url(host) + ("; the Antigravity SDK sends a local server no key, so a server that requires LOCAL_MODEL_API_KEY "
                    "refuses its requests: run this tier under claude or codex, which send it" if keyed else "")



# --------------------------------------------------------------------------- the answer a schema asks for

SCHEMA_TEXT = ("\n\n## Your final message\nWhen the work is done, your final message must be ONLY one JSON object "
               "(no prose before or after it, no code fence) that validates against this JSON Schema:\n{schema}")
HAND_IN_TEXT = ("Hand in your result now for the work you did: answer with ONLY one JSON object, no prose and no "
                "code fence, that validates against this JSON Schema:\n{schema}")


def schema_text(schema: dict) -> str:
    return SCHEMA_TEXT.format(schema=json.dumps(schema, ensure_ascii=False))


def hand_in_text(schema: dict) -> str:
    return HAND_IN_TEXT.format(schema=json.dumps(schema, ensure_ascii=False))


def json_answer(text: str, schema: dict | None):
    """The answer a session gave in its last message, when the schema went in the prompt instead of the request: the
    last JSON object in ``text`` that satisfies ``schema``, else None. A schema sent to Ollama as the response's
    format constrains the model's first response too, so it cannot call a tool: the Codex session "reported" at once
    on an untouched tree, and was recorded as a success. Models also put a line of prose before the object."""
    from .structured_output import validates
    decoder = json.JSONDecoder()
    text = str(text or "")
    found = None
    at = text.find("{")
    while at != -1:
        try:
            value, end = decoder.raw_decode(text, at)
        except ValueError:
            at = text.find("{", at + 1)
            continue
        if isinstance(value, dict) and (not schema or validates(value, schema)):
            found = value
        at = text.find("{", end)
    return found


# --------------------------------------------------------------------------- what it costs

@contextlib.contextmanager
def priced(endpoint, model: str | None):
    """Sessions started inside this block count a local ``model`` at nothing (the price table's fallback for a model
    it does not name is a cloud model's rate)."""
    from . import cost
    if not is_local(endpoint) or not model:
        yield
        return
    with cost.using_prices({**cost.RUN_PRICES.get(), model: FREE}):
        yield


def free(result: dict) -> dict:
    """A Claude session's result with no spend. The CLI reports a cost for every model, and for one it does not
    know it is a guess (``costBasis: unknown``), not what anyone paid."""
    for entry in (result.get("model_usage") or {}).values():
        if isinstance(entry, dict):
            entry["costUSD"], entry["basis"] = 0.0, "estimated"
    result["cost_usd"] = 0.0
    result["reported_cost"] = False
    return result
