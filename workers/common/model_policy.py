"""Declarative model-policy loading and resolution.

Policies are deliberately data-only.  This module is used by workers and the console;
it validates every source before any agent or git operation is started.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from copy import deepcopy
from pathlib import Path
from typing import Any

ROLES = {"design", "plan", "code", "review", "judge", "scribe"}
BACKENDS = {"claude", "codex", "antigravity"}
# Antigravity replaced the Gemini CLI as Google's agent: a policy or profile written for `gemini` runs on Antigravity.
ALIASES = {"gemini": "antigravity"}
_ALLOWED = {"version", "name", "description", "workflows", "repos", "defaultProfile",
            "profiles", "roles", "reviewLoop", "budgets", "prices"}
_ROLE_ALLOWED = {"agent", "model", "tiers", "maxTurns", "maxBudgetUsd", "fallbackTiers", "effort", "endpoint", "host"}
# Where a tier's model is served: unset is the agent's own cloud; "local" is a model server of the operator's own
# (common/local_model.py), the one the tier's `host` names, this machine's when it names none. The agent still names
# the SDK that drives the session.
ENDPOINTS = ("local",)
# Reasoning effort a tier runs at (the SDK's `effort`; Codex takes the same words). The Architect's roles
# run high; an implementer tier starts at medium and the rescue ladder (`modelTier`, one tier per help)
# climbs to a higher effort before it climbs to a stronger model: the planner ran at the CLI default
# and spent 215 of its 317 s thinking (run 8fb0cf98).
EFFORTS = ("low", "medium", "high", "xhigh", "max")


class ModelPolicyError(ValueError):
    pass


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def _merge(base: dict, extra: dict) -> dict:
    out = deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = deepcopy(value)
    return out


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelPolicyError(f"invalid model policy {path}: {exc}") from exc
    validate_policy(data)
    return data


def validate_policy(policy: Any) -> None:
    if not isinstance(policy, dict):
        raise ModelPolicyError("model policy must be a JSON object")
    unknown = set(policy) - _ALLOWED
    if unknown:
        raise ModelPolicyError("policy contains unsupported fields: " + ", ".join(sorted(unknown)))
    if policy.get("version") != 1:
        raise ModelPolicyError("unsupported model policy version; only version 1 is supported")
    profiles = policy.get("profiles", {})
    if not isinstance(profiles, dict):
        raise ModelPolicyError("profiles must be an object")
    for name, profile in profiles.items():
        if not isinstance(profile, dict):
            raise ModelPolicyError(f"profile {name!r} must be an object")
        _validate_roles(profile.get("roles", {}))
    _validate_roles(policy.get("roles", {}))


def _validate_roles(roles: Any) -> None:
    if not isinstance(roles, dict):
        raise ModelPolicyError("roles must be an object")
    for role, cfg in roles.items():
        if role not in ROLES:
            raise ModelPolicyError(f"unsupported role: {role}")
        if not isinstance(cfg, dict) or set(cfg) - _ROLE_ALLOWED:
            raise ModelPolicyError(f"invalid declarative role configuration for {role}")
        for tier in cfg.get("tiers", []):
            if not isinstance(tier, dict) or set(tier) - _ROLE_ALLOWED - {"priceKey"}:
                raise ModelPolicyError(f"invalid tier for {role}")
            _validate_backend(tier.get("agent"), tier.get("model"), tier.get("endpoint"), tier.get("host"))
            _validate_effort(role, tier.get("effort"))
        _validate_backend(cfg.get("agent"), cfg.get("model"), cfg.get("endpoint"), cfg.get("host"))
        _validate_effort(role, cfg.get("effort"))


def _validate_effort(role: str, effort: Any) -> None:
    if effort not in (None, "") and str(effort) not in EFFORTS:
        raise ModelPolicyError(f"invalid effort for {role}: {effort!r} (one of {', '.join(EFFORTS)})")


def _backend_for_model(model: str) -> str | None:
    m = model.lower()
    if m.startswith(("claude-", "claude_")):
        return "claude"
    if m.startswith(("gpt", "o1", "o3", "o4", "codex")):
        return "codex"
    if m.startswith("gemini"):
        return "antigravity"
    return None


def is_local(tier: Any) -> bool:
    return isinstance(tier, dict) and tier.get("endpoint") == "local"


def _validate_backend(agent: Any, model: Any, endpoint: Any = None, host: Any = None) -> None:
    agent = ALIASES.get(str(agent or "").lower(), agent)
    if agent not in (None, "") and str(agent).lower() not in BACKENDS:
        raise ModelPolicyError(f"unsupported backend: {agent}")
    if host not in (None, ""):
        from common import local_model
        if endpoint != "local":
            raise ModelPolicyError(f'"host": {host!r} names a local model server: only a tier with "endpoint": "local" has one')
        if local_model.host_problem(host):
            raise ModelPolicyError(local_model.host_problem(host))
    if endpoint not in (None, ""):
        if endpoint not in ENDPOINTS:   # the exact word: every reader of a tier compares it as written
            raise ModelPolicyError(f"unsupported endpoint: {endpoint!r} (one of {', '.join(ENDPOINTS)}, or none)")
        if not str(model or "").strip():
            raise ModelPolicyError('a tier with "endpoint": "local" names its model: a local server has no default')
        # A local model's id says nothing about the SDK that drives it: `gpt-oss:20b` runs under any of the three.
        return
    inferred = _backend_for_model(str(model or ""))
    if agent and inferred and str(agent).lower() != inferred:
        raise ModelPolicyError(
            f"backend/model mismatch: backend {agent!r} cannot run model {model!r}; "
            f"use backend {inferred!r} or choose a compatible model")


def normalized_models_config(worktree: str, value: str) -> Path:
    raw = str(value or "").strip()
    if not raw or os.path.isabs(raw):
        raise ModelPolicyError("modelsConfig must be a non-empty relative path inside the worktree")
    root = Path(worktree).resolve()
    path = (root / raw).resolve()
    if path != root and root not in path.parents:
        raise ModelPolicyError("modelsConfig escapes the worktree")
    return path


def backend_availability(agent: str) -> str:
    """Presence/CLI probe only; this intentionally never claims authentication works."""
    agent = (agent or "").lower()
    from common import backend_auth
    if agent == "antigravity":  # an SDK, not a CLI: it must be installed, and have a credential to run with
        from common import antigravity
        if not antigravity.sdk_available():
            return "unavailable"
        return "available" if backend_auth.decide(agent)["mode"] != "none" else "unknown"
    if agent in backend_auth.BACKENDS:
        if backend_auth.decide(agent)["mode"] != "none":
            return "available"
        return "available" if shutil.which({"claude": "claude", "codex": "codex"}[agent]) else "unknown"
    return "unavailable"


def local_availability(agent: str) -> str:
    """Whether the agent's SDK is on this worker. A local tier needs no credential of the agent's, and whether the
    server is up and serves the model is asked when the session starts (it can be started or stopped at any time)."""
    agent = (agent or "").lower()
    if agent == "antigravity":
        from common import antigravity
        return "available" if antigravity.sdk_available() else "unavailable"
    if agent == "codex":
        import importlib.util
        return "available" if importlib.util.find_spec("openai_codex") or shutil.which("codex") else "unavailable"
    return "available" if agent == "claude" else "unavailable"


def _names_host(policy: dict) -> bool:
    """Whether a tier of the policy names its local model server's host."""
    role_sets = [policy.get("roles") or {}] + [(profile or {}).get("roles") or {}
                                               for profile in (policy.get("profiles") or {}).values()]
    return any(isinstance(tier, dict) and tier.get("host") not in (None, "")
               for roles in role_sets for cfg in roles.values() for tier in [cfg, *(cfg.get("tiers") or [])])


def _legacy_roles(inputs: dict) -> dict:
    mapping = {"design": "designModel", "plan": "planModel", "code": "codeModel",
               "review": "reviewModel", "judge": "judgeModel", "scribe": "scribeModel"}
    result = {}
    for role, model_key in mapping.items():
        model = str(inputs.get(model_key) or "").strip()
        if model:
            inferred = _backend_for_model(model)
            _validate_backend(inferred, model)
            result[role] = {"agent": inferred, "model": model} if inferred else {"model": model}
    # CLI callers may set one generic model without learning every role-specific
    # field. It deliberately applies to producer roles only; reviewers retain the
    # policy's diversity unless explicitly overridden.
    generic_model = str(inputs.get("model") or "").strip()
    if generic_model:
        generic_agent = _backend_for_model(generic_model)
        _validate_backend(generic_agent, generic_model)
        for role in ("plan", "code"):
            result[role] = {"agent": generic_agent, "model": generic_model}
    return result


def resolve_model_policy(inputs: dict | None = None, *, worktree: str | None = None) -> dict:
    inputs = inputs or {}
    here = Path(__file__).resolve().parents[1]
    bundled_path = here / "defaults" / "models.defaults.json"
    bundled = _read(bundled_path)
    merged = bundled
    sources = [{"source": "bundled", "path": str(bundled_path), "sha256": canonical_hash(bundled)}]
    if worktree:
        repo_path = Path(worktree).resolve() / ".conductor-code" / "models.json"
        config_value = inputs.get("modelsConfig")
        if config_value:
            repo_path = normalized_models_config(str(worktree), str(config_value))
        if repo_path.exists():
            policy = _read(repo_path)
            if _names_host(policy):
                # A file in the repository is written by whoever writes the repository (an agent, a pull request's
                # author). It may choose among the models the operator's servers have; it may not say where a run's
                # prompts, code and the local server's key are sent.
                raise ModelPolicyError(f"{repo_path} names a local model server's host: a repository's policy may not "
                                       f"say where a run's requests are sent. Set the host in Settings → Models.")
            merged = _merge(merged, policy)
            sources.append({"source": "repository", "path": str(repo_path), "sha256": canonical_hash(policy)})
    inline = inputs.get("modelPolicy")
    if inline:
        if isinstance(inline, str):
            try: inline = json.loads(inline)
            except json.JSONDecodeError as exc: raise ModelPolicyError(f"invalid inline modelPolicy: {exc}") from exc
        validate_policy(inline)
        requested_hash = str(inputs.get("modelPolicySha256") or "").strip()
        actual_hash = canonical_hash(inline)
        if requested_hash and requested_hash != actual_hash:
            raise ModelPolicyError("modelPolicySha256 does not match the supplied modelPolicy")
        merged = _merge(merged, inline)
        sources.append({"source": str(inputs.get("modelPolicySource") or "inline"), "sha256": actual_hash})
    selected = str(inputs.get("modelProfile") or merged.get("defaultProfile") or "standard")
    if selected not in merged.get("profiles", {}):
        raise ModelPolicyError(f"unknown model profile {selected!r}")
    resolved = _merge({"roles": merged.get("roles", {}), "reviewLoop": merged.get("reviewLoop", {}),
                       "prices": merged.get("prices", {})}, merged["profiles"][selected])
    resolved["roles"] = _merge(resolved.get("roles", {}), _legacy_roles(inputs))
    overrides = inputs.get("modelOverrides") or {}
    if isinstance(overrides, str):
        try: overrides = json.loads(overrides)
        except json.JSONDecodeError as exc: raise ModelPolicyError(f"invalid modelOverrides: {exc}") from exc
    _validate_roles(overrides)
    resolved["roles"] = _merge(resolved["roles"], overrides)
    global_turns = inputs.get("maxTurns")
    global_budget = inputs.get("maxBudgetUsd")
    roles = {}
    warnings = []
    for role in sorted(ROLES):
        cfg = deepcopy(resolved["roles"].get(role, {}))
        tiers = cfg.pop("tiers", None) or [cfg]
        normal = []
        for tier in tiers:
            tier = deepcopy(tier)
            agent = str(tier.get("agent") or "claude").lower()
            if agent in ALIASES:
                warnings.append(f"{role}: agent {agent!r} is now {ALIASES[agent]!r} (Antigravity replaced the Gemini CLI)")
                agent = ALIASES[agent]
            model = str(tier.get("model") or "")
            _validate_backend(agent, model, tier.get("endpoint"), tier.get("host"))
            if global_turns not in (None, ""):
                tier["maxTurns"] = min(int(global_turns), int(tier.get("maxTurns") or global_turns))
            if global_budget not in (None, ""):
                tier["maxBudgetUsd"] = min(float(global_budget), float(tier.get("maxBudgetUsd") or global_budget))
            tier["agent"], tier["model"] = agent, model
            tier["priceKey"] = tier.get("priceKey") or ("codex:default" if agent == "codex" and not model else model)
            tier["availability"] = local_availability(agent) if is_local(tier) else backend_availability(agent)
            normal.append(tier)
        # Never for a local tier: a role the profile runs locally gains no cloud model the profile did not list.
        if (role in {"review", "judge"} and normal and normal[0]["agent"] == "codex" and not is_local(normal[0])
                and normal[0]["availability"] != "available"):
            if not cfg.get("fallbackTiers"):
                warnings.append(f"{role}: Codex availability is {normal[0]['availability']}; falling back to Opus reduces reviewer diversity")
                normal.append({"agent": "claude", "model": "claude-opus-4-8", "priceKey": "claude-opus-4-8", "availability": backend_availability("claude"), "fallback": True})
        roles[role] = {"tiers": normal}
    return {"version": 1, "profile": selected, "roles": roles, "reviewLoop": resolved.get("reviewLoop", {}),
            "prices": resolved.get("prices", {}), "sources": sources, "warnings": warnings,
            "canonicalSha256": canonical_hash({"profile": selected, "roles": roles, "reviewLoop": resolved.get("reviewLoop", {})})}


def select_role_tier(inputs: dict, *, role: str, worktree: str | None = None) -> tuple[dict, dict]:
    """Return one validated effective tier and its complete resolution.

    A workflow normally supplies ``modelResolution`` from the preflight task.  Directly
    started internal workflows may omit it; resolving here keeps the worker fail-closed.
    A task-local nonblank ``model`` is a compatibility override for this one role;
    its backend is inferred from the model.  Backend selection otherwise belongs
    exclusively to the selected policy tier.
    """
    if role not in ROLES:
        raise ModelPolicyError(f"unsupported model role: {role}")
    resolution = inputs.get("modelResolution")
    # The workflow preflight may run before a remote repository has been cloned.
    # Once a coding task owns its worktree, resolve again when that checkout carries
    # a repository policy (or an explicit modelsConfig).  This preserves the
    # immutable inline snapshot while allowing the checked-out revision's policy to
    # participate in the documented precedence chain.
    repository_policy = False
    if worktree:
        try:
            root = Path(worktree).resolve()
            repository_policy = bool(inputs.get("modelsConfig")) or (root / ".conductor-code" / "models.json").is_file()
        except OSError:
            repository_policy = bool(inputs.get("modelsConfig"))
    if (not isinstance(resolution, dict) or not isinstance(resolution.get("roles"), dict)
            or repository_policy):
        resolution = resolve_model_policy(inputs, worktree=worktree)
    tiers = ((resolution.get("roles", {}).get(role) or {}).get("tiers") or [])
    if not tiers or not isinstance(tiers[0], dict):
        raise ModelPolicyError(f"model resolution has no tier for role {role!r}")
    # ``modelTier`` escalates within the role's ordered tiers (0 = the first): a teammate brought in to
    # help a stuck item runs a stronger tier than the agents that got stuck. Clamped to the last tier.
    # ``modelTierOrigin`` is the value of ``modelTier`` that means the first tier: a planner inside a
    # DO_WHILE passes the loop's iteration (1 on the first plan), so a replan runs one rung higher.
    try:
        origin = int(inputs.get("modelTierOrigin") or 0)
        index = min(max(int(inputs.get("modelTier") or 0) - origin, 0), len(tiers) - 1)
    except (TypeError, ValueError):
        index = 0
    while index > 0 and not isinstance(tiers[index], dict):
        index -= 1
    tier = deepcopy(tiers[index])
    model = str(inputs.get("model") or tier.get("model") or "").strip()
    agent = str(tier.get("agent") or "").strip().lower()
    if inputs.get("model") not in (None, ""):
        if is_local(tier) and model != str(tier.get("model") or "").strip():
            # A task's own model is a provider's, as it always was (the supervisor's setting, a pull-request
            # review's `model`): the endpoint says where the TIER's model is served, and a provider's model is never
            # asked of the local server. A local model is chosen by a profile's tier, nowhere else.
            tier.pop("endpoint", None)
            tier.pop("host", None)
            tier["availability"] = backend_availability(_backend_for_model(model) or agent)
        if not is_local(tier):
            agent = _backend_for_model(model) or agent
    _validate_backend(agent, model, tier.get("endpoint"), tier.get("host"))
    if not agent:
        raise ModelPolicyError(f"model resolution has no backend for role {role!r}")
    tier["agent"], tier["model"] = agent, model
    for field, caster in (("maxTurns", int), ("maxBudgetUsd", float)):
        explicit = inputs.get(field)
        policy_limit = tier.get(field)
        if explicit not in (None, "") and policy_limit not in (None, ""):
            tier[field] = min(caster(explicit), caster(policy_limit))
        elif explicit not in (None, ""):
            tier[field] = caster(explicit)
    return tier, resolution
