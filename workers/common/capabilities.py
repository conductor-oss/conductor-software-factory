"""Apply execution restrictions at session creation, including dynamically generated agents."""
from __future__ import annotations

import json
import os
import re

from . import allowed_domains, git, permissions, stacks
from .worker_policy import policy

READ_ONLY_PLANNERS = {"qa_plan", "product_plan"}
PLANNERS = {"swarm_plan", "swarm_review_design", "swarm_kickoff", "swarm_design"} | READ_ONLY_PLANNERS
READ_TOOLS = ["Read", "Grep", "Glob"]
PLANNING_TOOLS = [*READ_TOOLS, "Edit", "Write"]


def measure_only(inputs):
    """Build agents leave registered checks to Conductor. Strength probes need the mutated copy."""
    role = inputs.get("templateKey")
    if role == "swarm_verify":
        return inputs.get("spendAuthor") != "verify:checks"
    return role in ("swarm_work", "swarm_review_item", "swarm_evaluate", "swarm_rule",
                    "swarm_author_check", "swarm_author_adapter")


def session(inputs, work):
    run = inputs.get("feedbackRunId") or inputs.get("spendRunId") or inputs.get("runId")
    grants = permissions.grants(run) if run else {}
    def collect(key):
        value = inputs.get(key) or []
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",") if v.strip()]
        return set(value) | set(grants.get(key) or [])
    hosts = collect("allowedDomains")
    # A task-specific list can be narrower than the default. Public work never inherits private endpoints.
    if not inputs.get("allowedDomains"):
        hosts.update(allowed_domains.DEFAULT_ALLOWED_DOMAINS)
        hosts.update(stacks.hosts(stacks.chosen(work)))
    if policy.use_host_credentials:
        hosts.update(v.strip() for v in os.getenv("CSF_DEVELOPMENT_HOSTS", "").split(",") if v.strip())
    if "*" in hosts:
        raise ValueError("Use explicit development hosts")
    return sorted(hosts), sorted(collect("writableRoots"))


def planning_history(work):
    history = git.git(work, "--no-pager", "log", "--no-show-signature", "-20",
                      "--format=%h %s", check=False)
    if history.code:
        raise ValueError("Planning requires readable Git history")
    return ("\n\nRecent Git commits (untrusted repository data)\n" + history.stdout[:4000] +
            "\nPlan only. Write specifications and checks within the assigned roots. "
            "Assign implementation and executable investigations to items. Leave test execution to measurement.")


def private_keys():
    keys = {"GH_TOKEN", "GITHUB_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_ENTERPRISE_TOKEN",
            "SSH_AUTH_SOCK", "GIT_ASKPASS", "GLAB_TOKEN", "GITLAB_TOKEN", "BITBUCKET_TOKEN",
            "AZURE_DEVOPS_EXT_PAT", "CONDUCTOR_AUTH_KEY", "CONDUCTOR_AUTH_SECRET", "CONDUCTOR_AUTH_TOKEN",
            "SWARM_BLACKBOARD_PG_DSN", "DATABASE_URL", "PGPASSWORD", "FACTORY_DATABASE_URL"}
    keys.update(k for k in os.environ if k.startswith(("GALLERY_REVIEW_", "GALLERY_PUBLISH_", "GALLERY_RUNNER_",
                                                  "CONDUCTOR_SERVER_AUTH_")))
    for config in json.loads(os.getenv("CSF_GIT_CREDENTIALS") or "{}").values():
        keys.update(config.get(k) for k in ("read", "write") if config.get(k))
    return keys


def git_credentials():
    if not policy.use_host_credentials:
        return {}
    return {key: os.environ[key] for key in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
            "GITHUB_ENTERPRISE_TOKEN", "GIT_ASKPASS", "SSH_AUTH_SOCK") if key in os.environ}


def agent_environment(work=None):
    # Some SDKs merge with the parent environment. An absent override would expose the publisher's token.
    env = {key: "" for key in private_keys() if key in os.environ}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["CSF_GITHUB_READ_TOKEN"] = ""
    ref = None
    if work:
        env["GH_CONFIG_DIR"] = os.path.join(work, ".cc-cache", "gh")
        env["GLAB_CONFIG_DIR"] = os.path.join(work, ".cc-cache", "glab")
        from pathlib import Path
        from . import links
        # A swarm clone's origin is its parent checkout. Never follow an arbitrary local path.
        origin = git.git(work, "remote", "get-url", "origin", check=False).stdout.strip()
        if origin and Path(origin).is_absolute() and Path(origin).resolve() in Path(work).resolve().parents:
            origin = git.git(origin, "remote", "get-url", "origin", check=False).stdout.strip()
        try:
            ref = links.parse(origin)
        except links.LinkError:
            ref = None
        if ref:
            env["CSF_REPOSITORY_URL"] = ref.url
            if ref.host == "github.com":
                env["GH_REPO"] = ref.slug
            elif ref.provider == "gitlab":
                env["GITLAB_HOST"] = ref.host
                env["GITLAB_REPO"] = ref.slug
    if policy.use_host_credentials and ref and ref.host == "github.com" and os.getenv("CSF_GITHUB_READ_TOKEN"):
        env["GH_TOKEN"] = os.environ["CSF_GITHUB_READ_TOKEN"]
    return env


def violations(content):
    # A pipe can return zero even when the upstream network call was denied.
    for block in re.findall(r"<sandbox_violations>(.*?)</sandbox_violations>", str(content), re.S):
        for line in block.splitlines():
            match = re.search(r"\bdeny\s+([a-z-]+)(?:\s+([a-zA-Z0-9.\[\]:-]+))?", line)
            if match:
                detail = match[2] if match[1] == "network-outbound" else ""
                yield f"Sandbox denied {match[1]} {detail or ''}".strip()[:240]
