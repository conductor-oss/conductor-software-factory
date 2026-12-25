"""Which credential each agent backend runs with: a subscription login or an API key (pure).

Every backend CLI accepts both: Claude Code signs in to claude.ai (``claude auth login``) or takes
``ANTHROPIC_API_KEY``; Codex signs in with a ChatGPT account (``codex login``, ``~/.codex/auth.json``)
or takes ``OPENAI_API_KEY``; Antigravity (Google's agent SDK) takes a Gemini API key, Vertex AI Application
Default Credentials or a Vertex express key (``antigravity_auth``). Each CLI prefers the key when its
variable is set, so a worker that inherits a stale key from the operator's shell never reaches the
login: the redis program's Architect sessions failed with ``401 Your API key has been invalidated``
while the host's Codex login was fine (run R092).

One setting per backend decides: ``CLAUDE_AUTH`` / ``CODEX_AUTH`` = ``auto`` (the
default: the login when one exists, else the key), ``login`` (only the login) or ``key`` (only the
key). ``child_environment`` applies the decision to the environment a backend's process gets: in
``login`` mode the key variable is blanked, so the CLI uses its stored login. Nothing here reads or
logs a key's value.
"""

from __future__ import annotations

import json
import os

BACKENDS = ("claude", "codex", "antigravity")
KEY_VARS = {"claude": "ANTHROPIC_API_KEY", "codex": "OPENAI_API_KEY", "antigravity": "GEMINI_API_KEY"}
MODE_VARS = {"claude": "CLAUDE_AUTH", "codex": "CODEX_AUTH", "antigravity": "ANTIGRAVITY_AUTH"}
MODES = ("auto", "login", "key")
LOGIN_HOWTO = {
    "claude": "run `claude auth login` (claude.ai account) on the worker host",
    "codex": "run `codex login` (ChatGPT account) on the worker host",
    "antigravity": "run `gcloud auth application-default login` and set GOOGLE_CLOUD_PROJECT",
}
# Antigravity (Google's agent SDK, which replaced the Gemini CLI) signs in one of three ways, chosen by
# ANTIGRAVITY_AUTH: `key` (a Gemini API key), `adc` (Vertex AI with Application Default Credentials: `gcloud auth
# application-default login`, or a service-account key file in GOOGLE_APPLICATION_CREDENTIALS, plus a project) or
# `express` (Vertex AI express mode: GOOGLE_API_KEY). `auto` takes the key, else ADC, else express.
ANTIGRAVITY_MODES = ("auto", "key", "adc", "express")
ANTIGRAVITY_LOCATION = "us-central1"
KEY_HOWTO = {b: f"set {v} in .env" for b, v in KEY_VARS.items()}


def _home(home: str | None) -> str:
    return os.path.expanduser(home or "~")


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def login_present(agent: str, *, home: str | None = None) -> tuple[bool, str]:
    """Whether the backend's CLI holds a subscription login on this host, and where it was seen.
    Presence only: nothing here proves the login still works."""
    h = _home(home)
    if agent == "claude":
        # macOS keeps the token in the keychain; ~/.claude.json records the signed-in account.
        # Linux keeps it in ~/.claude/.credentials.json.
        if _read_json(os.path.join(h, ".claude.json")).get("oauthAccount"):
            return True, "~/.claude.json (oauthAccount)"
        if os.path.isfile(os.path.join(h, ".claude", ".credentials.json")):
            return True, "~/.claude/.credentials.json"
        return False, ""
    if agent == "codex":
        auth = _read_json(os.path.join(h, ".codex", "auth.json"))
        if auth.get("tokens"):
            return True, "~/.codex/auth.json (ChatGPT login)"
        return False, ""
    if agent == "antigravity":
        found, src = adc_present(home=home)
        return (True, src) if found else (False, "")
    return False, ""


def key_present(agent: str, env: dict | None = None, *, home: str | None = None) -> tuple[bool, str]:
    """Whether an API key is configured for the backend, and where (never its value)."""
    env = os.environ if env is None else env
    var = KEY_VARS.get(agent, "")
    if var and str(env.get(var) or "").strip():
        return True, var
    h = _home(home)
    if agent == "codex" and str(_read_json(os.path.join(h, ".codex", "auth.json")).get("OPENAI_API_KEY") or "").strip():
        return True, "~/.codex/auth.json (OPENAI_API_KEY)"
    if agent == "antigravity" and _dotenv_value(os.path.join(h, ".gemini", ".env"), "GEMINI_API_KEY"):
        return True, "~/.gemini/.env"
    return False, ""


def _dotenv_value(path: str, name: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if "=" in line and line.split("=", 1)[0].strip() == name:
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def adc_present(env: dict | None = None, *, home: str | None = None) -> tuple[bool, str]:
    """Application Default Credentials on this host, and where: a service-account key file named by
    GOOGLE_APPLICATION_CREDENTIALS, or the user credentials `gcloud auth application-default login` writes."""
    env = os.environ if env is None else env
    named = str(env.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if named and os.path.isfile(os.path.expanduser(named)):
        return True, "GOOGLE_APPLICATION_CREDENTIALS (service account)"
    if os.path.isfile(os.path.join(_home(home), ".config", "gcloud", "application_default_credentials.json")):
        return True, "gcloud application-default credentials"
    return False, ""


def google_project(env: dict | None = None, *, home: str | None = None) -> str:
    """The Google Cloud project Vertex AI calls bill to: GOOGLE_CLOUD_PROJECT, else gcloud's configured one."""
    env = os.environ if env is None else env
    named = str(env.get("GOOGLE_CLOUD_PROJECT") or "").strip()
    if named:
        return named
    root = os.path.join(_home(home), ".config", "gcloud")
    active = "default"
    try:
        with open(os.path.join(root, "active_config"), encoding="utf-8") as fh:
            active = fh.read().strip() or "default"
    except OSError:
        pass
    try:
        with open(os.path.join(root, "configurations", f"config_{active}"), encoding="utf-8") as fh:
            section = ""
            for line in fh:
                line = line.strip()
                if line.startswith("["):
                    section = line.strip("[]")
                elif section == "core" and line.split("=", 1)[0].strip() == "project" and "=" in line:
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def antigravity_auth(env: dict | None = None, *, home: str | None = None) -> dict:
    """How Antigravity signs in: ``{"backend", "requested", "mode": key|adc|express|none, "source", "project",
    "location", "detail"}``. Never a key's value."""
    env = os.environ if env is None else env
    req = str(env.get("ANTIGRAVITY_AUTH") or "auto").strip().lower()
    req = req if req in ANTIGRAVITY_MODES else "auto"
    key, key_src = key_present("antigravity", env, home=home)
    adc, adc_src = adc_present(env, home=home)
    project = google_project(env, home=home)
    location = str(env.get("GOOGLE_CLOUD_LOCATION") or "").strip() or ANTIGRAVITY_LOCATION
    express = bool(str(env.get("GOOGLE_API_KEY") or "").strip())
    can = {"key": key, "adc": adc and bool(project), "express": express}
    mode = (req if can.get(req) else "none") if req != "auto" else next((m for m in ("key", "adc", "express") if can[m]), "none")
    source = {"key": key_src, "adc": f"{adc_src}, project {project}, {location}", "express": "GOOGLE_API_KEY"}.get(mode, "")
    if mode != "none":
        detail = ""
    elif req == "adc" and adc and not project:
        detail = "ANTIGRAVITY_AUTH=adc: credentials found but no project: set GOOGLE_CLOUD_PROJECT"
    else:
        want = {"key": "set GEMINI_API_KEY in .env", "adc": LOGIN_HOWTO["antigravity"],
                "express": "set GOOGLE_API_KEY (a Vertex AI express key) in .env"}
        detail = (f"ANTIGRAVITY_AUTH={req} but it is not configured: {want[req]}" if req != "auto" else
                  f"no credential: {want['key']}, or {want['adc']}, or {want['express']}")
    return {"backend": "antigravity", "requested": req, "mode": mode, "login": adc, "key": key, "source": source,
            "project": project if mode == "adc" else "", "location": location if mode == "adc" else "", "detail": detail}


def antigravity_key(env: dict | None = None, *, home: str | None = None) -> str:
    """The key the chosen Antigravity mode signs in with (``GEMINI_API_KEY``, also from ``~/.gemini/.env``, or the
    express ``GOOGLE_API_KEY``); "" for ADC. For the SDK's endpoint only: never logged."""
    env = os.environ if env is None else env
    mode = antigravity_auth(env, home=home)["mode"]
    if mode == "key":
        return str(env.get("GEMINI_API_KEY") or "").strip() or _dotenv_value(
            os.path.join(_home(home), ".gemini", ".env"), "GEMINI_API_KEY")
    if mode == "express":
        return str(env.get("GOOGLE_API_KEY") or "").strip()
    return ""


def requested_mode(agent: str, env: dict | None = None) -> str:
    env = os.environ if env is None else env
    mode = str(env.get(MODE_VARS.get(agent, ""), "") or "auto").strip().lower()
    return mode if mode in MODES else "auto"


def decide(agent: str, env: dict | None = None, *, home: str | None = None) -> dict:
    """The credential the backend runs with: ``{"backend", "requested", "mode": login|key|none,
    "login": bool, "key": bool, "source", "detail"}``. ``auto`` prefers the login. Antigravity has its own modes
    (``antigravity_auth``)."""
    if agent == "antigravity":
        return antigravity_auth(env, home=home)
    login, login_src = login_present(agent, home=home)
    key, key_src = key_present(agent, env, home=home)
    req = requested_mode(agent, env)
    if req == "login":
        mode = "login" if login else "none"
    elif req == "key":
        mode = "key" if key else "none"
    else:
        mode = "login" if login else ("key" if key else "none")
    source = login_src if mode == "login" else (key_src if mode == "key" else "")
    if mode == "none":
        want = {"login": LOGIN_HOWTO.get(agent, ""), "key": KEY_HOWTO.get(agent, "")}
        detail = (f"{MODE_VARS.get(agent)}={req} but no {req} is configured: {want.get(req, '')}" if req != "auto"
                  else f"no login and no key: {LOGIN_HOWTO.get(agent, '')}, or {KEY_HOWTO.get(agent, '')}")
    elif mode == "login" and key:
        detail = f"the login is used; {KEY_VARS[agent]} is withheld from the backend ({MODE_VARS[agent]}=key to use it)"
    elif mode == "key" and login:
        detail = f"the key is used ({MODE_VARS[agent]}=login to use the {login_src})"
    else:
        detail = ""
    return {"backend": agent, "requested": req, "mode": mode, "login": login, "key": key, "source": source,
            "detail": detail}


def sdk_profile(env: dict | None = None, *, home: str | None = None) -> str:
    """The Anthropic SDK's own sign-in on this host, by profile name, or ``""``: the profile the SDK would
    discover by itself (``ANTHROPIC_PROFILE``, else the one ``active_config`` names, else ``default``) when
    its file exists under ``ANTHROPIC_CONFIG_DIR`` or ``~/.config/anthropic``."""
    env = os.environ if env is None else env
    root = str(env.get("ANTHROPIC_CONFIG_DIR") or "") or os.path.join(_home(home), ".config", "anthropic")
    name = str(env.get("ANTHROPIC_PROFILE") or "").strip()
    if not name:
        try:
            with open(os.path.join(root, "active_config"), encoding="utf-8") as fh:
                name = fh.read().strip()
        except OSError:
            name = ""
    name = name or "default"
    return name if os.path.isfile(os.path.join(root, "configs", f"{name}.json")) else ""


NO_CLAUDE_CREDENTIAL = ("The console's Claude features (answering questions, routing messages, titling runs) need "
                        "ANTHROPIC_API_KEY or an Anthropic SDK sign-in. The workers' Claude Code login does not "
                        "cover them.")


class MissingClaudeCredential(RuntimeError):
    """The harness's own Claude calls have no credential the Anthropic SDK can use."""


def claude_credential(env: dict | None = None, *, home: str | None = None) -> dict:
    """Which credential the harness's own Claude calls (``claude_client``) use: ``{"ok", "source", "reason",
    "profile"}``, never a key's value. ``profile`` is the SDK profile the client must name ("" when the SDK picks).
    These calls go through the Anthropic SDK, which cannot use Claude Code's login: on a host with only that login,
    every console question failed with the SDK's ``TypeError: Could not resolve authentication method`` and nothing
    said why (2026-12-06)."""
    env = os.environ if env is None else env
    profile = sdk_profile(env, home=home)
    named = f"Anthropic SDK profile '{profile}'"
    federation = bool(env.get("ANTHROPIC_FEDERATION_RULE_ID") and env.get("ANTHROPIC_ORGANIZATION_ID")
                      and (env.get("ANTHROPIC_IDENTITY_TOKEN") or env.get("ANTHROPIC_IDENTITY_TOKEN_FILE")))
    # First match wins. The first is the harness's rule; the rest are the SDK's own order (anthropic._client).
    sources = (
        # In login mode the key is withheld from Claude, so the client names the sign-in and skips the environment.
        (bool(profile) and decide("claude", env, home=home)["mode"] == "login", named, profile),
        # The SDK reads a key from the environment first, then a bearer token.
        (bool(str(env.get("ANTHROPIC_API_KEY") or "").strip()), "ANTHROPIC_API_KEY", ""),
        (bool(str(env.get("ANTHROPIC_AUTH_TOKEN") or "").strip()), "ANTHROPIC_AUTH_TOKEN", ""),
        # A profile ANTHROPIC_PROFILE names comes before federation; the active profile on disk comes after it.
        (bool(profile) and bool(env.get("ANTHROPIC_PROFILE")), named, ""),
        (federation, "workload identity federation", ""),
        (bool(profile), named, ""),
    )
    found, source, pick = next((s for s in sources if s[0]), (False, "", ""))
    return {"ok": found, "source": source, "reason": "" if found else NO_CLAUDE_CREDENTIAL, "profile": pick}


def claude_client(env: dict | None = None, *, home: str | None = None):
    """The client for the harness's own Claude calls (the console routing a message or answering a
    question), under the same rule as the agents: when the Claude backend runs on a login,
    ``ANTHROPIC_API_KEY`` is withheld. A bare ``anthropic.Anthropic()`` takes the key from the
    environment first, so a key the harness was told not to use (and that the API rejected with
    ``401 invalid x-api-key``) answered every question in the console with an authentication error
    while a working sign-in sat on disk. Naming the profile makes the SDK leave the environment alone.
    With no SDK sign-in, the key is the only credential these calls have and is used. With none at all
    (``claude_credential``), it raises ``MissingClaudeCredential`` saying what to set, before the SDK's own
    ``TypeError``."""
    cred = claude_credential(env, home=home)
    if not cred["ok"]:
        raise MissingClaudeCredential(cred["reason"])
    import anthropic
    return anthropic.Anthropic(profile=cred["profile"]) if cred["profile"] else anthropic.Anthropic()


def overrides(agent: str, env: dict | None = None) -> dict:
    """What to merge onto a backend's environment (the Claude SDK merges rather than replaces). For Antigravity, the
    variables its runtime reads to pick an endpoint, set the way the chosen mode needs them."""
    env = os.environ if env is None else env
    if agent == "antigravity":
        a = antigravity_auth(env)
        if a["mode"] == "adc":
            return {"GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_GENAI_USE_ENTERPRISE": "", "GEMINI_API_KEY": "",
                    "GOOGLE_CLOUD_PROJECT": a["project"], "GOOGLE_CLOUD_LOCATION": a["location"]}
        if a["mode"] == "express":
            return {"GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_GENAI_USE_ENTERPRISE": "", "GEMINI_API_KEY": ""}
        return {"GOOGLE_GENAI_USE_VERTEXAI": "", "GOOGLE_GENAI_USE_ENTERPRISE": ""}
    return {KEY_VARS[agent]: ""} if decide(agent, env)["mode"] == "login" and KEY_VARS.get(agent) else {}


def extra(agent: str, overrides_in: dict | None = None, env: dict | None = None) -> dict:
    """The overrides a backend's process environment is built with: the caller's own plus the key
    blanked in login mode (for ``check_execution.inherited_environment(...)``)."""
    return {**(overrides_in or {}), **overrides(agent, env)}


def ensure_codex_key(env: dict | None = None, *, home: str | None = None, runner=None) -> dict:
    """Codex takes an API key only through its own login store (``codex login --with-api-key``), not
    from the environment: with ``OPENAI_API_KEY`` set and no ``~/.codex/auth.json`` every request went
    out with no credential at all ("Missing bearer or basic authentication in header", run R175).
    In key mode, register the environment's key with the CLI once (idempotent: skipped when the store
    already holds it). The key value is passed on stdin and never logged. Returns what was done."""
    env = os.environ if env is None else env
    d = decide("codex", env, home=home)
    if d["mode"] != "key":
        return {"registered": False, "reason": f"codex runs in {d['mode']} mode"}
    key = str(env.get(KEY_VARS["codex"]) or "").strip()
    if not key:
        return {"registered": False, "reason": "the key is in ~/.codex/auth.json already"}
    stored = str(_read_json(os.path.join(_home(home), ".codex", "auth.json")).get("OPENAI_API_KEY") or "")
    if stored == key:
        return {"registered": False, "reason": "codex already holds this key"}
    if runner is None:
        def runner(argv, stdin_text):  # noqa: E306
            # Through the shared runtime (stdin is closed there): the key reaches the CLI on a pipe
            # from an environment variable of this one child, never as an argument or a log line.
            from common import check_execution
            env = check_execution.inherited_environment({"HARNESS_CODEX_KEY": stdin_text.strip(),
                                                         "HARNESS_CODEX_BIN": argv[0]})
            res = check_execution.execute(
                ["sh", "-c", 'printf "%s\\n" "$HARNESS_CODEX_KEY" | "$HARNESS_CODEX_BIN" login --with-api-key'],
                cwd=_home(home), env=env)
            return res.exit_code, (res.stdout or "") + (res.stderr or "")
    try:
        code, out = runner([os.environ.get("CODEX_BIN", "codex"), "login", "--with-api-key"], key + "\n")
    except OSError as e:
        return {"registered": False, "reason": f"codex login --with-api-key could not run: {e}"}
    if code != 0:
        return {"registered": False, "reason": f"codex login --with-api-key exited {code}: {out.strip()[-200:]}"}
    return {"registered": True, "reason": "OPENAI_API_KEY registered with the codex CLI's login store"}


def report(env: dict | None = None, *, home: str | None = None) -> list[dict]:
    return [decide(b, env, home=home) for b in BACKENDS]


def report_lines(env: dict | None = None, *, home: str | None = None) -> list[str]:
    """One line per backend for a log or a terminal, never a key's value."""
    out = []
    for r in report(env, home=home):
        how = {"login": f"login ({r['source']})", "key": f"API key ({r['source']})", "none": "NOT CONFIGURED",
               "adc": f"Vertex AI, ADC ({r['source']})", "express": f"Vertex AI express key ({r['source']})"}[r["mode"]]
        out.append(f"{r['backend']:11} {how}" + (f" — {r['detail']}" if r["detail"] else ""))
    return out
