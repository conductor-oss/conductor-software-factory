"""Each backend runs with a subscription login or an API key, as CLAUDE_AUTH / CODEX_AUTH decide (a login is
preferred, and in login mode the key is withheld from the backend's process); Antigravity with a Gemini API key,
Vertex AI Application Default Credentials or a Vertex express key, as ANTIGRAVITY_AUTH decides."""
import json
import os
import secrets

import common  # noqa: F401 -- sys.path shim
from common import backend_auth as ba


def _home(tmp_path, *, claude=False, codex_login=False, codex_key=False, gemini_env_key=False, adc=False):
    h = tmp_path / "home"
    h.mkdir(parents=True, exist_ok=True)
    if claude:
        (h / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "x@y"}}))
    if codex_login or codex_key:
        (h / ".codex").mkdir(exist_ok=True)
        (h / ".codex" / "auth.json").write_text(json.dumps(
            {**({"tokens": {"access_token": "t"}} if codex_login else {}), **({"OPENAI_API_KEY": secrets.token_hex(24)} if codex_key else {})}))
    if adc:
        (h / ".config" / "gcloud").mkdir(parents=True, exist_ok=True)
        (h / ".config" / "gcloud" / "application_default_credentials.json").write_text("{}")
    if gemini_env_key:
        (h / ".gemini").mkdir(exist_ok=True)
        (h / ".gemini" / ".env").write_text("GEMINI_API_KEY=abc\n")
    return str(h)


def test_auto_prefers_the_login_and_withholds_the_key(tmp_path):
    home = _home(tmp_path, claude=True, codex_login=True)
    env = {"ANTHROPIC_API_KEY": secrets.token_hex(24), "OPENAI_API_KEY": secrets.token_hex(24)}
    for b in ("claude", "codex"):
        d = ba.decide(b, env, home=home)
        assert d["mode"] == "login" and d["login"] and d["key"] and "withheld" in d["detail"], b
    assert ba.decide("claude", env, home=home)["source"] == "~/.claude.json (oauthAccount)"
    assert ba.decide("codex", env, home=home)["source"] == "~/.codex/auth.json (ChatGPT login)"


def test_key_is_used_when_no_login_exists_or_when_asked(tmp_path):
    home = _home(tmp_path, codex_key=True, gemini_env_key=True)
    env = {"ANTHROPIC_API_KEY": secrets.token_hex(24)}
    assert ba.decide("claude", env, home=home) | {} == {**ba.decide("claude", env, home=home)}
    assert ba.decide("claude", env, home=home)["mode"] == "key" and ba.decide("claude", env, home=home)["source"] == "ANTHROPIC_API_KEY"
    assert ba.decide("codex", env, home=home)["mode"] == "key" and "auth.json" in ba.decide("codex", env, home=home)["source"]
    assert ba.decide("antigravity", env, home=home)["mode"] == "key" and ba.decide("antigravity", env, home=home)["source"] == "~/.gemini/.env"
    assert ba.antigravity_key(env, home=home) == "abc"  # for the SDK's endpoint only
    # Asked for the key while a login exists: the key, and the detail says how to switch.
    home2 = _home(tmp_path / "b", claude=True)
    d = ba.decide("claude", {"ANTHROPIC_API_KEY": secrets.token_hex(24), "CLAUDE_AUTH": "key"}, home=home2)
    assert d["mode"] == "key" and "CLAUDE_AUTH=login" in d["detail"]


def test_nothing_configured_or_a_mode_without_its_credential_is_named(tmp_path):
    home = _home(tmp_path)
    d = ba.decide("codex", {}, home=home)
    assert d["mode"] == "none" and "codex login" in d["detail"] and "OPENAI_API_KEY" in d["detail"]
    d = ba.decide("claude", {"ANTHROPIC_API_KEY": secrets.token_hex(24), "CLAUDE_AUTH": "login"}, home=home)
    assert d["mode"] == "none" and "CLAUDE_AUTH=login but no login" in d["detail"]
    d = ba.decide("antigravity", {}, home=home)
    assert d["mode"] == "none" and "GEMINI_API_KEY" in d["detail"] and "gcloud auth application-default login" in d["detail"]


def test_report_never_shows_a_key_value(tmp_path):
    home = _home(tmp_path, claude=True)
    lines = ba.report_lines({"ANTHROPIC_API_KEY": "sk-secret-value", "OPENAI_API_KEY": "sk-other"}, home=home)
    text = "\n".join(lines)
    assert "sk-secret-value" not in text and "sk-other" not in text
    assert lines[0].startswith("claude      login") and "withheld" in lines[0]
    assert lines[1].startswith("codex       API key (OPENAI_API_KEY)") and lines[2].startswith("antigravity NOT CONFIGURED")


def test_drivers_pass_the_decided_environment():
    src = os.path.join(os.path.dirname(__file__), "..", "common")
    codex = open(os.path.join(src, "codex.py")).read()
    antigravity = open(os.path.join(src, "antigravity.py")).read()
    agent = open(os.path.join(src, "coding_agent.py")).read()
    assert codex.count('backend_auth.extra("codex", extra_env)') == 2  # the SDK client and the CLI fallback
    assert 'backend_auth.extra("antigravity")' in antigravity
    assert ba.extra("codex", {"GOCACHE": "/c"}, {"OPENAI_API_KEY": secrets.token_hex(24), "CODEX_AUTH": "key"}) == {"GOCACHE": "/c"}
    assert 'backend_auth.overrides("claude")' in agent


def test_codex_key_is_registered_with_the_cli_store_once(tmp_path, monkeypatch):
    """Codex ignores OPENAI_API_KEY in the environment and sent requests with no credential at all
    (run 9b8d3b39): in key mode the key is handed to `codex login --with-api-key` on stdin, once."""
    home = _home(tmp_path)
    calls = []

    def runner(argv, stdin_text):
        calls.append((argv[-2:], stdin_text.strip()))
        (tmp_path / "home" / ".codex").mkdir(exist_ok=True)
        (tmp_path / "home" / ".codex" / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": stdin_text.strip()}))
        return 0, ""

    key = secrets.token_hex(24)
    env = {"OPENAI_API_KEY": key}
    out = ba.ensure_codex_key(env, home=home, runner=runner)
    assert out["registered"] is True and calls == [(["login", "--with-api-key"], key)]
    assert ba.ensure_codex_key(env, home=home, runner=runner)["registered"] is False  # idempotent
    assert len(calls) == 1
    # Login mode never touches the store; a failing login is reported, never raised.
    home2 = _home(tmp_path / "b", codex_login=True)
    assert ba.ensure_codex_key({"OPENAI_API_KEY": secrets.token_hex(24)}, home=home2, runner=runner)["registered"] is False
    assert "exited 3" in ba.ensure_codex_key({"OPENAI_API_KEY": secrets.token_hex(24)}, home=home, runner=lambda a, s: (3, "boom"))["reason"]
    assert key not in json.dumps(ba.report(env, home=home))


def _sdk_sign_in(home, name="default", *, active=""):
    root = os.path.join(home, ".config", "anthropic")
    os.makedirs(os.path.join(root, "configs"), exist_ok=True)
    with open(os.path.join(root, "configs", f"{name}.json"), "w") as fh:
        fh.write("{}")
    if active:
        with open(os.path.join(root, "active_config"), "w") as fh:
            fh.write(active + "\n")


def test_the_harness_own_claude_calls_withhold_the_key_like_the_agents_do(tmp_path, monkeypatch):
    """A bare client takes ``ANTHROPIC_API_KEY`` first. With a login the harness withholds that key, so the
    console's calls name the SDK's sign-in instead (a rejected key in the shell answered every console
    question with ``401 invalid x-api-key`` while that sign-in worked)."""
    import anthropic
    made = []
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: made.append(kw) or object())
    env = {"ANTHROPIC_API_KEY": secrets.token_hex(24)}

    home = _home(tmp_path, claude=True)
    assert ba.sdk_profile(env, home=home) == ""
    ba.claude_client(env, home=home)                       # no SDK sign-in: the key is all there is
    _sdk_sign_in(home)
    ba.claude_client(env, home=home)                       # login + sign-in: the key is withheld
    _sdk_sign_in(home, "work", active="work")
    ba.claude_client(env, home=home)                       # the sign-in the SDK itself would pick
    ba.claude_client({**env, "CLAUDE_AUTH": "key"}, home=home)   # asked for the key: the key
    assert made == [{}, {"profile": "default"}, {"profile": "work"}, {}]
    assert ba.sdk_profile({"ANTHROPIC_PROFILE": "gone"}, home=home) == ""
    assert ba.sdk_profile({"ANTHROPIC_CONFIG_DIR": str(tmp_path / "elsewhere")}, home=home) == ""



def test_antigravity_signs_in_with_a_key_adc_or_an_express_key_and_its_runtime_gets_the_matching_environment(tmp_path):
    """Antigravity replaced the Gemini CLI: a Gemini API key, Vertex AI Application Default Credentials (gcloud or a
    service account) with a project, or a Vertex express key."""
    home = _home(tmp_path, adc=True)
    # ADC with a project: Vertex AI, the key withheld from the runtime.
    env = {"GOOGLE_CLOUD_PROJECT": "proj-1"}
    d = ba.antigravity_auth(env, home=home)
    assert d["mode"] == "adc" and d["project"] == "proj-1" and d["location"] == "us-central1"
    assert "gcloud application-default credentials" in d["source"]
    # A key wins in auto mode; ANTIGRAVITY_AUTH=adc picks ADC over it.
    assert ba.antigravity_auth({**env, "GEMINI_API_KEY": "k"}, home=home)["mode"] == "key"
    assert ba.antigravity_auth({**env, "GEMINI_API_KEY": "k", "ANTIGRAVITY_AUTH": "adc"}, home=home)["mode"] == "adc"
    # ADC without a project is named, not half-used.
    d = ba.antigravity_auth({"ANTIGRAVITY_AUTH": "adc"}, home=home)
    assert d["mode"] == "none" and "GOOGLE_CLOUD_PROJECT" in d["detail"]
    # A service-account key file counts as ADC.
    sa = tmp_path / "sa.json"
    sa.write_text("{}")
    d = ba.antigravity_auth({"GOOGLE_APPLICATION_CREDENTIALS": str(sa), "GOOGLE_CLOUD_PROJECT": "p"}, home=_home(tmp_path / "n"))
    assert d["mode"] == "adc" and "service account" in d["source"]
    # Express mode: a Vertex express key.
    d = ba.antigravity_auth({"GOOGLE_API_KEY": "x", "ANTIGRAVITY_AUTH": "express"}, home=_home(tmp_path / "e"))
    assert d["mode"] == "express" and ba.antigravity_key({"GOOGLE_API_KEY": "x", "ANTIGRAVITY_AUTH": "express"}, home=_home(tmp_path / "e")) == "x"


def test_antigravity_runtime_environment_follows_the_mode(tmp_path, monkeypatch):
    home = _home(tmp_path, adc=True)
    monkeypatch.setenv("HOME", home)
    monkeypatch.setattr(ba, "_home", lambda h=None: home)
    adc = ba.overrides("antigravity", {"GOOGLE_CLOUD_PROJECT": "proj-1", "ANTIGRAVITY_AUTH": "adc"})
    assert adc["GOOGLE_GENAI_USE_VERTEXAI"] == "true" and adc["GEMINI_API_KEY"] == "" and adc["GOOGLE_CLOUD_PROJECT"] == "proj-1"
    key = ba.overrides("antigravity", {"GEMINI_API_KEY": "k"})
    assert key["GOOGLE_GENAI_USE_VERTEXAI"] == ""  # a shell's Vertex switch never redirects a key-mode session


def test_the_console_claude_credential_is_a_key_or_an_sdk_sign_in_and_never_the_claude_code_login(tmp_path):
    """The console's own Claude calls (ask, message routing, run titles) go through the Anthropic SDK, which
    cannot use Claude Code's login. With neither a key nor an SDK sign-in, asking a question answered with the
    SDK's ``TypeError: Could not resolve authentication method``; the check says so before any call is made."""
    home = _home(tmp_path, claude=True)                    # the workers' Claude Code login only
    none = ba.claude_credential({}, home=home)
    assert not none["ok"] and none["source"] == ""
    assert "ANTHROPIC_API_KEY" in none["reason"] and "Claude Code login" in none["reason"]

    key = ba.claude_credential({"ANTHROPIC_API_KEY": secrets.token_hex(24)}, home=home)
    assert key == {"ok": True, "source": "ANTHROPIC_API_KEY", "reason": "", "profile": ""}
    assert ba.claude_credential({"ANTHROPIC_AUTH_TOKEN": "tok"}, home=home)["source"] == "ANTHROPIC_AUTH_TOKEN"
    assert ba.claude_credential({"ANTHROPIC_API_KEY": "  "}, home=home)["ok"] is False

    _sdk_sign_in(home, "work", active="work")
    assert ba.claude_credential({}, home=home) == {"ok": True, "source": "Anthropic SDK profile 'work'", "reason": "",
                                                   "profile": "work"}
    # With the Claude login, the key is withheld and the sign-in is what the calls use (``claude_client``).
    assert ba.claude_credential({"ANTHROPIC_API_KEY": secrets.token_hex(24)}, home=home)["source"] == "Anthropic SDK profile 'work'"


def test_the_console_claude_client_names_the_missing_credential_instead_of_the_sdks_type_error(tmp_path):
    import pytest
    with pytest.raises(ba.MissingClaudeCredential, match="ANTHROPIC_API_KEY or an Anthropic SDK sign-in"):
        ba.claude_client({}, home=_home(tmp_path, claude=True))


def test_the_console_credential_names_federation_before_the_active_profile_like_the_sdk(tmp_path):
    home = _home(tmp_path)
    _sdk_sign_in(home, "work", active="work")
    fed = {"ANTHROPIC_FEDERATION_RULE_ID": "r", "ANTHROPIC_ORGANIZATION_ID": "o", "ANTHROPIC_IDENTITY_TOKEN": "t"}
    assert ba.claude_credential(fed, home=home)["source"] == "workload identity federation"
    assert ba.claude_credential({**fed, "ANTHROPIC_PROFILE": "work"}, home=home)["source"] == "Anthropic SDK profile 'work'"
