"""Run retrospectives → learnings that later runs use (pure logic + thin board I/O).

When a swarm run ends (delivered, incomplete, failed or stopped) the ``run_retrospective`` workflow
gathers what actually happened (``evidence``), a read-only agent distils durable learnings from it, and
``record`` keeps them. Every later run reads the relevant ones, each agent those for its role (``ROLES``) and at most
``PER_ROLE`` of them: the lead before it plans (``repo_memory_read``) and every other agent in its prompt
(``brief``). The board is the one home of what runs learned about a codebase: nothing is kept on a run's branch. The console shows them all on
the learning board (``LEARNINGS_RUN``).

Learnings are scoped so each lands where it applies:

- ``repo``        — this codebase (keyed by its origin URL, else the main checkout's real path)
- ``environment`` — this host's toolchain (keyed by the machine's stable name, ``host``): "JDK 25 is at
  /opt/jdk-25", "go 1.26"
- ``language``    — a language/framework convention (keyed by language): "Go: std-lib only, go test -race"
- ``process``     — how the team should work (global): what failed in the workflow and the adjustment

They live on the shared blackboard (``LEARNINGS_RUN``), not on a run's branch. Each carries evidence and
confidence; retracted and duplicate texts are dropped when read. That one board can be kept in Postgres while
every run's board stays where the blackboard keeps it (``STORE_ENV``, ``store``): the learnings are what
outlives a run and what a second machine needs, and in a database they can be queried (the ``learnings`` view).

A run draws on its lists (``lists``: its repository's, each of its languages', its machine's and the process
one), each agent a few of them for its role (``handouts``), and each list has a limit (``LIMITS``) that keeps it
short. A list does not shrink by forgetting: when a
retrospective leaves one past its limit (``due_for_merge``), a second agent whose only job is those lists writes
learnings that merge older ones or move a project's own to that project's list (``replaces``), and only a
learning a recorded one carries forward is withdrawn.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import plistlib
import re
import socket
import sys


log = logging.getLogger("coding-harness.retrospective")

LEARNINGS_RUN = "_swarm_learnings"
LEARNING_KIND = "learning"
# A Postgres connection string: the learnings board is kept there, and only that board.
STORE_ENV = "SWARM_LEARNINGS_PG_DSN"
SCOPES = ("repo", "environment", "language", "process", "domain")
# The kind of product a product run decided it is building (common/product.py writes it): what one CRM run learns
# reaches the next CRM run, on any repository, and the builders and testers of a product run read it too.
DOMAIN_FILE = os.path.join(".cc", "product", "domain")
# The run's own board: the retrospective's outcome, and its claim (one retrospective per run, whichever of
# the end of the run, its failure workflow, a console stop or the next run's catch-up starts it first).
RETRO_KIND, CLAIM_KIND = "retrospective", "retro_claim"
# The workflows whose runs get a retrospective: a build (``swarm``), a QA run (``qa``, common/qa.py) and a product
# run (``product``, common/product.py).
RUN_TYPES = ("swarm", "qa", "product", "deploy")
# A learning shorter than this names nothing "durable, specific and actionable"; it is a placeholder
# (the retrospective of run a062184f recorded {"text": "a"} after the validator rejected its real output).
MIN_LEARNING_CHARS = 10
# How long each list may grow before it is merged down. A list is one scope key: one repository's, one
# language's, one machine's, or the process list. Read newest-first with a few places per scope, the first store
# showed every agent 4 of its 63 process learnings and, on a repository with learnings of its own, none of the
# machine's.
# Sized for one rule per learning (a learning carrying two rules is two learnings): the old 10/5/10/8 sent every
# list split that way to the merging agent, which bundled the rules back together (2026-11-21 review).
LIMITS = {"repo": 12, "language": 12, "environment": 5, "process": 20, "domain": 10}
# How much of an agent's prompt the learnings may take. Every list gets its share (``brief``).
BRIEF_CHARS = 20000
# The roles an agent is given learnings as, named as the factory's prompts name them: the lead architect who plans
# (``lead``) and the one who reviews each round (``evaluator``), the check author, the item's agent (``implementer``:
# a builder, a designer, a tester or a product lens), its reviewer (a QA charter's challenger too) and the verifier.
# A learning names the roles it is for (``roles``); one that names none is for every role.
ROLES = ("lead", "evaluator", "check-author", "implementer", "reviewer", "verifier")
# How many learnings one agent is handed. Handed every list whole (up to 20,000 characters), no agent in 14 runs
# cited a learning, and a test writer repeated a mistake its prompt held word for word; a few, picked for its role,
# are ones it can act on.
PER_ROLE = 6


KINDS = ("works", "fails", "miss")


def whole_sentences(text: str, limit: int) -> str:
    """``text`` within ``limit`` characters, cut at the end of a sentence, never inside one: 13 learnings on file
    ended mid-word at 600 characters (2026-11-21 review), their last instruction lost."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "), cut.rfind(": "))
    return cut[:end + 1].strip() if end > limit // 2 else cut[:cut.rfind(" ")].rstrip(",;:") + "."


def domain_for(tree: str, request: str = "", *, backend=None) -> str:
    """The run's product domain: its tree's (``domain_of``); before its lead has named one, a domain already on file
    whose word the request uses ("build a redis clone" reads the redis list), so the lead plans with what building
    that kind of product taught."""
    found = domain_of(tree)
    if found or not str(request or "").strip():
        return found
    words = set(re.findall(r"[a-z0-9]+", str(request).lower()))
    known = sorted({str(f.get("key") or "") for f in everything(backend=backend) if f.get("scope") == "domain"})
    return next((k for k in known if k and k in words), "")


def domain_of(tree: str) -> str:
    """The product domain a tree was built for ("" when no product run built it)."""
    try:
        with open(os.path.join(tree or "", DOMAIN_FILE), encoding="utf-8") as fh:
            return re.sub(r"[^a-z0-9-]+", "-", fh.read().strip().lower()).strip("-")[:40]
    except OSError:
        return ""
# The note that a list was sent to the merging agent (and again when that agent's answer was recorded).
MERGE_KIND = "merge_pass"
# A learning that replaces others is one rule, not their concatenation; a longer one is not recorded.
MERGED_CHARS = 600

_LANG_MARKERS = (
    ("go", ("go.mod",)),
    ("java", ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")),
    ("typescript", ("tsconfig.json",)),
    ("javascript", ("package.json",)),
    ("python", ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg")),
    ("rust", ("Cargo.toml",)),
    ("ruby", ("Gemfile",)),
    ("csharp", ("*.csproj", "*.sln")),
)
# What a retrospective writes in place of a language's own name (its frameworks, tools and short forms).
_LANG_ALIASES = (
    ("typescript", ("ts", "tsx")),
    ("javascript", ("js", "jsx", "node", "nodejs", "react", "vite", "vitest", "mui")),
    ("java", ("spring", "maven", "gradle", "junit", "mockmvc")),
    ("go", ("golang",)),
    ("python", ("py", "pytest")),
    ("rust", ("cargo",)),
    ("ruby", ("rails", "rake", "bundler")),
    ("csharp", ("c#", "dotnet", ".net")),
)
# Where macOS keeps the name its owner gave the machine.
_MAC_PREFERENCES = "/Library/Preferences/SystemConfiguration/preferences.plist"


def _mapping(v) -> dict:
    return {str(k): val for k, val in v.items()} if isinstance(v, dict) else {}


def _listed(v) -> list:
    return v if isinstance(v, list) else []


def detect_languages(repo: str) -> list[str]:
    """Languages the repository uses, by their build markers at its top two levels, the depth ``stacks.detect``
    reads: a ``backend/pom.xml`` beside a ``frontend/package.json`` is Java and JavaScript. Read at the root
    alone, that layout had no language, so its runs were given no language learning and recorded none that
    did not name its language. Dependency and cache folders are not the repository's own code."""
    try:
        names = set(os.listdir(repo))
        for entry in os.scandir(repo):
            if entry.is_dir() and not entry.name.startswith(".") and entry.name != "node_modules":
                names.update(os.listdir(entry.path))
    except OSError:
        return []
    out = []
    for lang, markers in _LANG_MARKERS:
        if any((m.startswith("*") and any(n.endswith(m[1:]) for n in names)) or m in names for m in markers):
            if lang == "javascript" and "typescript" in out:
                continue
            out.append(lang)
    return out


def repo_key(path: str) -> str:
    """A stable identity for the repository behind ``path`` (a checkout or any of its worktrees): the
    ``origin`` URL when there is one, else the main checkout's real path."""
    from common import git
    if not path or not os.path.isdir(path):
        return os.path.realpath(path or "")
    url = git.git(path, "remote", "get-url", "origin", check=False)
    if url.code == 0 and url.stdout.strip():
        return re.sub(r"\.git$", "", url.stdout.strip())
    common = git.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    if common.code == 0 and common.stdout.strip():
        return os.path.realpath(os.path.dirname(common.stdout.strip()))
    return os.path.realpath(path)


def language_key(text) -> str:
    """The language a learning is filed under: one of the names ``detect_languages`` gives a run, because a
    learning is read only by runs whose languages contain its key. The retrospective names the language freely
    ("javascript/react", "java / spring mockmvc", "react testing library"); filed under those names, 12 of the
    first store's 24 language learnings reached no run. A language's own name wins over a framework's; a name
    outside the list is kept as written."""
    words = re.findall(r"[a-z#+.]+", str(text or "").lower())
    for aliased in (False, True):
        for word in words:
            for lang, aliases in _LANG_ALIASES:
                if word == lang or (aliased and word in aliases):
                    return lang
    return " ".join(words)


def host_key(name) -> str:
    """One key per machine: the name's first label in lower case (``workstation.local`` and ``Workstation`` are one)."""
    return str(name or "").strip().lower().split(".")[0]


def host() -> str:
    """A stable name for this machine, the key of its ``environment`` learnings. On macOS that is the local host
    name the system configuration keeps, not ``socket.gethostname()``, which follows the network: one machine
    answered ``workstation.local`` on one network and ``Mac`` on another, so the 11 learnings keyed ``workstation.local``
    reached no agent once the name changed."""
    name = ""
    if sys.platform == "darwin":
        try:
            with open(_MAC_PREFERENCES, "rb") as fh:
                names = _mapping(_mapping(_mapping(plistlib.load(fh)).get("System")).get("Network")).get("HostNames")
            name = str(_mapping(names).get("LocalHostName") or "")
        except Exception:  # noqa: BLE001 - an unreadable preferences file leaves the network's name
            name = ""
    return host_key(name or socket.gethostname())


# ─────────────────────────────── evidence ─────────────────────────────────────
# ─────────────────────────────── store ────────────────────────────────────────
def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text).lower()))


def learning_id(text) -> str:
    """A short name for a learning, from its text, that a later learning cites to replace it."""
    return "L" + hashlib.sha1(_norm(text).encode("utf-8")).hexdigest()[:6]


def store(backend=None):
    """Where the learnings board is kept: the caller's ``backend`` (tests pass one), else Postgres when
    ``STORE_ENV`` is set, else wherever the blackboard keeps every board (``None``: it resolves its own)."""
    if backend is not None:
        return backend
    dsn = os.environ.get(STORE_ENV)
    if not dsn:
        return None
    from common import blackboard as bb
    return bb.postgres(dsn)


def _facts(kind: str, backend=None) -> list[dict]:
    from common import blackboard as bb
    return bb.read_facts(LEARNINGS_RUN, kind=kind, backend=store(backend))


def _post(by: str, kind: str, data: dict, backend=None) -> str:
    from common import blackboard as bb
    return bb.post_fact(LEARNINGS_RUN, by, kind, data, backend=store(backend))


def everything(*, backend=None) -> list[dict]:
    """Every live learning, newest first — retracted and duplicate texts dropped. This is the learning
    board the console shows for ``LEARNINGS_RUN``; ``lists`` narrows it to one run's. Each carries its ``id``
    and its ``origin``, the repository whose run learned it (for a learning recorded before origins were
    kept: the repository that run's own repository learnings name)."""
    facts = [_mapping(f.get("data")) | {"ts": f.get("ts")} for f in _facts(LEARNING_KIND, backend)]
    retracted = {_norm(f.get("text")) for f in facts if f.get("op") == "retract"}
    # Only learnings from before origins were kept name their run's repository this way: a later run also
    # records learnings it moved to other projects' lists.
    repo_of = {f.get("run"): f.get("key") for f in facts
               if f.get("scope") == "repo" and f.get("run") and "origin" not in f}
    seen, out = set(), []
    for f in sorted((f for f in facts if f.get("op") != "retract"), key=lambda f: -(f.get("ts") or 0)):
        norm = _norm(f.get("text"))
        if norm in retracted or norm in seen:
            continue
        seen.add(norm)
        origin = f["origin"] if "origin" in f else repo_of.get(f.get("run"))
        out.append(f | {"id": learning_id(f.get("text")), "origin": origin or ""})
    return out


def _list_of(learning: dict) -> tuple[str, str]:
    """The list a stored learning is on. Keys are read through the two functions that write them, so a learning
    filed under an earlier spelling of the machine's or the language's name is still on its list."""
    scope = str(learning.get("scope"))
    return scope, {"environment": host_key, "language": language_key}.get(scope, str)(learning.get("key"))


def lists(*, repo: str, languages: list[str], host_name: str, domain: str = "",
          backend=None) -> dict[tuple[str, str], list[dict]]:
    """A run's lists, each whole and newest first: its repository's, its product domain's, each of its languages',
    its machine's and the process one, in that order."""
    # A TypeScript project reads the JavaScript list too: React, Vite, Vitest and MUI rules are filed under javascript
    # (language_key), and a TypeScript React project read none of them (2026-11-21 review).
    langs = [language_key(x) for x in languages]
    if "typescript" in langs and "javascript" not in langs:
        langs.append("javascript")
    wanted = ([("repo", repo)] + ([("domain", domain)] if domain else [])
              + [("language", lang) for lang in dict.fromkeys(langs)]
              + [("environment", host_key(host_name)), ("process", "*")])
    out: dict[tuple[str, str], list[dict]] = {k: [] for k in wanted if k[1]}
    for f in everything(backend=backend):  # newest first
        if _list_of(f) in out:
            out[_list_of(f)].append(f)
    return out


def on_file(run_lists: dict, *, repo: str) -> str:
    """Lists as an agent reads them: every live learning with its id, so a new learning can name the ones it
    ``replaces``, each list with its limit, the project a learning came from when that is not this run's
    (a learning about one project that sits on a wider list belongs on that project's), and the roles and
    framework it names, which a learning that merges it carries."""
    out = []
    for (scope, key), items in run_lists.items():
        if not items:
            continue
        out.append(f"{scope if scope in ('repo', 'process') else scope + ' ' + key} list: {len(items)} on file, "
                   f"limit {LIMITS[scope]}")
        for f in items:
            origin = str(f.get("origin") or "")
            source = f" (from {os.path.basename(origin.rstrip('/'))})" if origin and origin != repo else ""
            roles = ", ".join(str(r) for r in _listed(f.get("roles")))
            marks = source + (f" [for {roles}]" if roles else "") + (f" [{f['framework']}]" if f.get("framework") else "")
            out.append(f"- {f.get('id')}{marks}: {f.get('text')}")
    return "\n".join(out)


def label(learning: dict) -> str:
    """One line for a board or prompt: ``[scope:key] text`` (a process learning has no key)."""
    scope = str(learning.get("scope") or "")
    key = "" if scope == "process" else str(learning.get("key") or "")
    return f"[{scope}{(':' + key) if key else ''}] {learning.get('text')}"


def digest(learnings: list) -> str:
    """Learnings as an agent's prompt lists them, each with its id first, so the agent can name those it applied
    (``note_use``)."""
    return "\n".join(f"- {(str(x['id']) + ' ') if x.get('id') else ''}[{x.get('scope')}{(':' + str(x.get('key'))) if x.get('scope') in ('language', 'domain') else ''}]"
                     f"{(' ' + {'works': 'WORKS:', 'fails': 'FAILS:', 'miss': 'MISSED:'}[x['kind']]) if x.get('kind') in KINDS else ''} "
                     f"{x.get('text')}" for x in learnings)


def over_limit(run_lists: dict) -> dict:
    """The lists with more learnings than their limit."""
    return {k: items for k, items in run_lists.items() if len(items) > LIMITS[k[0]]}


def due_for_merge(run_lists: dict, *, backend=None) -> dict:
    """The lists to send to the merging agent now: past their limit, and grown by at least half that limit since
    they were last sent. Six retrospectives that finished together each paid for a merge of the same two lists
    and three of the answers named learnings already merged (runs c2e30bd2 and five caught up with it); and a
    list an agent has read through and left a little long is not worth an agent again after every run."""
    sent: dict[str, float] = {}
    for f in _facts(MERGE_KIND, backend):
        for name in _listed(_mapping(f.get("data")).get("lists")):
            sent[str(name)] = max(sent.get(str(name), 0), float(f.get("ts") or 0))
    return {k: items for k, items in over_limit(run_lists).items()
            if sum(1 for f in items if float(f.get("ts") or 0) > sent.get(":".join(k), 0)) >= max(1, LIMITS[k[0]] // 2)}


def note_merge(run_lists: dict, *, by: str, backend=None) -> None:
    """Note that these lists are with the merging agent, or that its answer for them has just been recorded."""
    if run_lists:
        _post(by, MERGE_KIND, {"lists": [":".join(k) for k in run_lists]}, backend)


def fair_share(run_lists: dict, cap: int, count: int = 0) -> list[dict]:
    """The learnings that fit in ``cap`` characters of digest (and, with ``count``, at most that many), taken one
    from each list in turn (each list newest first), whole learnings only. Filled list by list, the repository's
    first, the cap cut the process list: agents on crm, crm-shape and minecraft read 0, 0 and 1 of its 15 rules, the
    ones meant for every run (2026-11-21). So the process list takes its turn first: a count smaller than the run's
    lists leaves out a list of one project, never the rules for every run."""
    queues = sorted((list(items) for items in run_lists.values() if items),
                    key=lambda q: str(q[0].get("scope")) != "process")
    picked: list[dict] = []
    size = 0
    for q in _turns(queues):  # one learning from each list in turn, until the lists, the cap or the count run out
        if count and len(picked) >= count:
            break
        x = q.pop(0)
        line = len(digest([x])) + 1
        if size + line > cap:
            q.clear()  # this list is done: a shorter learning of another list may still fit
            continue
        picked.append(x)
        size += line
    order = {id(x): n for n, x in enumerate(x for items in run_lists.values() for x in items)}
    return sorted(picked, key=lambda x: order[id(x)])


def _turns(queues: list[list]):
    """Each list that still has a learning, in turn, round after round, until none has."""
    while any(queues):
        for q in queues:
            if q:
                yield q


def is_for(learning: dict, role: str) -> bool:
    """Whether a learning is for agents of ``role``: it names that role, or names none (every learning recorded
    before roles were named is for every role)."""
    roles = _listed(learning.get("roles"))
    return not roles or role in roles


def _check_roles(roles) -> None:
    for role in roles:
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}: one of {', '.join(ROLES)}")


def _take(ranked: list[dict], limit: int, cap: int) -> list[dict]:
    """The first ``limit`` learnings of ``ranked`` whose digest fits in ``cap`` characters."""
    picked: list[dict] = []
    size = 0
    for x in ranked:
        if len(picked) >= limit:
            break
        line = len(digest([x])) + (1 if picked else 0)  # the newline before every line but the first
        if size + line <= cap:
            picked.append(x)
            size += line
    return picked


def brief_head(role: str) -> str:
    """The line above an agent's learnings, naming the role they were picked for."""
    action = ("For each applicable failure, construct the distinguishing fixture first. Check that its expected "
              "result is correct and that the wrong implementation would fail it. Then add ordinary cases."
              if role == "check-author" else
              "For an applicable lesson, carry its observable result into your work and verify it within your role.")
    return (f"WHAT EARLIER RUNS LEARNED, for you as the {role}. {action} Skip unrelated lessons. "
            "The current request, spec and checks take precedence. Each rule starts with its id:")


# The run's board: per agent session, the learnings it was handed and those it listed as applied.
USE_KIND = "learning_use"
APPLIED_FIELD = "learningsApplied"
APPLIED_TEXT = (f"In `{APPLIED_FIELD}`, list the ids (L…) of the learnings above that you applied in this work; an "
                "empty list when you applied none. Name only ids shown above.")


def asking_applied(schema: dict | None) -> dict:
    """The session's answer schema with ``learningsApplied`` added and required: an empty list is an answer."""
    base = copy.deepcopy(schema) if isinstance(schema, dict) else {
        "type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}
    base["properties"] = {**(base.get("properties") or {}),
                          APPLIED_FIELD: {"type": "array", "items": {"type": "string"},
                                          "description": "ids of the learnings shown to you that you applied"}}
    base["required"] = list(dict.fromkeys([*(base.get("required") or []), APPLIED_FIELD]))
    return base


def note_use(run: str, *, role: str, agent: str, given: list, structured, prompt: str = "", backend=None) -> dict:
    """Keep on the run's board what one agent session of ``role`` was handed and which of those it listed as
    applied, and the factory prompt that carried them (``prompt``, its template key: the prompt a proven learning
    is proposed for). "Applied" is only what the agent listed: an id it was not given, or anything not an id, is
    dropped; an answer without the list applied none."""
    from common import blackboard as bb
    given = list(dict.fromkeys(str(x) for x in _listed(given)))
    listed = _mapping(structured).get(APPLIED_FIELD)
    applied = [x for x in dict.fromkeys(str(y).strip() for y in _listed(listed)) if x in given]
    data = {"role": role, "agent": str(agent or ""), "prompt": str(prompt or ""), "given": given, "applied": applied}
    bb.post_fact(run, "harness", USE_KIND, data, backend=backend)
    return data


def usage(run: str, *, backend=None) -> dict[str, dict[str, list[str]]]:
    """Per role, every learning id its agents in this run were handed and every one they listed as applied, in
    the order first seen."""
    from common import blackboard as bb
    seen: dict[str, dict[str, dict[str, None]]] = {}
    for f in bb.read_facts(run, kind=USE_KIND, backend=backend):
        d = _mapping(f.get("data"))
        role = seen.setdefault(str(d.get("role") or ""), {"given": {}, "applied": {}})
        for part in ("given", "applied"):
            role[part].update(dict.fromkeys(str(x) for x in _listed(d.get(part))))
    return {r: {part: list(ids) for part, ids in parts.items()} for r, parts in seen.items()}


def handouts(repo: str, workdir: str = "", *, roles, tasks: list[str], domain: str | None = None,
             cap: int = BRIEF_CHARS, backend=None, context: str = "") -> list[dict[str, dict]]:
    """What an agent of each of ``roles`` is handed on each of ``tasks``, in order: per task, per role, ``text`` for
    its prompt and ``given``, the declaration the step passes the agent's session as its ``learningsGiven`` input
    (``{"role", "ids"}``): the worker that runs the agent records the use from that (``note_use``), never from the
    prompt's words. ``domain``: the run's product domain when the caller knows it, else the tree's; ``context`` names
    the run in a warning.

    The run's lists (this repository's, its product domain's, its languages', this machine's and the process one) are
    read once. Each role gets the learnings for it, at most ``PER_ROLE``, the most relevant to the task first, ranked
    in Postgres once for every task and role (``relevance.rank_each``): an item's implementer and its reviewer share a
    task, and a plan's check authors each have their own, which asked one at a time read the whole board and made an
    embedding request per check (2026-12-08 review). When semantic ranking is unavailable, shared task terms
    determine the order. A general briefing without a task uses ``fair_share``."""
    roles = tuple(roles)  # read more than once below: a generator would be spent by the check
    _check_roles(roles)
    if not roles or not tasks:
        return [{} for _ in tasks]
    tasks = [str(t or "") for t in tasks]
    run_lists = _run_lists(repo, workdir, domain, backend)
    if run_lists is None:
        return [{role: _handout(role, []) for role in roles} for _ in tasks]
    room = cap - max(len(brief_head(r)) for r in roles) - 1
    mine = {role: {k: [f for f in items if is_for(f, role)] for k, items in run_lists.items()} for role in roles}
    pool = list({id(f): f for lists_ in mine.values() for items in lists_.values() for f in items}.values())
    from common import blackboard as bb, relevance
    described = [task for task in tasks if task.strip()]
    ranked = relevance.rank_each(pool, described, backend=bb.backend_from_env(store(backend)),
                                 context=" ".join(filter(None, [context, f"roles {', '.join(roles)}"])))
    orders = iter(ranked if ranked is not None else relevance.lexical_orders(pool, described))
    result = []
    for task in tasks:
        if task.strip():
            order = next(orders)
            picks = {role: _take([x for x in order if is_for(x, role)], PER_ROLE, room) for role in roles}
        else:
            picks = {role: fair_share(mine[role], room, PER_ROLE) for role in roles}
        result.append({role: _handout(role, items) for role, items in picks.items()})
    return result


def _run_lists(repo: str, workdir: str, domain: str | None, backend) -> dict | None:
    """The run's lists (this repository's, its product domain's, its languages', this machine's and the process one),
    or None when the store cannot be read: that is logged, and the agent's prompt carries no learnings."""
    try:
        return lists(repo=repo_key(repo), languages=detect_languages(workdir or repo), host_name=host(),
                     domain=domain_of(workdir or repo) if domain is None else domain, backend=backend)
    except Exception as e:  # noqa: BLE001 - a learning store that cannot be read must never stop an agent
        log.error("learnings not read for %s, so this agent's prompt carries none: %s: %s", repo, type(e).__name__, e)
        return None


def _handout(role: str, learned: list[dict]) -> dict:
    return {"text": brief_head(role) + "\n" + digest(learned) if learned else "",
            "given": {"role": role, "ids": [str(f["id"]) for f in learned]}}


def given_by(declared) -> tuple[str, list[str]]:
    """The role and learning ids a step declared it handed an agent (``learningsGiven``, as ``handouts`` makes it):
    ("", []) when it declared none, or a role that is not one of ``ROLES``."""
    d = _mapping(declared)
    role, ids = str(d.get("role") or ""), [str(x) for x in _listed(d.get("ids")) if str(x).strip()]
    return (role, list(dict.fromkeys(ids))) if role in ROLES and ids else ("", [])


# ─────────────────────────────── proven learnings ─────────────────────────────
# On the learnings board: that a run's agents applied a learning (copied from the run's board by its
# retrospective, ``note_applied``), and that a learning was proposed as a change to a role prompt.
APPLIED_KIND, PROPOSED_KIND = "learning_applied", "learning_proposed"
# On the run's own board: each copy its retrospective made, so a retried retrospective copies nothing twice.
COPIED_KIND = "learning_applied_copied"
# A learning agents listed as applied in this many distinct runs is proposed for the prompts that carried it.
PROVEN_RUNS = 2


def note_applied(run: str, *, run_backend=None, backend=None) -> list[str]:
    """Copy onto the learnings board each learning this run's agents listed as applied, with the role and the
    prompt of each agent that did: how many runs applied a learning is then read from one board, not from every
    run's. What is already copied for this run is not copied again (a retried retrospective)."""
    from common import blackboard as bb
    uses: dict[str, dict[tuple, None]] = {}
    for f in bb.read_facts(run, kind=USE_KIND, backend=run_backend):
        d = _mapping(f.get("data"))
        for lid in _listed(d.get("applied")):
            uses.setdefault(str(lid), {})[(str(d.get("role") or ""), str(d.get("prompt") or ""))] = None
    # What this run copied already is kept on the run's own board (``COPIED_KIND``): read from the learnings board, it
    # was every run's copies ever, a set that only grows, read in full by every retrospective (2026-12-08 review).
    done: dict[str, set] = {}
    for f in bb.read_facts(run, kind=COPIED_KIND, backend=run_backend):
        d = _mapping(f.get("data"))
        done.setdefault(str(d.get("id")), set()).update(_use_keys(d))
    for lid, used in uses.items():
        new = [u for u in used if u not in done.get(lid, set())]
        if new or lid not in done:
            data = {"id": lid, "run": run, "uses": [{"role": r, "prompt": p} for r, p in new]}
            _post(f"retrospective:{run}", APPLIED_KIND, data, backend)
            bb.post_fact(run, "harness", COPIED_KIND, data, backend=run_backend)
    return list(uses)


def _use_keys(applied: dict) -> list[tuple]:
    return [(str(u.get("role") or ""), str(u.get("prompt") or "")) for u in map(_mapping, _listed(applied.get("uses")))]


def proven(*, backend=None) -> list[dict]:
    """The live learnings agents listed as applied in at least ``PROVEN_RUNS`` distinct runs and never proposed,
    the most runs first. Each carries the ``runs`` that applied it, the ``uses`` (role and prompt of each agent
    that did) and those ``prompts``. One pass over the facts: each learning's runs and uses are sets."""
    # A global role prompt has no repository, language, host or domain filter.
    live = {f["id"]: f for f in everything(backend=backend) if f.get("scope") == "process"}
    proposed = {str(_mapping(f.get("data")).get("id")) for f in _facts(PROPOSED_KIND, backend)}
    runs: dict[str, set] = {}
    uses: dict[str, dict[tuple, None]] = {}
    for f in _facts(APPLIED_KIND, backend):
        d = _mapping(f.get("data"))
        lid = str(d.get("id"))
        runs.setdefault(lid, set()).add(str(d.get("run")))
        uses.setdefault(lid, {}).update(dict.fromkeys(_use_keys(d)))
    out = [live[lid] | {"runs": sorted(r), "uses": [{"role": ro, "prompt": p} for ro, p in uses[lid]],
                        "prompts": sorted({p for _, p in uses[lid] if p})}
           for lid, r in runs.items() if lid in live and lid not in proposed and len(r) >= PROVEN_RUNS]
    return sorted(out, key=lambda x: (-len(x["runs"]), float(x.get("ts") or 0)))


def mark_proposed(learning: dict, *, run: str, branch: str, backend=None) -> None:
    """Note that ``learning`` was proposed (by ``run``'s retrospective, on ``branch``), or needs no proposal
    (``branch`` "": every prompt it would change already carries it): either way it is never proposed again."""
    _post(f"retrospective:{run}", PROPOSED_KIND, {"id": learning.get("id"), "text": learning.get("text"),
                                                  "roles": _listed(learning.get("roles")),
                                                  "runs": _listed(learning.get("runs")), "uses": _listed(learning.get("uses")),
                                                  "run": run, "branch": branch}, backend)


def is_proposed(lid: str, *, backend=None) -> bool:
    """Whether any retrospective has marked learning ``lid`` proposed."""
    return any(str(_mapping(f.get("data")).get("id")) == str(lid) for f in _facts(PROPOSED_KIND, backend))


def proposed_by(run: str, *, backend=None) -> dict | None:
    """The learning ``run``'s retrospective proposed on a branch, as it was proposed (None when it proposed none)."""
    mine = [d for d in (_mapping(f.get("data")) for f in _facts(PROPOSED_KIND, backend))
            if d.get("run") == run and d.get("branch")]
    return mine[-1] if mine else None


# ─────────────────────────────── evidence ─────────────────────────────────────
def _short(v, n: int = 240) -> str:
    return str(v or "").strip()[:n]


def evidence(run: str, wf: dict, *, failures: list | None = None, backend=None) -> dict:
    """What actually happened in a finished swarm run, compact enough for one prompt: its outcome, every
    item's attempts (rung, cause, the review's notes, blockers), waits, smoke breaks, which checks failed
    in which round, the verification rulings, permission requests, the architect's tie-breaks, the
    people's steering, the board's lessons, and why engine tasks failed."""
    from common import blackboard as bb, team_board
    wf, out = _mapping(wf), _mapping(_mapping(wf).get("output"))
    facts = lambda kind: [_mapping(f.get("data")) for f in bb.read_facts(run, kind=kind, backend=backend)]  # noqa: E731
    rungs: dict[str, list] = {}
    for d in facts("dispatch"):
        rungs.setdefault(str(d.get("item")), []).append(
            {"round": d.get("round"), "rung": d.get("rung"), "why": _short(d.get("rungReason"), 160)})
    items: dict[str, dict] = {}
    for d in facts("swarm_report"):
        iid = str(d.get("item"))
        items.setdefault(iid, {"id": iid, "kind": d.get("kind"), "attempts": []})["attempts"].append({
            "round": d.get("round"), "attempt": d.get("attempt"), "rung": d.get("rung"), "done": d.get("done"),
            "accepted": d.get("accepted"), "cause": d.get("cause") or "", "summary": _short(d.get("summary")),
            "review": _short(d.get("reviewNotes")), "blockers": [_short(b, 160) for b in _listed(d.get("blockers"))][:3]})
    board = team_board.fold_board(run, backend=backend)
    for iid, it in (board.get("items") or {}).items():
        entry = items.setdefault(str(iid), {"id": str(iid), "kind": it.get("kind"), "attempts": []})
        entry["state"], entry["reason"] = it.get("state"), _short(it.get("reason"))
        entry["rungs"] = rungs.get(str(iid), [])
    checks = []
    for t in _listed(wf.get("tasks")):
        ref = str(_mapping(t).get("referenceTaskName") or "")
        if ref.startswith(("measure", "remeasure")) and t.get("status") == "COMPLETED" \
                and not _mapping(t.get("outputData")).get("skipped"):  # skipped: nothing measured (swarm_measure)
            res = _listed(_mapping(t.get("outputData")).get("results"))
            red = [{"id": r.get("id"), "exit": r.get("exitCode"), "stalled": r.get("stalled"),
                    "output": _short(r.get("output"), 300)} for r in map(_mapping, res) if r.get("exitCode") != 0 and not r.get("unmeasured")]
            checks.append({"step": ref, "checks": len(res), "failing": red[:8]})
    human = [{"target": d.get("target"), "text": _short(d.get("text"), 300), "by": d.get("by")}
             for d in board.get("directives") or [] if str(d.get("by") or "").startswith("human")]
    return {
        "run": run, "status": wf.get("status") or "", "verdict": out.get("verdict") or "",
        # What the run was asked to do: a learning that only repeats it is not a lesson (prompt_context shows it apart).
        "request": _short(_mapping(wf.get("input")).get("description"), 3000),
        "report": _short(out.get("report") or out.get("assessment") or wf.get("reasonForIncompletion"), 2500),
        "spendUsd": out.get("spendUsd"), "rounds": out.get("rounds"), "phases": out.get("phases"),
        "verification": out.get("verification"),
        # Per role, the learnings this run's agents were handed and those they listed as applied (``note_use``):
        # before the long parts, so the prompt's cut never drops it.
        "learningsUsed": usage(run, backend=backend),
        "items": list(items.values())[:40],
        "checksByRound": checks[-12:],
        "waits": [{"item": d.get("item"), "on": d.get("on")} for d in facts("swarm_wait")][-15:],
        "smokeBreaks": [{"item": d.get("item"), "round": d.get("round"), "output": _short(d.get("output"), 300)}
                        for d in facts("swarm_smoke") if d.get("ok") is False][-8:],
        "verificationRulings": [_mapping(d) for d in facts("swarm_gate_rulings")][-3:],
        "permissionRequests": [{"what": _short(d.get("what") or d.get("path") or d.get("host"), 160),
                                "why": _short(d.get("why"), 200)} for d in facts("permission_request")][-10:],
        "permissionDecisions": [{"decision": d.get("decision"), "by": d.get("by")}
                                for d in facts("permission_decision")][-10:],
        "architectDecisions": [{"question": _short(d.get("question"), 200), "decision": _short(d.get("decision"), 300)}
                               for d in facts("decision")][-8:],
        "humanSteering": human[-15:],
        "boardLessons": [_short(x.get("text")) for x in team_board.live_lessons(board.get("lessons") or [])][-12:],
        "testTime": [_mapping(d) for d in facts("test_time")][-4:],
        "taskFailures": _listed(failures)[:15],
        **({"qa": qa} if (qa := _qa_evidence(facts)) else {}),
        **({"product": pr} if (pr := _product_evidence(facts)) else {}),
    }


def _product_evidence(facts) -> dict | None:
    """What a product run did (common/product.py), from the facts its tasks post: what kind of product it decided it
    is, each round's decisions and why, the bar and the roadmap it handed over. None for any other run."""
    plans = facts("product_plan")
    if not plans:
        return None
    plan, rounds = plans[-1], facts("product_round")
    return {
        "domain": plan.get("domain"), "kind": plan.get("kind"), "summary": _short(plan.get("summary"), 600),
        "rounds": [{"round": d.get("round"), "next": "hand over" if d.get("stop") else "another round",
                    "why": _short(d.get("why"), 300), "spentUsd": d.get("spentUsd"), "bar": _listed(d.get("bar"))[:8],
                    "roadmap": _listed(d.get("roadmap"))[:8],
                    "decisions": [{"finding": x.get("finding"), "taken": x.get("taken"), "why": _short(x.get("why"), 200)}
                                  for x in map(_mapping, _listed(d.get("decisions")))][:15]}
                   for d in rounds],
    }


def _qa_evidence(facts) -> dict | None:
    """What a QA run did (common/qa.py), from the facts its three tasks post: the suites that ran and why the
    others did not, the risk map, each finding with the technique that found it and its cause in the code,
    the tests that could not be run or did not reproduce, and the charters a later round added, which is what
    the first plan missed. None for a build run."""
    plans = facts("qa_plan")
    if not plans:
        return None
    plan, rounds = plans[-1], facts("qa_round")
    results: dict[str, dict] = {}
    for d in rounds:
        for r in _listed(d.get("results")):
            results[str(_mapping(r).get("id"))] = _mapping(r)  # a reworked test replaces its earlier self
    def brief(r: dict) -> dict:
        return {"id": r.get("id"), "suite": r.get("suite"), "technique": r.get("technique"), "status": r.get("status"),
                "runs": r.get("runsText"), "round": r.get("round"), "requirement": _short(r.get("requirement"), 200),
                "observed": _short(r.get("observed"), 300), "minimal": _short(r.get("minimal"), 200),
                "rootCause": r.get("rootCause"), "challenge": _short(r.get("challenge"), 200), "ruling": _short(r.get("ruling"), 200)}
    found = [r for r in results.values() if r.get("status") in ("confirmed", "intermittent", "disputed")]
    weak = [r for r in results.values() if r.get("status") in ("unrunnable", "not_reproduced", "withdrawn")]
    return {
        "suitesRun": plan.get("suitesRun"), "suitesNotRun": plan.get("suitesNotRun"), "target": plan.get("target") or "",
        "app": plan.get("app"), "toolNotes": _listed(plan.get("notes"))[:8], "keptTests": plan.get("kept"),
        "riskMap": [{"id": r.get("id"), "class": r.get("class"), "risk": r.get("risk"), "hypothesis": _short(r.get("hypothesis"), 200)}
                    for r in map(_mapping, _listed(plan.get("risks")))][:15],
        "chartersPlanned": _listed(plan.get("charters"))[:20],
        "chartersAddedByLaterRounds": [{"id": c.get("id"), "title": c.get("title"), "from": c.get("from")}
                                       for d in rounds for c in map(_mapping, _listed(d.get("next")))][:20],
        "findings": [brief(r) for r in found][:20],
        "testsThatWereWrong": [{"id": r.get("id"), "status": r.get("status"), "why": _short(r.get("problem") or r.get("ruling"), 240)}
                               for r in weak][:12],
        "testsPassed": sum(1 for r in results.values() if r.get("status") == "passed"),
        "signalsOnPassingTests": [_short(s, 240) for d in facts("qa_measure") for s in _listed(d.get("signals"))][-10:],
    }


QA_SECTION = """THIS WAS A QA RUN, not a build: a team tested code that already exists and changed nothing. `qa` in the evidence holds what it did: the suites that ran and why the others did not, the risk map, each finding with the technique that found it and its cause in the code, intermittent tests, the tests that were wrong, and `chartersAddedByLaterRounds` (what the first plan missed). Record learnings of TWO kinds.

1. About TESTING this repository and stack, for the next QA run: how the app is prepared and started and what that needed; what was flaky and why; which technique found bugs here and which found nothing; what the first risk map missed and where it should have looked; why a test was wrong. Scope `repo` for this codebase, `environment` for a tool or sandbox fact of this machine, `process` for how a QA team should plan, chase or challenge in any project.

2. About BUILDING, for EVERY team that builds anything: ONE rule per CLASS of defect found, written so that a builder avoids it (kind `miss`). State the mechanism and the rule ("acknowledge a write only after it is on disk: a timer that batches writes loses acknowledged data on a crash"). A class any project can have (a field with no label, text below AA contrast, no visible focus, a lost update between two writers, an error swallowed into a 500) is a rule for everyone: file it under `language` when it is about that language, else `process`, with this project as its example, never under `repo`. Do not list this repository's current defects or their lines: the report has them, and they are stale the day they are fixed.

Do not copy the findings: they are in the report. Record what a future team should do differently.

"""


PRODUCT_SECTION = """THIS WAS A PRODUCT RUN: a team decided what should be built for a request and why. It researched the users and the market, set a measurable bar, sketched the experience, used the product where one existed, and handed over a brief, a bar, mocks and a roadmap in `product/`. It built and tested nothing. `product` in the evidence holds its domain, each round's decisions and why, and what it handed over. Record learnings of TWO kinds.

1. About THIS KIND OF PRODUCT, scope `domain` (filed under the product's domain, for example crm): what its users really need, which journeys and thresholds matter, which ideas the evidence rejected, what the first plan missed. The next product run of the same kind, on any repository, starts from these.

2. About HOW A PRODUCT TEAM SHOULD WORK, scope `process`: how to research, set a bar, sketch, write a roadmap a build team can take, and when to hand over. Never something about one product's domain.

Do not copy the decision log: it is in the repository. Record what a future product team should do differently.

"""


def happened(ev: dict) -> bool:
    """Whether a run did anything worth a retrospective: an item ran, a check ran, or it failed with a reason."""
    return bool(ev.get("items") or ev.get("checksByRound") or ev.get("taskFailures") or ev.get("report") or ev.get("qa")
                or ev.get("product"))


def claimed(run: str, *, backend=None) -> bool:
    """Whether this run's retrospective already ran or is running."""
    from common import blackboard as bb
    return any(bb.read_facts(run, kind=k, backend=backend) for k in (RETRO_KIND, CLAIM_KIND))


def needing_retrospective(runs: list[dict], is_claimed) -> list[str]:
    """Of finished swarm runs (Conductor search rows), the ids whose retrospective never started: the run was
    stopped from the Conductor UI or CLI, or its worker died before the end. Running runs are skipped."""
    done = ("COMPLETED", "FAILED", "TERMINATED", "TIMED_OUT")
    out = []
    for r in runs:
        r = _mapping(r)
        wid = str(r.get("workflowId") or "")
        if wid and r.get("status") in done and str(r.get("workflowType") or "swarm") in RUN_TYPES and not is_claimed(wid):
            out.append(wid)
    return out


# ─────────────────────────────── the agent's answer ──────────────────────────
def prompt_context(ev: dict, *, languages: list[str], host_name: str, prior: str = "") -> dict:
    """The values of the ``retrospective`` prompt's placeholders."""
    return {"verdict": ev.get("verdict") or ev.get("status") or "unknown",
            "languages": ", ".join(languages) or "unknown", "host": host_name,
            "priorSection": f"Learnings on file for the lists this run reads:\n{prior}\n\n" if prior else "",
            "qaSection": QA_SECTION if ev.get("qa") else PRODUCT_SECTION if ev.get("product") else "",
            "request": str(ev.get("request") or "(not recorded)"),
            "evidence": json.dumps({k: v for k, v in ev.items() if k != "request"}, default=str)[:30000]}


SCHEMA = {
    "type": "object",
    "properties": {
        "learnings": {"type": "array", "items": {"type": "object", "properties": {
            "scope": {"type": "string", "enum": list(SCOPES)},
            "language": {"type": "string", "description": "for scope language: the language's own name (go, java, "
                         "javascript, typescript, python, rust, ruby, csharp), not a framework's"},
            "text": {"type": "string"},
            "evidence": {"type": "string"},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            # What a later run does with it: repeat it (works), avoid it (fails), or handle what was missed (miss).
            "kind": {"type": "string", "enum": ["works", "fails", "miss"]},
            "replaces": {"type": "array", "items": {"type": "string"}, "description": "ids of the learnings on "
                         "file that this one merges and replaces (L…); leave out for a new learning"},
            "roles": {"type": "array", "items": {"type": "string", "enum": list(ROLES)}, "description": "the agents "
                      "who can act on it; empty when every role can"},
            "framework": {"type": "string", "description": "the framework or build tool it is about (react, spring, "
                          "gradle, pytest); empty when none"},
            # The checks a new learning must pass (``refusal``): answered for each one, so none is skipped.
            "repeats": {"type": "string", "description": "the id (L…) of a learning on file that already says this; "
                        "empty when none. One that this corrects or sharpens goes in replaces instead"},
            "audience": {"type": "string", "enum": ["agent", "operator"], "description": "who acts on it: an agent "
                         "in a run, or the person who starts runs and runs the factory"},
            "restates": {"type": "boolean", "description": "true when the rule is something the run's request asked "
                         "for, not something the run learned"},
            "conflicts": {"type": "string", "description": "the instruction of an agent's prompt this contradicts, "
                          "quoted; empty when none"},
        }, "required": ["scope", "kind", "text", "evidence", "roles", "repeats", "audience", "restates", "conflicts"]}},
        "summary": {"type": "string", "description": "at most three sentences"},
    },
    "required": ["summary", "learnings"],
}
# The merging agent writes no new lesson, so it answers none of a new learning's checks.
MERGE_SCHEMA = copy.deepcopy(SCHEMA)
MERGE_SCHEMA["properties"]["learnings"]["items"]["required"] = ["scope", "kind", "text", "evidence", "replaces"]
for _check in ("repeats", "audience", "restates", "conflicts"):
    del MERGE_SCHEMA["properties"]["learnings"]["items"]["properties"][_check]


def untangle(payload) -> dict:
    """Recover a retrospective whose StructuredOutput call was mangled (the properties emitted as tagged
    text inside ONE string), which the validator rejects for lacking 'learnings' (run a062184f)."""
    from common import structured_output
    return structured_output.untangle(payload, SCHEMA)


def substantive(learnings) -> list[dict]:
    """The learnings worth recording: a known scope and a text long enough to be actionable."""
    return [x for x in (_mapping(r) for r in _listed(learnings))
            if str(x.get("scope") or "") in SCOPES and len(str(x.get("text") or "").strip()) >= MIN_LEARNING_CHARS]


def salvage(candidates: list) -> dict:
    """The retrospective to record from everything the agent produced: the accepted structured output first,
    then every payload the validator rejected, newest first, each untangled. The first candidate carrying a
    substantive learning wins, so a placeholder sent to satisfy the validator never replaces the real one."""
    seen: list[dict] = []
    for raw in candidates:
        x = untangle(raw)
        if not isinstance(x.get("learnings"), list):
            continue
        if substantive(x["learnings"]):
            return x
        seen.append(x)
    return seen[0] if seen else {}


_GIVING_UP = re.compile(r"(cannot (?:run|launch|be installed|be run)|not installed|(?:is|are) unavailable|is not available|"
                        r"do not assume|treat .* as unrunnable|is blocked|denies|not writable|unrunnable)", re.I)
_WAY_THROUGH = re.compile(r"(\binstead\b|\buse\b|\bvia\b|\bworks\b|\bworked\b|workaround|install(?:ed|ing)? .* under|"
                          r"\brun it\b|\bso run\b|repo-local|\.cc-cache|on the host)", re.I)


def defeatist(text: str) -> bool:
    """A learning that records a limit without the way past it ("Chromium is not installed, treat browser checks
    as unrunnable") told every later planner to stop at the wall the team was there to get over (runs 806e18ba to
    7601683b). Such a text is not recorded."""
    t = str(text or "")
    return bool(_GIVING_UP.search(t)) and not _WAY_THROUGH.search(t)


# Advice for the person who starts runs and runs the factory, not for an agent in a run: "When starting a run, do
# not point intake at a Jira link" sat in every later agent's prompt, though no agent chooses its run's link (run
# 2158a554's learning, 2026-12-07 audit).
# These patterns back up the agent's own answers (``audience``, ``conflicts``): retrospectives recorded before the
# schema asked, and an agent that answers "agent" or "" for advice like this, still have their words checked.
_FOR_OPERATOR = re.compile(r"""\b(
      when\ (starting|launching)\ (a|the)\ run      # how to start a run: the operator starts runs
    | point\ (the\ )?intake\ at                     # which link to give intake: the operator gives it
    | the\ operator                                  # addressed to the operator by name
    | restart\ (the\ )?(workers|console|fleet)      # running the factory itself
    | make\ (workers|console)
)\b""", re.I | re.X)
# What the role prompts forbid: an item's reviewer and implementer never run the acceptance checks (the harness
# does, after the round). "Require the item to show the actual check command returning green" (run 9e520003's
# learning) contradicted the review prompt, and the next run's review accepted by reading for 7 rounds anyway.
_AGAINST_PROMPTS = re.compile(r"""\b(
      (do\ not|don't|never)\ (let|have)\ (the\ )?review\w*\ accept\w*[^.;]{0,40}\breading
                    # "never let the review accept by reading": a review accepts on the code it reads
    | require\ (the\ item|the\ implementer|it)\ to\ (show|run)[^.;]{0,60}\b(checks?|tests?)\b
                    # "require the item to show the check green": the harness runs checks, not the item
    | (reviewers?|reviews?|implementers?)\ (must|should)\ (run|re-?run|execute)[^.;]{0,30}\b(checks?|tests?|suites?)\b
                    # "reviewers must run the tests": the review prompt forbids running them
)""", re.I | re.X)
# A rule about one codebase says so; filed on a list every project reads, it is filed under the repository instead.
_ONE_REPO = re.compile(r"\b(in|of|for|on) this (repo|repository|codebase|project)\b", re.I)
_LEARNING_ID = re.compile(r"\bL[0-9a-f]{6}\b")


def refusal(learning: dict, *, on_file) -> str:
    """Why a new learning is not recorded, or "" when it is worth keeping. It is refused when it repeats a learning
    on file (one it names in ``repeats``, or one it cites without replacing it), is advice for the operator rather
    than an agent, only restates the run's request, contradicts an agent's prompt, or records a limit without the
    way past it (``defeatist``). The retrospective answers each check for each learning (``SCHEMA``); the words
    of the learning are checked too. In 32 learnings on file, 3 repeated others (one repeated a learning on that
    retrospective's own list), 2 were for the operator or against a prompt and 2 restated the request (2026-12-07)."""
    x = _mapping(learning)
    text, ev = str(x.get("text") or ""), str(x.get("evidence") or "")
    if defeatist(text):
        return "a limit without the way past it"
    repeats = str(x.get("repeats") or "").strip()
    cited = set(_LEARNING_ID.findall(f"{text} {ev}")) & set(on_file) - {str(i).strip() for i in _listed(x.get("replaces"))}
    if repeats or cited:
        return f"repeats {repeats or ', '.join(sorted(cited))}, on file"
    if str(x.get("audience") or "").strip().lower() == "operator" or _FOR_OPERATOR.search(text):
        return "advice for the operator, not for an agent in a run"
    if x.get("restates") is True or str(x.get("restates")).strip().lower() == "true":
        return "restates the run's request"
    if str(x.get("conflicts") or "").strip() or _AGAINST_PROMPTS.search(text):
        return "contradicts an agent's prompt" + (f": {str(x.get('conflicts')).strip()[:200]}"
                                                    if str(x.get("conflicts") or "").strip() else "")
    return ""


def record(learnings: list, *, repo: str, languages: list[str], host_name: str, run: str, merge_only: bool = False,
           domain: str = "", refused: list | None = None, backend=None) -> list[dict]:
    """Append each learning to the shared store under its scope key; skip exact repeats and any learning not worth
    keeping (``refusal``: each refused one is added to ``refused`` with its reason). A learning about one codebase
    filed on a list every project reads ("in this repository") is filed under the repository.

    A learning that ``replaces`` learnings on file carries them forward: it is recorded first, and only then is
    each one it names withdrawn, so a lesson leaves a list only when the learning carrying it is on file. One
    that cannot be recorded (longer than ``MERGED_CHARS``, or a repeat) withdraws nothing.

    A retrospective's own learning replaces only learnings on the list it joins (its run's evidence corrected
    them); one it names on another list stays there, because a correction for this repository is no reason for
    every other project to lose a rule. Moving a learning between lists is the job of the pass that only
    shortens lists, ``merge_only``. There a learning with scope ``repo`` is filed under the repository its
    originals came from (none, or more than one: not recorded), which is how a learning about one project leaves
    a list every project reads; two learnings of one answer may name the same original (its project's part
    moves, its general rule merges); a learning that replaces nothing is not recorded (that agent adds no lesson
    of its own), nor is one naming a learning no longer on file (another retrospective has merged that list
    since this one read it)."""
    facts = [_mapping(f.get("data")) for f in _facts(LEARNING_KIND, backend)]
    existing = {(f.get("scope"), f.get("key"), _norm(f.get("text"))) for f in facts}
    # A withdrawn text is never read again, so a learning written in those words would be recorded and unread,
    # and a merge in those words would take the learnings it replaces with it.
    withdrawn = {_norm(f.get("text")) for f in facts if f.get("op") == "retract"}
    on_file_now = {f["id"]: f for f in everything(backend=backend)}
    written = []
    for x in substantive(learnings):
        scope, text = str(x.get("scope") or "").strip(), str(x.get("text") or "").strip()
        if not merge_only:
            why = refusal(x, on_file=on_file_now)
        elif defeatist(text):
            why = "a limit without the way past it"
        else:
            why = ""  # the merging agent writes no new lesson, so it answers none of the checks
        if not why and not str(x.get("evidence") or "").strip():
            why = "no observation given as evidence"
        if why:
            if refused is not None:
                refused.append({"text": whole_sentences(text, 600), "scope": scope, "reason": why})
            continue
        if _norm(text) in withdrawn:
            continue
        if not merge_only and scope != "repo" and _ONE_REPO.search(text):
            log.info("learning filed under %s says it is about one codebase, so it is filed under the repository "
                     "%s: %s", scope, repo, text[:120])
            scope = "repo"
        named = list(dict.fromkeys(str(i).strip() for i in _listed(x.get("replaces")) if str(i).strip()))
        replaced = [on_file_now[i] for i in named if i in on_file_now]
        if merge_only and (not named or len(replaced) != len(named)):
            continue
        home = repo
        if merge_only and scope == "repo":
            homes = {str(f.get("key") if f.get("scope") == "repo" else f.get("origin") or "") for f in replaced}
            if len(homes) != 1 or "" in homes:
                continue
            home = homes.pop()
        of_language = {language_key(f.get("key")) for f in replaced if f.get("scope") == "language"}
        lang = (language_key(x.get("language")) or (of_language.pop() if len(of_language) == 1 else "")
                or (languages[0] if languages else ""))
        key = {"repo": home, "environment": host_key(host_name), "language": lang, "process": "*", "domain": domain}[scope]
        if scope in ("language", "domain") and not key:
            continue
        if not merge_only:
            replaced = [f for f in replaced if _list_of(f) == (scope, key)]
        sig = (scope, key, _norm(text))
        if sig in existing or (replaced and len(text) > MERGED_CHARS):
            continue
        existing.add(sig)
        # ``origin``: the repository whose run learned it; for a learning moved to a repository, that repository;
        # for a rule merged in the list-shortening pass, none (it is no one project's, so it is never moved to one).
        data = {"scope": scope, "key": key, "text": whole_sentences(text, 600), "evidence": whole_sentences(str(x.get("evidence") or ""), 600),
                **({"kind": str(x.get("kind"))} if str(x.get("kind") or "") in KINDS else {}),
                "confidence": str(x.get("confidence") or "medium"), "run": run,
                "origin": "" if merge_only and scope != "repo" else home}
        if replaced:
            data["merges"] = [f["id"] for f in replaced]
        # Only when named, so a learning without them is stored byte for byte as before, on files and in Postgres.
        # A merged rule is for the roles of what it carries, every role if any of those was.
        roles = [r for r in dict.fromkeys(re.sub(r"[\s_]+", "-", str(r).strip().lower())
                                          for r in _listed(x.get("roles"))) if r in ROLES]
        if not roles and replaced and all(_listed(f.get("roles")) for f in replaced):
            roles = [r for r in ROLES if any(r in _listed(f.get("roles")) for f in replaced)]
        framework = re.sub(r"[^a-z0-9.+#-]+", "-", str(x.get("framework") or "").strip().lower()).strip("-")
        data |= ({"roles": roles} if roles else {}) | ({"framework": framework} if framework else {})
        _post(f"retrospective:{run}", LEARNING_KIND, data, backend)
        for f in replaced:
            # Kept word for word (and moved): the newer copy is the one read. Named by an earlier learning of
            # this answer: already withdrawn.
            if _norm(f.get("text")) not in withdrawn | {_norm(text)}:
                retract(f.get("text"), by=f"retrospective:{run}", into=learning_id(text), backend=backend)
                withdrawn.add(_norm(f.get("text")))
        written.append(data)
    return written


def retract(text: str, *, by: str, into: str = "", backend=None) -> str:
    """Withdraw a learning everywhere: a later run or a human found it wrong, or the learning ``into`` now
    carries it (a merge). The withdrawn learning stays in the store's history."""
    data = {"op": "retract", "text": str(text)} | ({"into": into} if into else {})
    return _post(by, LEARNING_KIND, data, backend)


# ─────────────────────────────── the store ────────────────────────────────────
# One row per learning ever recorded (the newest fact for its words), with whether it is still read (``live``)
# and, when it is not, when it was withdrawn and which learning carries it now. ``id`` and ``live`` follow
# ``learning_id`` and ``everything``: the same words, lower-cased and reduced to letters and digits.
VIEW_SQL = f"""
CREATE EXTENSION IF NOT EXISTS pgcrypto;
DROP VIEW IF EXISTS learnings;
CREATE VIEW learnings AS
WITH fact AS (
  SELECT (j->>'ts')::double precision AS ts, j->>'author' AS author, j->'data' AS d,
         btrim(regexp_replace(lower(j->'data'->>'text'), '[^a-z0-9]+', ' ', 'g')) AS words
  FROM (SELECT convert_from(body, 'UTF8')::jsonb AS j FROM swarm_blackboard
        WHERE cid = '{LEARNINGS_RUN}' AND kind = '{LEARNING_KIND}') AS f
), withdrawn AS (
  SELECT DISTINCT ON (words) words, ts, author, d->>'into' AS merged_into
  FROM fact WHERE d->>'op' = 'retract' ORDER BY words, ts DESC
)
SELECT DISTINCT ON (f.words)
       'L' || left(encode(digest(f.words, 'sha1'), 'hex'), 6) AS id,
       f.d->>'scope' AS scope, f.d->>'key' AS list, f.d->>'text' AS text, f.d->>'evidence' AS evidence,
       f.d->>'confidence' AS confidence, f.d->>'run' AS run, f.d->>'origin' AS origin, f.d->'merges' AS merges,
       f.d->'roles' AS roles, f.d->>'framework' AS framework,
       to_timestamp(f.ts) AS recorded_at, w.words IS NULL AS live,
       to_timestamp(w.ts) AS withdrawn_at, w.author AS withdrawn_by, w.merged_into
FROM fact AS f LEFT JOIN withdrawn AS w USING (words)
WHERE f.d->>'op' IS DISTINCT FROM 'retract'
ORDER BY f.words, f.ts DESC;
"""


def to_postgres(dsn: str, *, source=None) -> dict:
    """Copy the learnings board into the Postgres database at ``dsn``, every fact byte for byte, and create the
    ``learnings`` view there. ``source`` is the store they are in now (default: the blackboard's). Run it before
    setting ``STORE_ENV``, so no run reads an empty store; it copies nothing twice, so it can be run again."""
    from common import blackboard as bb
    src, dst = bb.backend_from_env(source), bb.postgres(dsn)
    keys = src.list(f"facts/{LEARNINGS_RUN}/")
    there = set(dst.list(f"facts/{LEARNINGS_RUN}/"))
    for key in keys:
        if key not in there:
            dst.put(key, src.get(key))
    dst.execute(VIEW_SQL)
    return {"facts": len(keys), "copied": len(set(keys) - there), "live": len(everything(backend=dst))}


def store_info() -> dict:
    """Where the learnings are kept and how many are read, for the console. Never the connection string: it
    can hold a password."""
    from common import blackboard as bb
    try:
        if os.environ.get(STORE_ENV):
            from psycopg.conninfo import conninfo_to_dict
            at = conninfo_to_dict(os.environ[STORE_ENV])
            where = f"Postgres database {at.get('dbname') or ''} on {at.get('host') or 'localhost'}:{at.get('port') or 5432}"
        else:
            be = bb.backend_from_env()
            where = (f"files under {os.path.abspath(be.root)}" if hasattr(be, "root")
                     else f"the blackboard's store ({type(be).__name__.strip('_').removesuffix('Backend')})")
        return {"ok": True, "where": where, "live": len(everything())}
    except Exception as e:  # noqa: BLE001 - the settings page says the store cannot be read rather than not rendering
        return {"ok": False, "where": "", "detail": f"{type(e).__name__}: {e}"}


def retract_id(lid: str, *, by: str, backend=None) -> str:
    """Withdraw the live learning with id ``lid``; returns its text ("" when none is live with that id)."""
    found = next((f for f in everything(backend=backend) if f.get("id") == str(lid).strip()), None)
    if found:
        retract(found.get("text"), by=by, backend=backend)
    return str(found.get("text")) if found else ""


USAGE = ("usage: python -m common.retrospective to-postgres <postgres connection string>\n"
         "       python -m common.retrospective retract <learning id> [why]")

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "to-postgres":
        done = to_postgres(sys.argv[2])
        print(f"{done['facts']} facts on the learnings board, {done['copied']} copied now; "
              f"{done['live']} learnings read from Postgres. Set {STORE_ENV} in .env to use it.")
    elif len(sys.argv) in (3, 4) and sys.argv[1] == "retract":
        why = sys.argv[3] if len(sys.argv) == 4 else "withdrawn by hand"
        gone = retract_id(sys.argv[2], by=f"human:{why}")
        if not gone:
            sys.exit(f"no live learning {sys.argv[2]}")
        print(f"withdrawn {sys.argv[2]}: {gone}")
    else:
        sys.exit(USAGE)
