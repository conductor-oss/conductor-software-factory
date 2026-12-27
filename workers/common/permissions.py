"""Permission requests: what the agents need and are not allowed (docs/PERMISSIONS.md).

An agent refused something it needs (a sandbox write, a network host, a decision outside its authority)
reports it; the round review (the architect) passes on the requests it judges necessary. Each request is
decided, in order, by:

1. this run's earlier decision on the same request (a request is never asked twice);
2. a factory rule for this exact target, then a standing grant for the repository (an approver granted it "for this repository" on an earlier run);
3. the policy: the repository's own files are writable (not ``.git``, which the harness commits for the
   agents, nor an agent's or sandbox's own configuration); a package registry is reachable;
   nothing outside the repository is ever written;
4. an approver: a person or another agent, through the console API. The run waits for the decision.

Decisions are board facts, so the console shows them and the next round's sessions get what was granted.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import socket
import threading
import time

from . import blackboard as bb

from common import csf_home

REQUEST_KIND, DECISION_KIND = "permission_request", "permission_decision"
_DECIDING = threading.Lock()
# `deploy`: a release asks to create or change things in the operator's cloud (common/deploy.py); only the harness
# asks it, so an agent's report offers only the first three.
# `harness`: something wrong in the machine or the harness the run uses (a tool the harness provides is missing, a
# service it runs is broken). No grant can fix it, so the run never waits on it: the people watching get an escalation
# notice and the run goes on. Run R276 waited 94 minutes for two such requests, "granted" by a person, which
# changed nothing: the device service lacked the Android SDK until the harness itself was fixed (2026-11-22).
# `budget`: the run spent its ceiling with work left (swarm_round). A Conductor run that has ended cannot take up its
# round loop again (a rerun from a task inside a DO_WHILE leaves the run RUNNING with nothing scheduled; a rerun from
# the loop redoes every round: probed on 3.33.0-rc10, 2026-11-27), so the run waits for more money instead of ending.
# A grant carries the dollars added (``addUsd``); the run's ceiling is its input plus every grant (``ceiling``).
# Only the harness asks it.
KINDS = ("write", "network", "decision", "deploy", "harness", "budget", "tool", "sandbox")
# A sandbox observation is informational. It never grants access or settles a check.
AGENT_KINDS = ("write", "network", "decision", "tool", "sandbox")
# Files whose writing changes what an agent or its sandbox may do: always an approver's call.
AGENT_CONFIG = (".codex/config.toml", ".claude/settings.json", ".claude/settings.local.json",
                ".conductor-code/permissions.json")

SCHEMA = {"type": "array", "items": {"type": "object", "properties": {
    "kind": {"type": "string", "enum": list(AGENT_KINDS)},
    "target": {"type": "string", "description": "For a decision about the lead's checks use .cc/checks.json "
               "followed by the affected check IDs. Keep access requests separate."},
    "why": {"type": "string"}}, "required": ["kind", "target", "why"]}}


def _norm(kind: str, target: str) -> tuple[str, str]:
    kind = str(kind or "decision").strip().lower()
    kind = kind if kind in KINDS else "decision"
    target = str(target or "").strip()
    if kind == "write":
        target = target.removeprefix("./")
    if kind == "network":
        target = target.lower().removeprefix("https://").removeprefix("http://").split("/", 1)[0].rstrip(".")
    return kind, target


def request_id(kind: str, target: str) -> str:
    kind, target = _norm(kind, target)
    return hashlib.sha1(f"{kind}\0{target}".encode()).hexdigest()[:12]


# ── standing grants, per repository ───────────────────────────────────────────────────────────────────────
def _standing_path(repo_key: str) -> str:
    home = csf_home.home()
    name = "".join(c if c.isalnum() or c in "-_." else "_" for c in repo_key) or "repository"
    return os.path.join(home, "permissions", f"{name}.json")


GRANTS_RUN, GRANT_KIND = "_standing_grants", "grant"


# Factory rules have a separate fact kind. An older reader of repository grants
# must never mistake a denial or a reset for a standing grant.
RULE_KIND = "permission_rule"


def configurable(kind, target):
    from . import tools
    if kind == "write":
        return target in AGENT_CONFIG
    if kind == "tool":
        return tools.requested_command(kind, target, "") == target and bool(target)
    if kind == "network":
        return (len(target) <= 253 and "." in target and target.split(".")[-1].isalpha()
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                        for part in target.split(".")))
    return False


def set_rule(kind, target, decision, *, by):
    if not all(isinstance(x, str) for x in (kind, target, decision)):
        raise ValueError("Supply a permission type, target and decision.")
    target = target.strip()
    if kind == "network":
        target = target.lower().rstrip(".")
    if decision not in ("grant", "deny", "ask", "reset") or not configurable(kind, target):
        raise ValueError("Use one DNS hostname, an installable command name or a protected settings file.")
    rule = dict(kind=kind, target=target, decision=decision, by=by, ts=time.time())
    bb.post_fact(GRANTS_RUN, by, RULE_KIND, rule)
    return rule


def factory_rules():
    from .worker_policy import policy as worker
    if not worker.use_host_credentials:
        return {}  # public workers must never inherit the private factory's approvals
    rules = {}
    for fact in bb.read_facts(GRANTS_RUN, kind=RULE_KIND):
        row = fact["data"]
        key = row["kind"], row["target"]
        if row["decision"] == "reset":
            rules.pop(key, None)
        else:
            rules[key] = row
    return rules


def _legacy_standing(repo_key: str) -> list[dict]:
    try:
        with open(_standing_path(repo_key), encoding="utf-8") as fh:
            return list(json.load(fh).get("grants") or [])
    except (OSError, ValueError):
        return []


def repository_scope(key: str) -> str:
    """Identify a factory clone by its location AND its local origin. A remote
    URL or a directory named .cc-worktrees alone cannot establish authority."""
    if not os.path.isabs(key):
        return key
    from . import git
    path = os.path.realpath(key)
    parent, name = os.path.split(path)
    if os.path.basename(parent) != git.WORKTREES or not os.path.isdir(path):
        return path
    root = os.path.dirname(parent)
    if name.startswith("swarm-") and os.path.isdir(os.path.join(path, ".git")):
        origin = git.git(path, "remote", "get-url", "origin", check=False).stdout.strip()
        if os.path.isabs(origin) and os.path.realpath(origin) == root:
            return repository_scope(root)
    if name.startswith("continue-") and os.path.isfile(os.path.join(path, ".git")):
        common = git.git(path, "rev-parse", "--git-common-dir", check=False).stdout.strip()
        if common and os.path.realpath(os.path.join(path, common)) == os.path.join(root, ".git"):
            return repository_scope(root)
    return path


def standing(repo_key: str) -> list[dict]:
    """A repository's standing grants: on the board, so a grant made on a console on one machine reaches the workers
    on every other (docs/workers.md); the file each machine kept before is still read, the board's entry winning."""
    from functools import cache
    scope = cache(repository_scope)
    out = {str(g.get("id")): g for g in _legacy_standing(repo_key)}
    root = scope(repo_key)
    if root != repo_key:
        out.update({str(g.get("id")): g for g in _legacy_standing(root)})
    repo_key = root
    for f in bb.read_facts(GRANTS_RUN, kind=GRANT_KIND):
        g = f.get("data") or {}
        saved = g.get("repository") or ""
        if saved != repo_key and not saved.startswith(repo_key.rstrip("/") + "/.cc-worktrees/"):
            continue
        if scope(saved) == repo_key and g.get("id"):
            out[str(g["id"])] = {k: v for k, v in g.items() if k != "repository"}
    return list(out.values())


def _remember(repo_key: str, grant: dict) -> None:
    bb.post_fact(GRANTS_RUN, str(grant.get("by") or "approver"), GRANT_KIND, {"repository": repo_key, **grant})


# ── the policy ────────────────────────────────────────────────────────────────────────────────────────────
def policy(kind: str, target: str, workdir: str) -> tuple[str, str] | None:
    """``("grant" | "deny", reason)`` when the policy decides; None when an approver must."""
    kind, target = _norm(kind, target)
    if kind == "write":
        root = os.path.realpath(workdir)
        path = os.path.realpath(os.path.join(root, target))
        rel = os.path.relpath(path, root)
        if rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel):
            return "deny", "outside the repository: agents never write there"
        if rel == ".git" or rel.startswith(".git" + os.sep):
            return "deny", ".git is written by the harness, which commits the tree for the agents"
        if rel.replace(os.sep, "/") in AGENT_CONFIG:
            return None
        return "grant", "the repository's own file"
    if kind == "network":
        from .allowed_domains import DEFAULT_ALLOWED_DOMAINS
        if target in DEFAULT_ALLOWED_DOMAINS:
            return "grant", "a package registry or source host the harness allows"
        return None
    return None


# ── requests and decisions on the board ───────────────────────────────────────────────────────────────────
def decisions(run: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in bb.read_facts(run, kind=DECISION_KIND):
        d = f.get("data") or {}
        if d.get("id"):
            out[str(d["id"])] = d
    return out


def requests(run: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in bb.read_facts(run, kind=REQUEST_KIND):
        d = f.get("data") or {}
        if d.get("id"):
            out[str(d["id"])] = d
    return out


def pending(run: str) -> list[dict]:
    done = decisions(run)
    return [r for rid, r in requests(run).items() if rid not in done]


def _decision(run: str, req: dict, decision: str, *, by: str, note: str = "", scope: str = "run",
              add_usd: float | None = None, add_rounds: int | None = None) -> dict:
    d = {"id": req["id"], "kind": req["kind"], "target": req["target"], "decision": decision, "scope": scope,
         "note": note, "by": by, "ts": time.time(), **({"addUsd": add_usd} if add_usd is not None else {}),
         **({"addRounds": add_rounds} if add_rounds is not None else {})}
    bb.post_fact(run, by, DECISION_KIND, d)
    return d


def submit(run: str, rnd: int, asked: list, *, workdir: str, repo_key: str, by: str = "architect") -> dict:
    """Record the round's requests and decide what the run's history, the repository's standing grants
    and the policy can. ``{"decided": [...], "pending": [...]}``."""
    done, known = decisions(run), requests(run)
    rules = factory_rules()
    held = {g.get("id"): g for g in standing(repo_key)}
    repo_key = repository_scope(repo_key)
    decided, waiting, seen = [], [], set()
    for raw in asked or []:
        if not isinstance(raw, dict):
            continue
        kind, target = _norm(raw.get("kind"), raw.get("target"))
        if not target:
            continue
        if kind in ("harness", "tool"):
            # A missing command is asked as `tool`, named by the command, so the same tool is asked once whoever asks
            # (common/tools.py): asked as `harness` it was only noted, and run face0016's `rg` check stayed red.
            from . import tools
            named = tools.requested_command(kind, target, str(raw.get("why") or ""))
            if named:
                kind, target = "tool", named
            elif kind == "tool":
                # Only evidence of a restriction warrants that diagnosis. A malformed tool
                # request otherwise remains an unclassified harness notice.
                kind = "sandbox" if tools.RESTRICTED.search(f"{target} {raw.get('why')}") else "harness"
        rid = request_id(kind, target)
        if rid in done or rid in seen:
            continue  # already decided on this run: never asked twice
        seen.add(rid)
        if rid in known:
            if _lead_answered(run, known[rid], decided):
                continue
            if kind == "tool" and _tool_answered(run, known[rid], decided, automatic=False):
                continue
            waiting.append(known[rid])
            continue  # changing policy must not silently decide an outstanding request
        req = {"id": rid, "kind": kind, "target": target, "why": str(raw.get("why") or ""), "round": rnd,
               "by": by, "repo": repo_key, "ts": time.time()}
        bb.post_fact(run, by, REQUEST_KIND, req)
        known[rid] = req
        if kind == "sandbox":
            from . import team_board
            team_board.post_exception(run, by, target[:160], kind, req["why"] or target)
            decided.append(_decision(run, req, "noted", by="policy",
                                     note="Session restriction only. Preserve the checks for the harness runner."))
            continue
        # A standing permission cannot override the actual checkout boundary,
        # including a protected path that now resolves through a symlink.
        ruled = policy(kind, target, workdir)
        if ruled and ruled[0] == "deny":
            decided.append(_decision(run, req, "deny", by="policy", note=ruled[1]))
            continue
        rule = rules.get((kind, target))
        if rule:
            if kind == "tool" and _tool_answered(run, req, decided, automatic=False):
                continue
            if rule["decision"] == "ask":
                waiting.append(req)
            else:
                decided.append(_decision(run, req, rule["decision"], by="policy:factory", scope="factory",
                                         note=f"Factory rule set by {rule['by']}"))
            continue
        # A grant from an older run must not turn an internal check question
        # into permission to change the contract.
        if _lead_answered(run, req, decided):
            continue
        if rid in held:
            decided.append(_decision(run, req, "grant", by="policy:repository", scope="repository",
                                     note=f"granted for this repository by {held[rid].get('by')}"))
            continue
        if kind == "tool" and _tool_answered(run, req, decided):
            continue
        if kind == "tool":
            waiting.append(req)
            continue
        if kind == "harness" and _docker_answered(run, req, decided):
            continue
        if kind == "harness":
            from . import team_board
            # WhatsApp says "Escalation on <item> (harness): <detail>"; the target names the problem and is one per request.
            team_board.post_exception(run, by, target[:160], "harness", req["why"] or target)
            decided.append(_decision(run, req, "noted", by="policy",
                                     note="a problem in the host or the harness: the people watching are told; nothing waits"))
            continue
        if ruled:
            decided.append(_decision(run, req, ruled[0], by="policy", note=ruled[1]))
            continue
        waiting.append(req)
    return {"decided": decided, "pending": waiting}


# The lead architect's files: the seams, the spec, the checks, its rulings on verification findings. One list: the
# harness puts back what an item changes in them (swarm/team.py PROTECTED is this tuple), and a decision an agent asks
# for about one of them is the lead's.
LEAD_FILES = ("design/architecture.md", ".cc/design.md", "design/spec", ".cc/spec", ".cc/checks.json", ".cc/checks", ".cc/build.json",
              ".cc/conformance", ".cc/openspec", ".cc/findings.json")


def _lead_owned(target: str) -> bool:
    """Whether a request's target is one of the lead's files. Agents write the path and then what in it they mean
    (".cc/checks.json app-starts covers"): the path is the first word. Matched whole, that request waited for an
    approver as if it were not the lead's (proof run R289, 2026-12-04)."""
    t = (str(target or "").strip().strip("`").split() or [""])[0].strip("`'\",:;").lstrip("./")
    t = t if t.startswith((".cc/", "design/")) else "." + t if t.startswith("cc/") else t
    return any(t == f or t.startswith(f.rstrip("/") + "/") for f in LEAD_FILES)


def _check_assignment(run: str, req: dict) -> bool:
    """A check list belongs to the architect, just like its manifest.

    An implementer can refer to the assignment as <item>.fixes in a sentence.
    Bind that reference to its actual round. Mentions in the explanation alone
    or an unrelated item's name cannot settle a permission request.
    """
    target = str(req.get("target") or "")
    refs = set(re.findall(r"(?<![\w./-])([\w.-]+)\.fixes(?![\w/-])", target))
    if not refs:
        return False
    for fact in reversed(bb.read_facts(run, kind="swarm_round")):
        plan = fact.get("data") or {}
        if not plan.get("compiled") or plan.get("round") != req.get("round"):
            continue
        for item in plan.get("items") or []:
            if not isinstance(item, dict) or item.get("id") not in refs or not item.get("fixes"):
                continue
            name = item["id"]
            if req.get("by") not in (f"implementer:{name}", "architect"):
                continue
            # A canonical field target, or a longer request naming an actual
            # check on that field. A passing mention in another request is insufficient.
            if target.strip("` '").startswith(name + ".fixes") or any(
                    re.search(r"(?<![\w:-])" + re.escape(str(cid)) + r"(?![\w:-])", target)
                    for cid in item["fixes"] if cid):
                return True
        break
    return False


def _lead_answered(run: str, req: dict, decided: list) -> bool:
    """Record a question for the architect. This never grants access or drops a check."""
    if req.get("kind") != "decision" or not (_lead_owned(req.get("target")) or _check_assignment(run, req)):
        return False
    from . import team_board
    with _DECIDING:
        if req["id"] in decisions(run):
            return True
        team_board.post_lesson(run, "harness", f"`{req.get('by')}` asks the lead architect to rule on "
                               f"`{req['target']}` at review. {req.get('why') or 'No reason given.'}")
        decided.append(_decision(run, req, "noted", by="policy:lead",
                                 note="The architect must resolve this at review. No access or check waiver granted."))
    return True


def settle_lead(run: str) -> list[dict]:
    """While the run waits: a pending request that is the lead's to rule on is answered (see _lead_answered)."""
    out: list[dict] = []
    for req in pending(run):
        _lead_answered(run, req, out)
    return out


def _tool_answered(run: str, req: dict, decided: list, *, automatic=True) -> bool:
    """A missing tool is settled at once when it is on this host's PATH now (someone installed it), or, with
    ``TOOL_INSTALL=auto``, when the harness installs it. Otherwise the run waits for an approver."""
    from . import tools
    where = tools.on_path(req["target"])
    if where:
        decided.append(_decision(run, req, "answered", by="harness:tools", note=f"{req['target']} is on this host: {where}"))
        return True
    if automatic and tools.mode() == "auto":
        record = _provision(run, req, automatic=True)
        if not record:
            return False
        detail = record["detail"]
        if record["installed"]:
            decided.append(_decision(run, req, "answered", by="harness:tools", note=detail))
            return True
        req["why"] = f"{req.get('why') or ''} (the harness tried to install it: {detail})".strip()
    return False


def settle_tools(run: str) -> list[dict]:
    """While the run waits: a missing tool someone has installed since is answered, and the run carries on."""
    from . import tools
    out = []
    for req in pending(run):
        if req.get("kind") == "tool":
            where = tools.on_path(str(req.get("target") or ""))
            if where:
                out.append(_decision(run, req, "answered", by="harness:tools",
                                     note=f"{req['target']} is on this host now: {where}"))
    return out


def answer(run: str, rid: str, *, by: str, note: str) -> dict | None:
    """The harness answers a request that no longer needs an approver (the tools a host lacked work now): recorded as
    ``answered``, so it leaves the list of what is waiting. None when it is unknown or already decided."""
    with _DECIDING:
        req = requests(run).get(rid)
        if not req or rid in decisions(run):
            return None
        return _decision(run, req, "answered", by=by, note=note)


INSTALL_KIND = "tool_install"


def host_check(run, repo, command, requirement, installer, ready, reporter):
    """Host setup is a probe, not a permanent decision. A failed attempt gets
    one new request. A worker handover reuses that request and its evidence."""
    from . import tools
    author = "harness:host-check"
    attempts = [r for r in requests(run).values() if r.get("kind") == "host"
                and r.get("target") == command and r.get("requirement") == requirement]
    req = max(attempts, key=lambda r: r["attempt"], default=None)
    detail = ""
    if req:
        decision = decisions(run).get(req["id"], {}).get("decision")
        if not decision:
            return "pending", 0
        if decision == "deny":
            return "deny", 0
        if decision == "grant" and installer and req.get("formula") == installer[-1]:
            reporter.update({"progress": f"Installing {command} on the worker and checking it again"})
            record = _provision(run, req, host_ready=ready)
            if record and not record["installed"]:
                detail = record["detail"]
        if ready():
            return "ready", 0
    attempt = req["attempt"] + 1 if req else 1
    formula = installer[-1] if installer else ""
    why = f"{requirement}. "
    if attempt > 1:
        why += f"Attempt {attempt - 1} did not satisfy the worker check. {detail} "
    why += (f"Allow the factory to run brew install {formula} on this worker and check again."
            if installer else "Set up the worker and recheck. The factory detects recovery automatically.")
    req = dict(kind="host", target=command, requirement=requirement, formula=formula, attempt=attempt,
               id=request_id("decision", f"host-check/{command}/{requirement}/{attempt}"),
               by=author, why=why, repo=repo, ts=time.time(), round=0)
    bb.post_fact(run, author, REQUEST_KIND, req)
    # Only an explicit installation rule can authorize an install. Never
    # consume an old acknowledgment of manual setup (run bad6aaa3).
    if installer and attempt == 1:
        rule = factory_rules().get(("tool", command))
        if rule and rule["decision"] in ("grant", "deny"):
            _decision(run, req, rule["decision"], by="policy:factory", note=f"Factory rule set by {rule['by']}")
            if rule["decision"] == "deny":
                return "deny", 1
        elif not rule and tools.mode() == "auto":
            _decision(run, req, "grant", by="policy:tools", note="TOOL_INSTALL=auto")
    return "pending", 1


def _provision(run: str, req: dict, *, automatic: bool = False, host_ready=None) -> dict | None:
    """Reconcile one request under a host-local package lock, including after a worker handover."""
    from . import tools
    rid, target = req.get("id"), req.get("target")
    if host_ready:
        if (req.get("kind") != "host" or not tools.installable(target)
                or req.get("formula") != tools.FORMULAS.get(target, target)):
            return None
    elif (not isinstance(target, str) or not target or req.get("kind") != "tool" or rid != request_id("tool", target)
          or tools.requested_command("tool", target, str(req.get("why") or "")) != target):
        return None
    formula = tools.FORMULAS.get(target, target)
    folder = csf_home.home() / "cache" / "tool-locks"
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256((formula or target).lower().encode()).hexdigest()
    with (folder / key).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # A concurrent approval or denial may have arrived while this caller waited.
        decision = decisions(run).get(rid)
        if automatic:
            authorized = not decision and tools.mode() == "auto" and ("tool", target) not in factory_rules()
        else:
            authorized = bool(decision and decision.get("decision") == "grant"
                              and decision.get("kind") == req["kind"] and decision.get("target") == target)
        # Keep machine identity and PATH off the board. Old records lacking this
        # fingerprint cannot suppress a corrected provider on a later worker.
        profile = [socket.gethostname(), os.getuid(), tools._path(), tools.install_command(target), automatic]
        fingerprint = hashlib.sha256(json.dumps(profile).encode()).hexdigest()
        last = next((d for f in reversed(bb.read_facts(run, kind=INSTALL_KIND))
                     if (d := f.get("data") or {}).get("id") == rid and d.get("profile") == fingerprint
                     and d.get("tool") == target and isinstance(d.get("installed"), bool)), None)
        present = host_ready() if host_ready else bool(tools.on_path(target))
        action = tools.provision_action(authorized, present, bool(last and not last["installed"]))
        if action in ("refuse", "blocked") or (action == "ready" and last and last["installed"]):
            return None
        if action == "ready":
            installed, detail = True, f"{target} is available on the worker PATH"
        else:
            installed, detail = tools.install(target, ready=host_ready)
        record = {"id": rid, "tool": target, "installed": installed, "detail": detail,
                  "profile": fingerprint, "automatic": automatic}
        bb.post_fact(run, "harness:tools", INSTALL_KIND, record)
        return record


def install_granted(run: str, *, only: str | None = None) -> list[dict]:
    """Install requested grants only. A session requesting one tool cannot trigger unrelated installs."""
    asked = requests(run)
    out = []
    for rid, d in decisions(run).items():
        if (only is not None and rid != only) or d.get("kind") != "tool" or d.get("decision") != "grant":
            continue
        req = asked.get(rid)
        if req and req.get("target") == d.get("target"):
            record = _provision(run, req)
            if record:
                out.append(record)
    return out


def _docker_answered(run: str, req: dict, decided: list) -> bool:
    """An agent's request about Docker is settled here when Docker answers on this host: its sandbox can never open
    the socket, and `with-docker` runs the command outside it (common/docker_relay.py). The answer reaches the next
    sessions with the run's grants. Run R070's request was only noted, and the same red went to an agent who
    could not run it three rounds running. When Docker does not answer, the people watching are told the error
    `docker info` gave, not just that something is wrong."""
    from . import docker_relay
    if not docker_relay.ABOUT_DOCKER.search(f"{req.get('target')} {req.get('why')}"):
        return False
    answers, detail = docker_relay.host_status()
    if not answers:
        req["why"] = f"{req.get('why') or req.get('target')} (this host: {detail})"
        return False
    decided.append(_decision(run, req, "answered", by="harness:docker", note=docker_relay.ANSWER.format(detail=detail)))
    return True


def add_budget(run: str, usd, *, by: str, note: str = "") -> dict:
    """Money added to a running run before it runs out, by a person or an agent (console: Add budget). When the run is
    already waiting on a budget request, that request is granted with this money and the run carries on; otherwise
    the grant is recorded at once and every step that reads the ceiling next (``ceiling``) has it. A run could only
    be given money once it had run out and stopped to ask."""
    try:
        add = round(float(usd), 2)
    except (TypeError, ValueError):
        add = 0.0
    if not math.isfinite(add) or add <= 0:
        raise ValueError("say how many dollars to add to the run's budget")
    waiting = [r for r in pending(run) if r.get("kind") == "budget"]
    if waiting:
        return decide(run, waiting[0]["id"], "grant", by=by, note=note, add_usd=add)
    req = {"id": "budget-" + hashlib.sha256(f"{run}{time.time()}{by}".encode()).hexdigest()[:12], "kind": "budget",
           "target": f"added ${add:.2f} before it ran out", "why": note or "more budget for this run", "round": 0,
           "by": by, "repo": "", "ts": time.time()}
    bb.post_fact(run, by, REQUEST_KIND, req)
    return _decision(run, req, "grant", by=by, note=note, scope="run", add_usd=add)


def decide(run: str, rid: str, decision: str, *, by: str, note: str = "", scope: str = "run",
           repo_key: str = "", add_usd=None, add_rounds=None) -> dict:
    """An approver's answer (a person or an agent, through the console API). A budget grant names the dollars it
    adds (``add_usd``)."""
    decision = str(decision or "").strip().lower()
    if decision not in ("grant", "deny"):
        raise ValueError("decision must be grant or deny")
    scope = "repository" if str(scope or "").strip().lower() in ("repo", "repository") else "run"
    # Checking that a request is undecided and recording the decision is one step: two approvers
    # answering at the same moment (a notice reaches every follower's phone at once) recorded a grant
    # and a deny for the same request.
    with _DECIDING:
        req = requests(run).get(rid)
        if not req:
            raise KeyError(f"no permission request {rid} on run {run}")
        if rid in decisions(run):
            raise ValueError(f"request {rid} is already decided")
        repo_key = repo_key or str(req.get("repo") or "")
        if req.get("kind") == "host":
            scope = "run"
        if req.get("kind") == "budget":
            # Money is decided for this run only, and a grant says how much: "always allow" would be no ceiling.
            scope = "run"
            if decision == "grant":
                try:
                    add = round(float(add_usd), 2)
                except (TypeError, ValueError):
                    add = 0.0
                if not math.isfinite(add) or add <= 0:
                    raise ValueError("say how many dollars to add to the run's budget")
                d = _decision(run, req, decision, by=by, note=note, scope=scope, add_usd=add)
                return d
        if req.get("kind") == "deploy" and decision == "grant":
            # A deploy grant is for the service, not for one run: every deploy run asked again for the same service
            # (deploy review, 2026-11-30). It stands for the repository, as "always allow in this repository" does.
            scope = "repository"
        if req.get("kind") == "rounds":
            # More rounds are decided for this run only, and a grant says how many (common/round_rules.py).
            scope = "run"
            if decision == "grant":
                try:
                    more = int(add_rounds)
                except (TypeError, ValueError):
                    more = 0
                if more <= 0:
                    raise ValueError("say how many rounds to add to the run")
                return _decision(run, req, decision, by=by, note=note, scope=scope, add_rounds=more)
        if scope == "repository" and decision == "grant":
            if not repo_key:
                raise ValueError("a grant for the repository needs the run's repository")
            _remember(repo_key, {"id": rid, "kind": req["kind"], "target": req["target"], "by": by, "note": note,
                                 "ts": time.time()})
        return _decision(run, req, decision, by=by, note=note, scope=scope)


def grants(run: str, *, include_denied=False) -> dict:
    """What the run's sessions are given: writable paths, reachable hosts, and every decision in words."""
    roots, hosts, lines, denied = [], [], [], []
    for d in decisions(run).values():
        if d.get("decision") == "grant" and d.get("kind") == "write":
            roots.append(d["target"])
        if d.get("decision") == "grant" and d.get("kind") == "network":
            hosts.append(d["target"])
        if d.get("decision") == "deny" and d.get("kind") == "network":
            denied.append(d["target"])
        if d.get("kind") == "budget":
            continue  # money is the harness's business: the sessions get their share of it as their cap
        lines.append(f"- {d.get('decision', '?').upper()} {d.get('kind')} `{d.get('target')}` (by {d.get('by')}"
                     + (f": {d['note']}" if d.get("note") else "") + ")")
    return {"writableRoots": sorted(set(roots)), "allowedDomains": sorted(set(hosts)),
            **({"deniedDomains": denied} if include_denied else {}),
            "text": "\n".join(lines) or "(none)"}


# ── the run's budget ─────────────────────────────────────────────────────────────────────────────────────
def ceiling(run: str, given) -> float:
    """The run's ceiling: what it was started with plus every dollar an approver added (0 means none)."""
    try:
        base = float(given or 0)
    except (TypeError, ValueError):
        base = 0.0
    if base <= 0 or not run:
        return base
    return round(base + sum(float(d.get("addUsd") or 0) for d in decisions(run).values()
                            if d.get("kind") == "budget" and d.get("decision") == "grant"), 6)


def max_rounds(run: str, given) -> int:
    """The run's round limit: what it was started with plus every round an approver added."""
    try:
        base = int(given or 0)
    except (TypeError, ValueError):
        base = 0
    if not run:
        return base
    return base + sum(int(d.get("addRounds") or 0) for d in decisions(run).values()
                      if d.get("kind") == "rounds" and d.get("decision") == "grant")


def ask_rounds(run: str, rnd: int, *, limit: int, why: str, repo_key: str = "") -> dict:
    """The run has work left at the end of its rounds (or nothing it can hand out while not green): ask an approver for
    more rounds, once per limit, instead of ending INCOMPLETE (common/round_rules.py)."""
    req = {"id": request_id("rounds", f"limit {limit} round {rnd}"), "kind": "rounds", "target": f"round {rnd} of {limit}",
           "why": why, "round": rnd, "by": "harness:rounds", "repo": repo_key, "ts": time.time(), "maxRounds": limit}
    if req["id"] not in requests(run):
        bb.post_fact(run, "harness:rounds", REQUEST_KIND, req)
    return requests(run)[req["id"]]


def budget_request_id(limit: float, run: str = "") -> str:
    """The budget request for this ceiling: one per ceiling, so a run that spends what was added asks again under a new
    id. One withdrawn because the money came (``answered``) does not stand for the next wait at the same ceiling: that
    is asked as a new request. Given the withdrawn one back, proof run R289's next items would have waited with
    nobody asked (2026-12-04)."""
    rid, n, done = request_id("budget", f"ceiling {float(limit):.2f}"), 1, decisions(run) if run else {}
    while (done.get(rid) or {}).get("decision") == "answered":
        n += 1
        rid = request_id("budget", f"ceiling {float(limit):.2f} #{n}")
    return rid


def ask_budget(run: str, rnd: int, *, spent: float, limit: float, why: str, repo_key: str = "",
               need_usd: float | None = None) -> dict:
    """Work waits for money: ask an approver for more and return the request. One request per ceiling. ``need_usd``:
    what the work waiting now still lacks, the amount the console offers; a pending request is brought up to date when
    more work comes to wait on it, so the person is offered what the waiting work needs, not what the first item did."""
    target = f"spent ${spent:.2f} of ${limit:.2f}"
    req = {"id": budget_request_id(limit, run), "kind": "budget", "target": target, "why": why,
           "round": rnd, "by": "harness:budget", "repo": repo_key, "ts": time.time(),
           "spentUsd": round(spent, 2), "ceilingUsd": round(limit, 2),
           **({"needUsd": float(math.ceil(need_usd))} if need_usd else {})}
    known = requests(run).get(req["id"])
    if known is None or (req["id"] not in decisions(run) and float(req.get("needUsd") or 0) > float(known.get("needUsd") or 0)):
        bb.post_fact(run, "harness:budget", REQUEST_KIND, {**req, "ts": (known or req).get("ts", req["ts"])})
    return requests(run)[req["id"]]


def budget_denied(run: str, limit: float) -> bool:
    """An approver said no to more money at this ceiling: the run ends with what it has (Round Rules Policy)."""
    return bool(run) and (decisions(run).get(budget_request_id(limit, run)) or {}).get("decision") == "deny"


def withdraw_budget(run: str, note: str) -> list[dict]:
    """Close the budget requests no work waits on any more (the items that waited started on money that items which
    finished under their reservation gave back). Left pending, such a request held the run between rounds, where the
    permissions step waits for every pending request (swarm/approval.py)."""
    return [_decision(run, r, "answered", by="harness:budget", note=note)
            for r in pending(run) if r.get("kind") == "budget"]
