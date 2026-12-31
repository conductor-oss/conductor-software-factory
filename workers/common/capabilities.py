"""Apply execution restrictions at session creation, including dynamically generated agents."""
from __future__ import annotations

import json
import os
import re
import threading

from . import allowed_domains, git, permissions, stacks
from .worker_policy import policy

READ_ONLY_PLANNERS = {"qa_plan", "product_plan", "swarm_coder_assess", "swarm_coder_plan", "swarm_coder_components", "swarm_coder_component_list", "swarm_coder_component", "swarm_coder_section", "swarm_coder_replan"}
PLANNERS = {"swarm_plan", "swarm_review_design", "swarm_kickoff", "swarm_design"} | READ_ONLY_PLANNERS
READ_TOOLS = ["Read", "Grep", "Glob"]
PLANNING_TOOLS = [*READ_TOOLS, "Edit", "Write"]


def measure_only(inputs):
    """Build agents leave registered checks to Conductor. Strength probes need the mutated copy."""
    role = inputs.get("templateKey")
    if role == "swarm_verify":
        return inputs.get("spendAuthor") != "verify:checks"
    return role in ("swarm_work", "swarm_coder_work", "swarm_coder_implement", "swarm_coder_recovery", "swarm_review_item", "swarm_evaluate", "swarm_rule",
                    "swarm_author_check", "swarm_author_adapter")


def session(inputs, work):
    run = inputs.get("feedbackRunId") or inputs.get("spendRunId") or inputs.get("runId")
    grants = permissions.grants(run, include_denied=True) if run else {}
    def collect(key):
        value = inputs.get(key) or []
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",") if v.strip()]
        return set(value) | set(grants.get(key) or [])
    hosts = collect("allowedDomains")
    # A task-specific list can be narrower than the default. Public work never inherits private endpoints.
    if inputs.get("allowedDomains") == []:
        return [], sorted(collect("writableRoots"))
    if not inputs.get("allowedDomains"):
        hosts.update(allowed_domains.DEFAULT_ALLOWED_DOMAINS)
        hosts.update(stacks.hosts(stacks.chosen(work) + stacks.detect(work)))
    if policy.use_host_credentials:
        hosts.update(v.strip() for v in os.getenv("CSF_DEVELOPMENT_HOSTS", "").split(",") if v.strip())
        # Apply the same rules even when a workflow already expanded the stack
        # defaults into its task inputs. A decision made on this run still stands.
        for (kind, target), rule in permissions.factory_rules().items():
            if kind != "network":
                continue
            if rule["decision"] == "grant":
                if not inputs.get("allowedDomains"):
                    hosts.add(target)
            elif target not in grants.get("allowedDomains", []):
                hosts = {h for h in hosts if h.lower().rstrip(".") != target}
    excluded = set(grants.get("deniedDomains", []))
    if run:
        excluded.update(r["target"] for r in permissions.pending(run) if r["kind"] == "network")
    hosts = {h for h in hosts if h.lower().rstrip(".") not in excluded}
    if "*" in hosts:
        raise ValueError("Use explicit development hosts")
    return sorted(hosts), sorted(collect("writableRoots"))


def network_approval_required(run, host):
    """A factory Ask rule can remove even a default host from a session."""
    rule = permissions.factory_rules().get(("network", host), {})
    return rule.get("decision") == "ask" or any(
        req["kind"] == "network" and req["target"] == host for req in permissions.pending(run))


def network_decision(run, work, host, *, repo="", why, by):
    """Serialize first use across parallel workstreams, without locking while a person decides."""
    from .execution import record
    if not run or not permissions.configurable("network", host):
        return "deny"
    key = permissions.request_id("network", host)
    with record(run, ["network", key]):
        decision = permissions.decisions(run).get(key)
        if not decision and key not in permissions.requests(run):
            permissions.submit(run, 0, [dict(kind="network", target=host, why=why)],
                               workdir=work, repo_key=repo or os.path.realpath(work), by=by)
            decision = permissions.decisions(run).get(key)
    return (decision or {}).get("decision")


class RepositoryPermission(PermissionError):
    def __init__(self, host, pending):
        self.host = host
        self.pending = pending
        reason = "Waiting for network permission" if pending else "Network permission denied"
        super().__init__(f"{reason} for {host}")


def require_repositories(run, work, *, commands=(), hosts=None, repo=""):
    """Use the same exact-host decisions as coding sessions before resolving dependencies."""
    required = stacks.repository_hosts(work, commands) if hosts is None else set(hosts)
    if not required:
        return
    allowed, _ = session({"runId": run}, work)
    pending = []
    for host in sorted(required.difference(allowed)):
        decision = network_decision(run, work, host, repo=repo, by="harness",
                                    why="Resolve build dependencies from this repository.")
        if not decision:
            pending.append(host)
        elif decision != "grant":
            raise RepositoryPermission(host, pending=False)
    if pending:
        raise RepositoryPermission(pending[0], pending=True)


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


def denied_host(denial):
    # Only a concrete DNS name from an outbound sandbox event is requestable.
    match = re.fullmatch(r"Sandbox denied network-outbound ([a-zA-Z0-9.-]+)(?::[0-9]+)?", denial)
    if match:
        host = match[1].lower().rstrip(".")
        if len(host) <= 253 and "." in host and host.split(".")[-1].isalpha() and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split(".")):
            return host


async def request_network(run, work, host, on_turn, ended):
    import asyncio
    rid = permissions.request_id("network", host)
    initial = await asyncio.to_thread(network_decision, run, work, host,
                                      why="The agent needs access to this host.", by="agent:sandbox")
    if initial:
        return initial == "grant"
    while True:
        decision = (await asyncio.to_thread(permissions.decisions, run)).get(rid)
        if decision:
            return decision["decision"] == "grant"
        if ended and await asyncio.to_thread(ended):
            return False
        if on_turn:
            on_turn({"status": "IN_PROGRESS", "progress": f"Waiting for network permission to {host}"})
        await asyncio.sleep(2)


class Readiness:
    """Bind a session's requests to its worker-owned run. A grant alone cannot start a service."""

    def __init__(self, run, work, marker):
        self.run, self.work, self.marker = run, os.path.realpath(work), marker
        self.closed = threading.Event()
        self.denied = ""
        self.missing = set()
        self.lock = threading.Lock()

    @property
    def blocked(self):
        with self.lock:
            return self.denied or (f"{', '.join(sorted(self.missing))}: still unavailable on worker"
                                   if self.missing else "")

    def finish(self, result, inputs):
        """Keep a denial binding. Recheck failed tool lookups independently of unrelated requests."""
        from . import tools
        with self.lock:
            self.missing = {tool for tool in self.missing if not tools.on_path(tool)}
            missing, denied = sorted(self.missing), self.denied
        # A lead reviewing measured failures can propose repairs. It cannot supply a
        # passing measurement, and the workflow remeasures its edits before deciding.
        reuse = inputs.get("reuse")
        assessment = (inputs.get("templateKey") == "swarm_evaluate" and inputs.get("completion") is False
                      and isinstance(reuse, dict) and reuse.get("kind") == "lead-review"
                      and isinstance(reuse.get("checks"), list)
                      and any(isinstance(c, dict) and isinstance(c.get("exitCode"), int) and c["exitCode"] != 0
                              for c in reuse["checks"])
                      and result.get("ok") and isinstance(result.get("structured"), dict)
                      and bool(result["structured"]))
        if missing:
            result["unavailableTools"] = missing
        if tools.session_action(bool(denied), bool(missing), bool(assessment)) == "block":
            result.update(ok=False, status="capability_blocked", error=self.blocked, structured=None)

    def require(self, name, base, daemon=False):
        from . import docker_relay, tools
        if isinstance(name, str) and name in tools.SESSION_COMMANDS:
            from . import tool_shims
            wrapper = os.path.join(self.work, tool_shims.BIN_REL, name)
            if os.path.isfile(wrapper) and os.access(wrapper, os.X_OK):
                return
            raise FileNotFoundError(f"Missing factory session command: {name}")
        if not isinstance(name, str) or not tools.installable(name):
            raise ValueError("Expected one executable name")
        if not tools.on_path(name):
            self._wait("tool", name, "Executable missing on the worker PATH.", base)
        with self.lock:
            self.missing.discard(name)
        if daemon and not docker_relay.host_status()[0]:
            self._wait("decision", "Docker daemon", "Restore Docker access for the worker. "
                       "The worker will check docker info again before continuing.", base)

    def authorize_write(self, path):
        rule = permissions.policy("write", path, self.work)
        if rule:
            if rule[0] == "deny":
                raise PermissionError(rule[1])
            return
        self._wait("write", os.path.relpath(path, self.work), "Change agent settings in this checkout.", None)

    def authorize_build(self, cwd, argv, base):
        # A relay command may name a new registry after the session started.
        while not self.closed.is_set() and not os.path.isfile(base + ".cancel"):
            try:
                return require_repositories(self.run, cwd, commands=[" ".join(argv)], repo=self.work)
            except RepositoryPermission as exc:
                if not exc.pending:
                    with self.lock:
                        self.denied = str(exc)
                    raise
                self.closed.wait(2)
        raise RuntimeError("The session stopped waiting")

    def _wait(self, kind, target, why, base):
        from . import docker_relay, tools
        if not self.run:
            raise RuntimeError(why)
        rid = permissions.request_id(kind, target)
        with self.lock:
            if rid not in permissions.requests(self.run):
                permissions.submit(self.run, 0, [dict(kind=kind, target=target, why=why)],
                                   workdir=self.work, repo_key=self.work, by="agent:runtime")
        while not self.closed.is_set() and not (base and os.path.isfile(base + ".cancel")):
            decision = permissions.decisions(self.run).get(rid, {}).get("decision")
            if kind == "write" and decision == "grant":
                return
            if decision == "grant" and kind == "tool":
                permissions.install_granted(self.run, only=rid)
            if decision != "deny" and kind != "write" and (
                    tools.on_path(target) if kind == "tool" else docker_relay.host_status()[0]):
                permissions.answer(self.run, rid, by="harness:runtime", note=f"{target} is available now")
                return
            if decision:
                with self.lock:
                    if kind == "tool" and decision == "grant":
                        self.missing.add(target)
                    else:
                        reason = "permission denied" if decision == "deny" else "still unavailable on worker"
                        self.denied = self.denied or f"{target}: {reason}"
                raise PermissionError(self.blocked)
            self.closed.wait(2)
        raise RuntimeError("The session stopped waiting")
