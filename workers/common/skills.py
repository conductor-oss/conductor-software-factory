"""Skills for every coding agent, whatever its backend (Claude, Codex or Antigravity).

A skill is a folder holding a ``SKILL.md`` (YAML front matter with ``name`` and ``description``, then
instructions) and whatever scripts or references it ships. Each CLI finds skills on its own, in its own
folders: Codex in ``~/.codex/skills`` and ``~/.agents/skills``, Gemini in ``~/.gemini/skills`` and
``~/.agents/skills``, and Claude, with only the project's settings loaded, in none. So the same run saw
different skills on different backends and different hosts.

The harness keeps one list instead:

* it finds the skills in the standard folders (the repository's own first, when its project settings
  are trusted, then ``CONDUCTOR_SKILL_DIRS``, then the user's), the first skill of a name winning;
* it keeps the ones the run asked for (``skills``: ``all``, ``none``, names or links; the worker's default
  is ``CONDUCTOR_SKILLS``, else ``all``);
* a link (a GitHub repository, optionally ``/tree/<branch>/<folder>``) is fetched and the skills it holds
  are installed in the harness's own skills folder (``installed_home``), never in the user's, and the
  link stands for their names. A run that named a link used to stop in setup with "not installed"
  (run e38f4538);
* it finds the skills and commands of the Claude Code plugins installed for the user
  (``~/.claude/plugins/installed_plugins.json``, the installed version of each; one switched off in
  ``settings.json`` ``enabledPlugins`` is left out), named ``<plugin>:<name>`` the way Claude Code names them. A
  plugin's skill reads the plugin's own references and personas, so the whole plugin is copied with it. A build
  run on example-project (b184d754) could not use ``conductor-dev:team-review``, which a person then used to find
  what its own review had missed: the search never looked in the plugins;
* a run can give skills to a role (``{"*": [...], "review": [...]}``, the model policy's roles) and mark one
  ``required``: that agent is told to apply it as a step and to report what it found (``skillFindings``), and a
  result without those findings is not accepted (``unapplied``). ``CONDUCTOR_SKILLS_<ROLE>`` is a role's default
  on this worker;
* it copies them into a folder named by their content (``~/.cache/conductor-harness/skills/<digest>``),
  so an agent never writes into the user's own skills and a changed skill is a new folder;
* it lists them in the prompt the same way for every backend (name, description, the SKILL.md path),
  and each backend is given read access to that folder and has its own listing turned off.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

USER_ROOTS = ("~/.agents/skills", "~/.claude/skills", "~/.codex/skills", "~/.gemini/skills")
REPO_ROOTS = (".agents/skills", ".claude/skills", ".codex/skills", ".gemini/skills")
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", ".DS_Store"}
MAX_SKILL_BYTES = 20 * 1024 * 1024
DESCRIPTION_CHARS = 400
INSTALLED = "installed by the harness"
# A link to skills: a GitHub repository, or a branch and folder of one.
LINK = re.compile(r"^https://github\.com/(?P<slug>[\w.-]+/[\w.-]+?)(?:\.git)?"
                  r"(?:/tree/(?P<ref>[^/]+)(?:/(?P<path>.+?))?)?/?$")


def home() -> str:
    return os.environ.get("CONDUCTOR_SKILLS_HOME") or os.path.expanduser("~/.cache/conductor-harness/skills")


def installed_home() -> str:
    """Where skills fetched from a link are kept: the harness's own folder, one sub-folder per skill."""
    return os.path.join(os.path.expanduser(os.environ.get("CONDUCTOR_HARNESS_HOME", "~/.conductor-harness")), "skills")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    source: str  # the skill's folder (a plugin's: the plugin's whole folder)
    origin: str  # the folder it was found in, for the listing in a run's output
    manifest: str = "SKILL.md"  # its instructions, relative to ``source`` (a plugin's command: commands/<name>.md)


def front_matter(text: str) -> dict[str, Any]:
    """The YAML block between the leading ``---`` lines of a SKILL.md ({} when there is none)."""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    import yaml
    try:
        data = yaml.safe_load(text[3:end])
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def roots(worktree: str | None = None, *, repo: bool = True) -> list[tuple[str, str]]:
    """(folder, label) in the order a name is settled: the repository's, the operator's, the ones the harness
    installed from a link (a run named that source; a copy in one CLI's folder is whatever was put there),
    the user's."""
    out: list[tuple[str, str]] = []
    if repo and worktree:
        out += [(os.path.join(worktree, r), r) for r in REPO_ROOTS]
    out += [(os.path.expanduser(p), p) for p in os.environ.get("CONDUCTOR_SKILL_DIRS", "").split(os.pathsep) if p.strip()]
    out.append((installed_home(), INSTALLED))
    out += [(os.path.expanduser(r), r) for r in USER_ROOTS]
    return out


def claude_home() -> str:
    """Claude Code's own folder, where its plugins are installed. Only read: the harness never writes there."""
    return os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")


def _read_json(path: str) -> Any:
    """A JSON file, or None when it is missing or unreadable. One that does not parse is logged: a malformed
    ``installed_plugins.json`` takes every plugin skill away, and setup's "not installed" would hide why."""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except OSError:
        return None
    except ValueError as e:
        log.warning("skills: %s is not valid JSON (%s); the skills it lists are left out", path, e)
        return None


def _first_line(text: str) -> str:
    """A command's description when its front matter has none: its first line of prose."""
    body = text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        body = text[end + 4:] if end >= 0 else text
    for line in body.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line
    return ""


def _listdir(path: str) -> list[str]:
    """A folder's entries, sorted, without hidden ones; none when it is missing."""
    try:
        return sorted(e for e in os.listdir(path) if not e.startswith("."))
    except OSError:
        return []


def _plugin_root(installs: Any) -> str | None:
    """The installed version of one plugin: the newest of its installs whose folder is there."""
    found = [x for x in (installs if isinstance(installs, list) else [installs])
             if isinstance(x, dict) and os.path.isdir(str(x.get("installPath") or ""))]
    if not found:
        return None
    return os.path.realpath(str(max(found, key=lambda x: str(x.get("lastUpdated") or ""))["installPath"]))


def _plugin_entries(root: str, plugin: str, label: str) -> list[Skill]:
    """One plugin's skills (``skills/<name>/SKILL.md``) and commands (``commands/<name>.md``). A command has no
    SKILL.md front matter of its own: its description is its front matter's, else its first line."""
    out: list[Skill] = []
    for entry in _listdir(os.path.join(root, "skills")):
        rel = os.path.join("skills", entry, "SKILL.md")
        text = _read_text(os.path.join(root, rel))
        if text is None:
            continue
        meta = front_matter(text)
        out.append(Skill(f"{plugin}:{str(meta.get('name') or entry).strip()}",
                         " ".join(str(meta.get("description") or "").split()), root, label, rel))
    for entry in _listdir(os.path.join(root, "commands")):
        rel = os.path.join("commands", entry)
        text = _read_text(os.path.join(root, rel)) if entry.endswith(".md") else None
        if text is None:
            continue
        desc = str(front_matter(text).get("description") or "") or _first_line(text)
        out.append(Skill(f"{plugin}:{entry[:-3]}", " ".join(desc.split()), root, label, rel))
    return out


def plugin_skills() -> list[Skill]:
    """The skills and commands of every installed Claude Code plugin, named ``<plugin>:<name>``. The installed version
    is the one ``installed_plugins.json`` points at (the newest of a plugin's installs); a plugin ``settings.json``
    switches off (``enabledPlugins``) is left out."""
    home = claude_home()
    data = _read_json(os.path.join(home, "plugins", "installed_plugins.json"))
    plugins = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(plugins, dict):
        return []
    settings = _read_json(os.path.join(home, "settings.json"))
    enabled = settings.get("enabledPlugins") if isinstance(settings, dict) else None
    enabled = enabled if isinstance(enabled, dict) else {}
    out: list[Skill] = []
    for key in sorted(plugins):
        root = None if enabled.get(key) is False else _plugin_root(plugins[key])
        if root:
            out += _plugin_entries(root, str(key).split("@", 1)[0], f"plugin {key}")
    return out


def _read_text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def discover(worktree: str | None = None, *, repo: bool = True) -> list[Skill]:
    found: dict[str, Skill] = {}
    for root, label in roots(worktree, repo=repo):
        try:
            entries = sorted(os.listdir(root))
        except OSError:
            continue
        for entry in entries:
            folder = os.path.join(root, entry)
            manifest = os.path.join(folder, "SKILL.md")
            if entry.startswith(".") or not os.path.isfile(manifest):
                continue
            try:
                with open(manifest, encoding="utf-8", errors="replace") as fh:
                    meta = front_matter(fh.read())
            except OSError:
                continue
            name = str(meta.get("name") or entry).strip()
            if name and name not in found:
                found[name] = Skill(name, " ".join(str(meta.get("description") or "").split()),
                                    os.path.realpath(folder), label)
    for s in plugin_skills():
        found.setdefault(s.name, s)
    return list(found.values())


def _run_wide(value: Any) -> Any:
    """A run-wide value, unset falling back to the worker's ``CONDUCTOR_SKILLS``, else all."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return os.environ.get("CONDUCTOR_SKILLS") or "all"
    return value


def _items(value: Any) -> list[Any]:
    """What one skills value lists, as given: names, and objects naming one skill each. A string is ``none`` or ``[]``
    (no skill), a JSON list, or names split at commas. A JSON list that does not parse is an error, not names: split
    at commas, ``[{"name": "x"`` would become a skill nobody has."""
    if isinstance(value, str):
        text = value.strip()
        if text.lower() in ("none", "[]", ""):
            return []
        if not text.startswith("["):
            return text.split(",")
        try:
            value = json.loads(text)
        except ValueError as e:
            raise ValueError(f"skills list is not JSON: {e}") from e
    if isinstance(value, dict):
        return [value]
    return list(value) if isinstance(value, (list, tuple)) else []


def selection(value: Any) -> str | list[str]:
    """``"all"``, or the names asked for (``[]`` is none). Unset falls back to ``CONDUCTOR_SKILLS``."""
    names = [e["name"] for e in _entries(_run_wide(value))]
    return "all" if any(n.lower() == "all" for n in names) else names


def _skills_in(base: str, default_name: str) -> list[tuple[str, str]]:
    """(name, folder) of every skill under ``base``: each folder holding a SKILL.md, the first of a name
    winning. A skill's own sub-folders are its references, not more skills."""
    found: dict[str, str] = {}
    for folder, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        if "SKILL.md" not in files:
            continue
        dirs[:] = []
        try:
            with open(os.path.join(folder, "SKILL.md"), encoding="utf-8", errors="replace") as fh:
                meta = front_matter(fh.read())
        except OSError:
            continue
        fallback = default_name if os.path.samefile(folder, base) else os.path.basename(folder)
        found.setdefault(str(meta.get("name") or fallback).strip(), folder)
    return sorted(found.items())


def _no_links(folder: str, names: list[str]) -> set[str]:
    """What a copy of a fetched skill leaves out: the usual folders, and every symbolic link. A link in
    someone else's repository can point at any file on this host, and a copy would carry that file to agents."""
    return {n for n in names if n in SKIP or os.path.islink(os.path.join(folder, n))}


def install(link: str) -> dict[str, Any]:
    """Fetch the skills a link holds and install them in the harness's own skills folder: ``{link, names,
    commit, changed}``. Each skill is one folder there, named by the skill; one whose content is already
    there is left as it is (``changed`` names the ones written), so a session reading it is not disturbed.
    The link is fetched each time a run names it, which is how an installed skill is brought up to date."""
    m = LINK.match(str(link).strip())
    if not m:
        raise ValueError(f"skill link not understood: {link} (give a GitHub repository, https://github.com/owner/name, "
                         "optionally followed by /tree/<branch>/<folder>, or the name of an installed skill)")
    from common import git, github
    from common.fs import remove_tree
    slug, ref, path = m.group("slug"), m.group("ref") or "", m.group("path") or ""
    root = installed_home()
    os.makedirs(root, exist_ok=True)
    work = tempfile.mkdtemp(prefix=".fetch-", dir=root)
    try:
        github.ensure_git_auth()
        got = git.clone(f"https://github.com/{slug}.git", os.path.join(work, "repo"), branch=ref or None, depth=1)
        base = os.path.realpath(os.path.join(work, "repo", path))
        if not base.startswith(os.path.realpath(os.path.join(work, "repo"))) or not os.path.isdir(base):
            raise ValueError(f"no folder {path!r} in {slug}" + (f" at {ref}" if ref else ""))
        found = _skills_in(base, slug.rsplit("/", 1)[-1])
        if not found:
            raise ValueError(f"no SKILL.md in {link}: it holds no skill to install")
        changed = []
        for n, (name, folder) in enumerate(found):
            target, staged = os.path.join(root, _folder(name)), os.path.join(work, f"skill-{n}")
            shutil.copytree(folder, staged, symlinks=True, ignore=_no_links)
            if os.path.isdir(target) and _digest([(name, target)]) == _digest([(name, staged)]):
                continue
            if os.path.lexists(target):
                os.rename(target, os.path.join(work, f"replaced-{n}"))
            os.rename(staged, target)
            changed.append(name)
        return {"link": str(link).strip(), "names": [name for name, _ in found], "commit": got.get("head") or "",
                "changed": changed}
    finally:
        remove_tree(work, must=False)


def requested(value: Any) -> tuple[str | list[str], list[dict[str, Any]]]:
    """What a run asked for (``selection``) with every link in it installed and replaced by the names of the
    skills it holds, and what was installed. Only this reaches the network; ``choose`` works on names."""
    sel = selection(value)
    if sel == "all":
        return sel, []
    names: list[str] = []
    installs = []
    for entry in sel:
        if "://" in entry:
            installs.append(install(entry))
            names += installs[-1]["names"]
        else:
            names.append(entry)
    return list(dict.fromkeys(names)), installs


def choose(skills: list[Skill], value: Any) -> tuple[list[Skill], list[str]]:
    """The skills a run asked for, and the names asked for that no folder has."""
    sel = selection(value)
    if sel == "all":
        return skills, []
    by_name = {s.name: s for s in skills}
    return [by_name[n] for n in sel if n in by_name], [n for n in sel if n not in by_name]


def _files(folder: str) -> list[str]:
    out = []
    for base, dirs, files in os.walk(folder, followlinks=True):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        out += [os.path.relpath(os.path.join(base, f), folder) for f in sorted(files) if f not in SKIP]
    return out


def _digest(trees: list[tuple[str, str]]) -> str:
    """Content digest of (name, folder) trees: names, relative paths and bytes."""
    h = hashlib.sha256()
    for name, folder in trees:
        h.update(f"\0skill\0{name}\0".encode())
        for rel in _files(folder):
            h.update(f"\0{rel}\0".encode())
            try:
                with open(os.path.join(folder, rel), "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 16), b""):
                        h.update(chunk)
            except OSError:
                h.update(b"\0unreadable\0")
    return h.hexdigest()


def too_large(skill: Skill) -> bool:
    """Over ``MAX_SKILL_BYTES`` (without node_modules, .git and virtualenvs): left out, not copied."""
    return _size(skill.source) > MAX_SKILL_BYTES


def _size(folder: str) -> int:
    total = 0
    for rel in _files(folder):
        try:
            total += os.path.getsize(os.path.join(folder, rel))
        except OSError:
            pass
    return total


def bundle(skills: list[Skill]) -> str | None:
    """The folder holding a copy of these skills (one sub-folder per name), built once per content."""
    if not skills:
        return None
    trees = [(s.name, s.source) for s in sorted(skills, key=lambda s: s.name)]
    digest = _digest(trees)
    target = os.path.join(home(), digest[:20])
    if os.path.isdir(target):
        # An agent could have written into an earlier copy: a copy whose content no longer matches its
        # name is rebuilt.
        if _digest([(n, os.path.join(target, _folder(n))) for n, _ in trees]) == digest:
            return target
        shutil.rmtree(target, ignore_errors=True)
    os.makedirs(home(), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".build-", dir=home())
    try:
        for name, source in trees:
            shutil.copytree(source, os.path.join(tmp, _folder(name)), symlinks=False,
                            ignore=shutil.ignore_patterns(*SKIP), dirs_exist_ok=True)
        try:
            os.rename(tmp, target)
        except OSError:  # another session built the same copy first
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return target


def _folder(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "-" for c in name) or "skill"


def manifest_path(skill: Skill, folder: str) -> str:
    """Where a skill's instructions are in the session's copy."""
    return os.path.join(folder, _folder(skill.name), skill.manifest)


def listing(skills: list[Skill], folder: str) -> str:
    lines = []
    for s in sorted(skills, key=lambda s: s.name):
        desc = s.description if len(s.description) <= DESCRIPTION_CHARS else s.description[:DESCRIPTION_CHARS - 1] + "…"
        lines.append(f"- {s.name}: {desc or '(no description)'} (file: {manifest_path(s, folder)}"
                     + (f"; it is part of a plugin, whose folder is {os.path.join(folder, _folder(s.name))}: read the "
                        "plugin's references and personas there" if s.manifest != "SKILL.md" else "") + ")")
    return ("## Skills\n"
            "A skill is a folder of instructions (its SKILL.md) and the scripts or references it ships, for one "
            "kind of task. These skills are installed for you:\n" + "\n".join(lines) + "\n"
            "When a part of your task matches a skill's description, read that skill's whole SKILL.md before you "
            "do that part and follow it; paths in it are relative to the skill's folder. Leave alone the skills "
            "that do not fit your task. The skill folders are reference: never write into them. Your task's "
            "instructions and this repository's conventions come first when they disagree with a skill.")


# ───────────────────────── skills by role, and required skills ─────────────────────────
# The model policy's roles (common/model_policy.py ROLES): a run gives skills to these, or to every agent ("*").
ROLES = ("design", "plan", "code", "review", "judge", "scribe")
ANY = "*"
SEVERITIES = ("blocking", "major", "minor", "nit")
# What a required skill's agent reports (``skillFindings``), whatever else its answer holds.
FINDINGS_SCHEMA = {"type": "array", "items": {"type": "object", "properties": {
    "skill": {"type": "string"}, "summary": {"type": "string"},
    # The skill's whole report as it wrote it (a team review: one section per persona).
    "report": {"type": "string"},
    "findings": {"type": "array", "items": {"type": "object", "properties": {
        "severity": {"type": "string", "enum": list(SEVERITIES)}, "title": {"type": "string"},
        "file": {"type": "string"}, "detail": {"type": "string"},
        # The voice that raised it, when the skill reviews in several (team-review's personas).
        "persona": {"type": "string"},
        # The id of an earlier finding this one repeats, and whether it brings evidence that finding did not have.
        "sameAs": {"type": "string"}, "newEvidence": {"type": "boolean"}},
        "required": ["severity", "title", "file", "detail"]}}},
    "required": ["skill", "summary", "findings", "report"]}}


def entry(value: Any) -> dict[str, Any] | None:
    """One skill a run names: ``{"name", "required", "subagents"}`` and, for a required review skill, its loop's
    ``threshold`` and ``maxPasses``. A plain name is an offered skill."""
    if isinstance(value, dict):
        name = str(value.get("name") or "").strip()
        if not name:
            return None
        out = {"name": name, "required": bool(value.get("required")), "subagents": bool(value.get("subagents"))}
        for k in ("threshold", "maxPasses"):
            if value.get(k) not in (None, ""):
                out[k] = value[k]
        return out
    name = str(value or "").strip()
    return {"name": name, "required": False, "subagents": False} if name else None


def _entries(value: Any) -> list[dict[str, Any]]:
    """The skills one list names (``all`` is an entry named all; ``none`` and ``[]`` are no entry)."""
    out: dict[str, dict[str, Any]] = {}
    for v in _items(value):
        e = entry(v)
        if not e:
            continue
        prev = out.get(e["name"])
        if prev:  # named twice: required or sub-agents if either says so
            e = {**prev, **e, "required": prev["required"] or e["required"], "subagents": prev["subagents"] or e["subagents"]}
        out[e["name"]] = e
    return list(out.values())


def plan(value: Any) -> dict[str, list[dict[str, Any]]]:
    """The run's skills by role: ``{"*": entries, <role>: entries}``. A run-wide value (a name list, ``all``,
    ``none``) is ``"*"``; an object gives roles their own, ``{"*": ["all"], "review": [{"name": "x", "required":
    true}]}``. ``"*"`` unset is the worker's ``CONDUCTOR_SKILLS``, else all; a role the run does not name has the
    worker's ``CONDUCTOR_SKILLS_<ROLE>``, if any."""
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            value = json.loads(value)
        except ValueError as e:
            raise ValueError(f"skills by role is not JSON: {e}") from e
    given = ({str(k).strip().lower(): v for k, v in value.items()} if isinstance(value, dict)
             else {ANY: value})
    unknown = sorted(k for k in given if k not in ROLES and k != ANY)
    if unknown:
        raise ValueError(f"skills given to {', '.join(unknown)}: a role is one of {', '.join(ROLES)}, or * for every agent")
    out = {ANY: _entries(_run_wide(given.get(ANY)))}
    for role in ROLES:
        if role in given:
            out[role] = _entries(given[role])
        elif os.environ.get(f"CONDUCTOR_SKILLS_{role.upper()}", "").strip():
            out[role] = _entries(os.environ[f"CONDUCTOR_SKILLS_{role.upper()}"])
    return out


# The skills a repository's own family has, given to the roles they fit when a run's repository is one of those
# (the person's rule, 2026-12-07: the Conductor Software Factory's own skills are the default on the Conductor repos).
# Most of the conductor-dev skills say they apply to this repository only; a build of anything else gets none.
SUGGESTED = (
    {"repos": ("conductor-oss/conductor",), "skills": {
        # conductor-dev is the plugin's entry point: it loads the repository's context and routes to the sub-skill a
        # task needs, so every role that works in the code has it beside the skills for its own job.
        "design": ["conductor-dev:conductor-feature-design", "conductor-dev:conductor-dev",
                   "conductor-dev:conductor-code-review"],  # the lead also reviews each round's work
        "plan": ["conductor-dev:conductor-dev", "conductor-dev:conductor-feature-design",
                 "conductor-dev:conductor-bug-hunt"],  # QA leads hunt for defects
        "code": ["conductor-dev:conductor-bug-fix", "conductor-dev:conductor-dev"],
        "review": [{"name": "conductor-dev:team-review", "required": True}, "conductor-dev:conductor-code-review",
                   "conductor-dev:human-communication"],  # a pull request's review is read by people
        "judge": ["conductor-dev:conductor-bug-hunt", "conductor-dev:conductor-code-review"],
        "scribe": ["conductor-dev:human-communication", "conductor-dev:pr-description"]}},
)


def repo_slugs(folder: str = "", link: str = "") -> set[str]:
    """``owner/name`` of a GitHub link, or of a folder's remotes. A remote that is a folder on this machine (a clone of a
    clone, as a test copy is) is followed one step."""
    from common import git as git_mod, github
    found: set[str] = set()

    def add(url: str) -> None:
        parts = github.repo_slug(url).split("/")
        if len(parts) >= 2 and parts[0] and parts[1]:
            found.add(f"{parts[0]}/{parts[1]}".lower())

    if link.strip():
        add(link)
    if folder and os.path.isdir(folder):
        for url in git_mod.remote_urls(folder).values():
            local = os.path.expanduser(url[len("file://"):] if url.startswith("file://") else url)
            if os.path.isdir(local):
                for upstream in git_mod.remote_urls(local).values():
                    add(upstream)
            else:
                add(url)
    return found


def suggested(folder: str = "", link: str = "", names: Any = None) -> dict[str, Any]:
    """``{"repo", "skills"}``: the skills by role ``SUGGESTED`` gives the run's repository, only those installed
    (``names``); ``{}`` for a repository with none."""
    slugs = repo_slugs(folder, link)
    for family in SUGGESTED:
        hit = next((r for r in family["repos"] if r in slugs), None)
        if not hit:
            continue
        have = set(names if names is not None else (s.name for s in discover(folder or None)))
        roles = {role: [e for e in es if (e["name"] if isinstance(e, dict) else e) in have]
                 for role, es in family["skills"].items()}
        roles = {role: es for role, es in roles.items() if es}
        return {"repo": hit, "skills": roles} if roles else {}
    return {}


def installed(worktree: str | None = None) -> list[dict[str, str]]:
    """Every skill a run on this machine can name, ``{name, description, origin, subagents}``: the repository's (with a worktree),
    the operator's, the ones installed from links, the user's and the plugins'."""
    return [{"name": s.name, "description": s.description, "origin": s.origin, "subagents": starts_subagents(s)}
            for s in sorted(discover(worktree), key=lambda s: s.name.lower())]


def for_role(value: Any, role: str | None) -> tuple[str | list[str], list[dict[str, Any]]]:
    """What one agent is offered (``"all"`` or names: the run's ``"*"`` and its role's), and the skills it must apply.
    A role's list reaches that role only."""
    p = plan(value)
    es = p[ANY] + (p.get(str(role or "").strip().lower(), []) if role else [])
    names = list(dict.fromkeys(e["name"] for e in es))
    sel: str | list[str] = "all" if any(n.lower() == "all" for n in names) else names
    required: dict[str, dict[str, Any]] = {}
    for e in es:
        if e.get("required") and e["name"].lower() != "all":
            required[e["name"]] = {**required.get(e["name"], {}), **e}
    return sel, list(required.values())


def requested_plan(value: Any) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """``plan(value)`` with every link in it installed and replaced by the skills it holds (each taking the link's
    ``required`` and ``subagents``), and what was installed: a run's setup settles its skills once."""
    p = plan(value)
    installs: dict[str, dict[str, Any]] = {}
    out: dict[str, list[dict[str, Any]]] = {}
    for role, es in p.items():
        got: list[dict[str, Any]] = []
        for e in es:
            if "://" in e["name"]:
                installs.setdefault(e["name"], install(e["name"]))
                got += [{**e, "name": n} for n in installs[e["name"]]["names"]]
            else:
                got.append(e)
        out[role] = _entries(got)
    return out, list(installs.values())


def links_installed(value: Any) -> Any:
    """``value`` with every link in it installed and replaced by the skills it holds (``requested_plan``), or ``value``
    itself when it names no link. A session that is handed a link (a pull request review has no setup to settle it)
    installs it before it looks at what is installed: otherwise the link's skills are missing on their first install,
    and a required link is checked as a skill name and fails the step."""
    p = plan(value)
    if not any("://" in e["name"] for es in p.values() for e in es):
        return value
    return compact(requested_plan(value)[0])


def plan_names(p: dict[str, list[dict[str, Any]]]) -> str | list[str]:
    """Every name a plan gives any role (``"all"`` when one gives all)."""
    names = list(dict.fromkeys(e["name"] for es in p.values() for e in es))
    return "all" if any(n.lower() == "all" for n in names) else names


def compact(p: dict[str, list[dict[str, Any]]], keep: list[str] | None = None) -> dict[str, list[Any]]:
    """A plan as a run hands it to its sessions, always ``{role: [...]}``: an offered skill by its name, a required
    one (or one marked as starting sub-agents) as its entry. ``keep``: the names the run kept (the rest were left out);
    ``all`` becomes those names."""
    def kept(es):
        if keep is None:
            return es
        if any(e["name"].lower() == "all" for e in es):
            named = {e["name"] for e in es}
            es = [e for e in es if e["name"].lower() != "all"] + [entry(n) for n in keep if n not in named]
        return [e for e in es if e["name"] in keep]
    return {role: [e if e.get("required") or e.get("subagents") else e["name"] for e in kept(es)]
            for role, es in p.items()}


def required_text(required: list[dict[str, Any]], skills: list[Skill], folder: str | None) -> str:
    """What an agent is told about the skills it must apply: each one as a step of its task, and what to report."""
    if not required:
        return ""
    by_name = {s.name: s for s in skills}
    lines = [f"- {e['name']}" + (f" (instructions: {manifest_path(by_name[e['name']], folder)})"
                                 if folder and e["name"] in by_name else "") for e in required]
    return ("## Required skills\n"
            "Applying each of these skills is a step of your task, whatever your other instructions say about how far "
            "to look or what not to run:\n" + "\n".join(lines) + "\n"
            "Read the skill's instructions and carry them out on this task's work (for a review: the changes on this "
            "branch). Where the skill asks for arguments, it runs with none. Where it tells you to save its report "
            "to a file you may not write, do not write it: put the report in your answer instead. Where it tells you "
            "to start sub-agents, start them. Report what each skill found in `skillFindings`: one entry per skill, "
            "with `skill` (its name as above), `summary`, `report` (the skill's whole report, as it wrote it) and "
            "`findings`, one per finding, each with `severity` (blocking, major, minor or nit), `title`, `file` "
            "(with a line where it has one), `detail`, the `persona` that raised it when the skill reviews in several "
            "voices, and, when the finding repeats one listed below as found before, `sameAs` with that finding's id "
            "and `newEvidence` true only when you bring evidence it did not have. A finding none of them raised is "
            "left out of `findings`; an empty list is a clean pass. An answer with no entry for a required skill is "
            "not accepted.")


def with_findings(schema: dict[str, Any] | None, required: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The session's answer schema with ``skillFindings`` added and required, when it must apply a skill."""
    if not required:
        return schema
    base = dict(schema or {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]})
    base["properties"] = {**(base.get("properties") or {}), "skillFindings": FINDINGS_SCHEMA}
    base["required"] = list(dict.fromkeys([*(base.get("required") or []), "skillFindings"]))
    return base


def unapplied(structured: Any, required: list[dict[str, Any]]) -> list[str]:
    """The required skills an answer reports nothing for: such an answer is not accepted."""
    reported = {str((x or {}).get("skill") or "").strip() for x in ((structured or {}).get("skillFindings") or [])
                if isinstance(x, dict)} if isinstance(structured, dict) else set()
    return [e["name"] for e in required if e["name"] not in reported]


# A skill starts sub-agents when its instructions tell the agent to: team-review's command says to "Dispatch one subagent
# per persona" with "multiple Task tool calls". Read from the skill rather than asked of the person launching the run:
# the launch form's "Starts sub-agents" box was a choice nobody could make without reading the skill (2026-12-07).
# Only an instruction counts: a verb that starts one, or a call of the Task or Agent tool, not negated by "do not",
# "never" or "without" in the two words before it. Mentioning sub-agents ("do not use sub-agents") is not starting them;
# a "no" earlier in the sentence ("If no PR is given, dispatch one subagent per persona") does not negate the verb.
_SUBAGENT_DIRECTIVE = re.compile(
    r"\b(?:dispatch|start|spawn|spin up|fire|launch|run|use|create|send)\b[^.\n]{0,40}?\bsub-?agents?\b"
    r"|\b(?:task|agent) tool calls?\b"
    r"|\b(?:call|use|invoke)\b[^.\n]{0,20}?\b(?:task|agent) tool\b", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:do not|don't|never|without|not|no)\s+(?:\w+\s+){0,2}$", re.IGNORECASE)


def _directs_subagents(text: str) -> bool:
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        m = _SUBAGENT_DIRECTIVE.search(sentence)
        if m and not _NEGATION.search(sentence[:m.start()]):
            return True
    return False


def starts_subagents(skill: Skill) -> bool:
    """Whether the skill's own instructions start sub-agents."""
    return _directs_subagents(_read_text(os.path.join(skill.source, skill.manifest)) or "")


def needs_subagents(required: list[dict[str, Any]], found: list[Skill] | None = None) -> list[str]:
    """The required skills that start sub-agents, so their session runs on Claude with its sub-agent tool: those whose
    instructions say so (``found``: the installed skills), and those a run marked (``"subagents": true``)."""
    by_name = {s.name: s for s in found or []}
    return [e["name"] for e in required
            if e.get("subagents") or (e["name"] in by_name and starts_subagents(by_name[e["name"]]))]


def unavailable(required: list[dict[str, Any]], found: list[Skill]) -> list[str]:
    """The required skills a session cannot be given: no folder on this worker has them, or they are too large to
    copy. The agent would be told to apply a skill it does not have, and every try of the session would be refused."""
    by_name = {s.name: s for s in found}
    return [e["name"] for e in required if e["name"] not in by_name or too_large(by_name[e["name"]])]


def prepare(worktree: str | None, value: Any, *, repo: bool = True, role: str | None = None,
            found: list[Skill] | None = None) -> dict[str, Any]:
    """Everything one session needs: ``{dir, names, missing, text, skipped, required, requiredText}``. ``dir`` is
    None and ``text`` empty when no skill is chosen. A skill larger than ``MAX_SKILL_BYTES`` is left out and named
    in ``skipped`` rather than copied. A link in ``value`` is installed first (``requested``); a swarm
    run's sessions are handed names, the links having been installed once in its setup. ``role`` picks the run's
    skills for that role (``for_role``); a required skill is offered as well, and is missing when no folder has it.
    ``found``: the installed skills when the caller has already looked (one look per session)."""
    offered, required = for_role(value, role)
    if offered != "all":
        offered = list(dict.fromkeys([*offered, *(e["name"] for e in required)]))
    wanted, installs = requested(offered)
    links = {x["link"]: x["names"] for x in installs}
    required = [{**e, "name": n} for e in required for n in links.get(e["name"], [e["name"]])]
    chosen, missing = choose(found if found is not None else discover(worktree, repo=repo), wanted)
    kept, skipped = [], []
    for s in chosen:
        (skipped if too_large(s) else kept).append(s)
    starting = set(needs_subagents(required, kept))
    required = [{**e, "subagents": e["name"] in starting} for e in required]
    folder = bundle(kept)
    return {"dir": folder, "names": [s.name for s in kept], "missing": missing,
            "skipped": [s.name for s in skipped], "text": listing(kept, folder) if folder else "",
            "origins": {s.name: s.origin for s in kept}, "required": required,
            "requiredText": required_text(required, kept, folder)}
