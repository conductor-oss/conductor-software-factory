"""App templates: what every app of one kind is built on, and must keep to (docs/APP_TEMPLATES.md).

A template is a folder ``app-templates/<id>/`` with a ``template.json`` (the app type, the stack, the dependency
stack, the required layout, the rules, the checks) and a ``scaffold/`` copied into a new app. A template with a user
interface wears a UX theme (common/ux_themes.py, ``ux-themes/<id>/``): its tokens and components are copied into the
app, and the app may use no colour outside them. Enterprises add their own templates in folders named by
``APP_TEMPLATES_DIRS``; a template of the same id there replaces the bundled one.

A template is chosen when a project starts (the launch form's Template). It is a MUST, not a suggestion:

* ``swarm_setup`` writes it into the tree as ``.app-template/`` (the manifest and its rules; the theme as ``.ux-theme/``) and as a
  section of the app's ``AGENTS.md``, which every agent of every backend reads. An app with no code yet also gets the
  scaffold (never overwriting a file that exists) and the template's checks in ``.cc/checks.json``.
* It stays chosen: a later run on the same tree reads ``.app-template/template.json``.
* ``template-conforms``, a harness check of every measurement, fails while the layout, the dependency stack, the
  design or the template's checks are not kept, and says what is off.

The two builds of sample CRM came out on different stacks, colours and data stores from the same roadmap step: what an
enterprise wants the same across its apps was left to each lead.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
BUNDLED = os.path.normpath(os.path.join(HERE, "..", "..", "app-templates"))
SHARED = os.path.join(BUNDLED, "_shared")   # files every template's app gets (the launcher), not a template
IN_TREE = ".app-template"
MANIFEST = "template.json"
TYPES = ("mobile", "website", "webapp", "frontend", "api", "pipeline", "distributed", "library", "agent")
CHECK_ID = "template-conforms"
_BEGIN, _END = "<!-- app-template:begin -->", "<!-- app-template:end -->"

# What every template asks, whatever the kind of app: said once here rather than in nine manifests.
COMMON_RULES = (
    "Keep the template's layout: the folders and files it names stay where they are, holding what it says.",
    "Use the template's dependency stack. A library it forbids is not added, directly or as a replacement; what it "
    "names for a role (the database, workflows and state, testing) is what fills that role.",
    "Configuration comes from the environment, every variable listed with an example in .env.example; no secret, "
    "token or password is ever written in the code or committed.",
    "README.md says what the app is, how to run it locally, how to test it and how to configure it.",
    "In Conductor task definitions omit responseTimeoutSeconds to use the server lease. An explicit zero "
    "is rejected at registration. Keep timeoutSeconds at zero for unbounded execution.",
    "Every check the template adds stays in .cc/checks.json and passes.",
)

# Folders and files of a tree that are not the app's code: a tree holding only these gets the scaffold.
NOT_CODE = {".git", ".cc", ".cc-cache", ".cc-worktrees", ".conductor-code", IN_TREE, ".ux-theme", "product", "design", "docs", ".github",
            "README.md", "README", "LICENSE", "LICENSE.md", ".gitignore", ".gitattributes", "AGENTS.md", "CLAUDE.md",
            ".DS_Store", ".env.example"}

# Where each ecosystem names its dependencies, for the forbidden-dependency rule.
DEPENDENCY_FILES = ("package.json", "pyproject.toml", "requirements.txt", "pom.xml", "build.gradle", "build.gradle.kts",
                    "go.mod", "pubspec.yaml", "Cargo.toml")
_SKIP = {"node_modules", ".git", "dist", "build", "target", ".venv", "venv", ".dart_tool", "vendor", ".cc", ".cc-cache",
         ".cc-worktrees", IN_TREE, ".ux-theme"}


def roots() -> list[str]:
    """The template folders, the enterprise's first: a template id found earlier wins."""
    extra = [p for p in str(os.environ.get("APP_TEMPLATES_DIRS") or "").split(os.pathsep) if p.strip()]
    return [os.path.abspath(os.path.expanduser(p.strip())) for p in extra] + [BUNDLED]


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def catalog() -> dict[str, dict]:
    """Every template by id: its manifest, plus ``_dir`` (its folder) and ``_root`` (the folder of templates)."""
    found: dict[str, dict] = {}
    for root in roots():
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            folder = os.path.join(root, name)
            manifest = _read_json(os.path.join(folder, MANIFEST))
            tid = str(manifest.get("id") or "")
            if not tid or tid in found:
                continue
            found[tid] = {**manifest, "_dir": folder, "_root": root}
    return found


def listing() -> list[dict]:
    """The templates as the console shows them, grouped by app type."""
    order = {t: n for n, t in enumerate(TYPES)}
    rows = [{"id": t["id"], "name": t.get("name") or t["id"], "type": t.get("type") or "", "description":
             t.get("description") or "", "stack": t.get("stack") or []} for t in catalog().values()]
    return sorted(rows, key=lambda r: (order.get(r["type"], 99), r["id"]))


def ids() -> list[str]:
    return [r["id"] for r in listing()]


def theme_of(template: dict, chosen: dict | None = None) -> dict | None:
    """The UX theme the app wears: the one chosen when the project started, else the template's own."""
    if chosen:
        return chosen
    name = str((template.get("ux") or {}).get("design") or "")
    if not name:
        return None
    from common import ux_themes
    themes = ux_themes.catalog()
    if name not in themes:
        raise ValueError(f"template {template.get('id')} wears the UX theme {name!r}, which no theme folder holds")
    return themes[name]


def digest(template: dict) -> str:
    """The template's content, as one hash: the version an app was built from."""
    h = hashlib.sha256()
    for base, dirs, names in os.walk(template["_dir"]):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(base, name)
            h.update(os.path.relpath(path, template["_dir"]).encode())
            with open(path, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()[:16]


def in_tree(work: str) -> dict:
    """The template this tree was built from (``.app-template/template.json``), or {}."""
    return _read_json(os.path.join(work, IN_TREE, MANIFEST))


_VITEST_FILTER = re.compile(r"(?:npx (?:--no-install )?|node_modules/\.bin/)?vitest run (?:\./)?([\w./-]+)")


def vitest_discovery_gap(work, check, *, tree=""):
    """Detect a focused test outside the starter's literal discovery roots.

    A Vitest file argument filters discovered tests. It cannot add files under
    scripts/ to a suite scoped to src/ (de8074b1). Leave custom configs alone.
    """
    from common import context_pack, git
    match = _VITEST_FILTER.fullmatch(check.get("command") or "")
    if not match or check.get("fixCommand") or check.get("fixTarget"):
        return None
    path = match[1]
    if path != check.get("file") or not path.endswith((".test.ts", ".test.tsx")):
        return None
    for config in ("vitest.config.ts", "vite.config.ts"):
        text = (git.git(work, "show", tree + ":" + config, check=False).stdout if tree
                else context_pack._source_text(work, config, 32_000)[0])
        if not text:
            continue
        includes = re.findall(r'\binclude:\s*\[\s*"([\w{},-]+/\*\*/\*\.test\.[\w{},]+)"\s*\]', text)
        if len(includes) == 1 and path.split("/")[0] not in includes[0].split("/")[0].strip("{}").split(","):
            return config, includes[0]
        break
    return None


def test_command(work: str, check: dict) -> str:
    """Bind a focused Vitest filter to the configuration that discovers its declared file.

    8a068b22 selected the store tests with the default runner, which explicitly
    excludes them. The template supplies both configurations and their scripts.
    Never replace an explicit config, a repair selector or a broader suite.
    """
    from pathlib import Path
    command = check["command"]
    file = str(check.get("file") or "")
    if not file.endswith(".db.test.ts") or check.get("fixCommand") or check.get("fixTarget"):
        return command
    match = _VITEST_FILTER.fullmatch(command)
    if not match:
        return command
    scope = match[1].rstrip("/")
    if not scope or scope.startswith((".", "/")) or ".." in scope.split("/"):
        return command
    if file != scope and not file.startswith(scope + "/"):
        return command
    from common.context_pack import _source_text
    try:
        scripts = json.loads(_source_text(work, "package.json", 128_000)[0])["scripts"]
    except (ValueError, KeyError, TypeError):
        return command
    config = "vitest.db.config.ts"
    if not isinstance(scripts, dict) or scripts.get("test:db") != "vitest run --config " + config:
        return command
    default = _source_text(work, "vitest.config.ts", 32_000)[0] or _source_text(work, "vite.config.ts", 32_000)[0]
    db = _source_text(work, config, 32_000)[0]
    if not (re.search(r'exclude:[^\n]*\*\.db\.test\.ts', default)
            and re.search(r'include:\s*\[[^\]]*\*\.db\.test\.ts', db)):
        return command
    folder = Path(work).resolve() / scope
    if file != scope and (folder.resolve() != folder.absolute() or any(
            not p.name.endswith(".db.test.ts") for p in folder.rglob("*.test.*"))):
        return command
    return command + " --config " + config


def resolve(work: str, requested: str | None) -> dict | None:
    """The template a run keeps to: the one asked for, else the one the tree already carries. An id nobody has is
    an error, never a run that quietly keeps to nothing."""
    wanted = str(requested or "").strip()
    if wanted.lower() in ("", "none", "auto"):
        wanted = str(in_tree(work).get("id") or "")
    if not wanted:
        return None
    templates = catalog()
    if wanted not in templates:
        raise ValueError(f"no app template {wanted!r} (templates: {', '.join(sorted(templates)) or 'none'})")
    return templates[wanted]


def has_code(work: str) -> bool:
    try:
        return any(name not in NOT_CODE for name in os.listdir(work))
    except OSError:
        return False


def required_layout(template: dict) -> dict:
    from common.app_launch import LAUNCH_FILES, COMPOSE_FILES
    optional = {*LAUNCH_FILES, *COMPOSE_FILES, "Dockerfile", ".dockerignore"}
    return {path: description for path, description in (template.get("layout") or {}).items()
            if os.path.basename(path) not in optional and path != "scripts/launch.sh"}


def rules(template: dict) -> list[str]:
    return list(COMMON_RULES) + [str(r) for r in template.get("rules") or []]


def rules_text(template: dict) -> str:
    """The template as the app's own AGENTS.md section and ``.app-template/RULES.md`` say it."""
    lines = [f"# App template: {template.get('name') or template['id']} (`{template['id']}`)", "",
             str(template.get("description") or ""), "",
             "This app is built on this template and MUST keep to it. The harness checks it in every measurement "
             f"(`{CHECK_ID}`). Launch scripts, Dockerfiles and Compose files described below are optional scaffold defaults. "
             "A project may replace or remove them. Only require packaging when the request calls for it.", "", "## Stack", ""]
    lines += [f"- {s}" for s in template.get("stack") or []]
    deps = template.get("dependencies") or []
    if deps:
        lines += ["", "## Dependency stack", ""]
        for d in deps:
            forbid = d.get("forbid") or []
            lines.append(f"- **{d.get('role')}:** {d.get('use')}" + (f" (never: {', '.join(forbid)})" if forbid else ""))
    layout = required_layout(template)
    if layout:
        lines += ["", "## Layout", ""] + [f"- `{p}`: {what}" for p, what in layout.items()]
    ux = template.get("ux") or {}
    if ux.get("design"):
        where = ", ".join(f"`{v}`" for k, v in ux.items() if k != "design")
        lines += ["", "## Design", "",
                  f"The app wears the UX theme `{ux['design']}`, in `.ux-theme/` (read its GUIDE.md first) and copied into "
                  f"{where}: its tokens are the only colours, type, spacing, radii, shadows, curves and durations the app "
                  "uses, and its components, with their hover, press, focus and motion, come before any new one."]
    lines += ["", "## Rules", ""] + [f"{n}. {r}" for n, r in enumerate(rules(template), 1)]
    checks = template.get("checks") or []
    if checks:
        lines += ["", "## Checks", ""] + [f"- `{c['id']}`: `{c['command']}`" for c in checks]
    return "\n".join(lines).rstrip() + "\n"


def guide(template: dict | None) -> str:
    """The template in a run's prompts (the plan, the product team, QA): what the app must keep to."""
    if not template:
        return ""
    return ("\n\nThis app is built on an app template, and keeps to it (a MUST, checked by the harness as "
            f"`{CHECK_ID}`). It is in `{IN_TREE}/RULES.md` and the app's AGENTS.md:\n\n" + rules_text(template))


def _copy_missing(src: str, dst: str) -> list[str]:
    """Copy every file of ``src`` into ``dst`` that ``dst`` does not have yet: an existing file is the app's own."""
    added = []
    for base, dirs, names in os.walk(src):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(base, name)
            rel = os.path.relpath(path, src)
            target = os.path.join(dst, rel)
            if os.path.exists(target):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(path, target)
            added.append(rel.replace(os.sep, "/"))
    return added


def _agents_section(work: str, text: str) -> None:
    """The template's rules as a section of the app's AGENTS.md (replaced, never duplicated), and a CLAUDE.md that
    points to it: the files every backend's agent reads in its working folder."""
    path = os.path.join(work, "AGENTS.md")
    try:
        with open(path, encoding="utf-8") as fh:
            old = fh.read()
    except OSError:
        old = ""
    block = f"{_BEGIN}\n{text}{_END}\n"
    if _BEGIN in old and _END in old:
        new = old[:old.index(_BEGIN)] + block + old[old.index(_END) + len(_END):].lstrip("\n")
    else:
        new = (old.rstrip() + "\n\n" if old.strip() else "") + block
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(new)
    claude = os.path.join(work, "CLAUDE.md")
    if not os.path.exists(claude):
        with open(claude, "w", encoding="utf-8") as fh:
            fh.write("@AGENTS.md\n")


def _seed_checks(work: str, template: dict) -> list[str]:
    path = os.path.join(work, ".cc", "checks.json")
    try:
        with open(path, encoding="utf-8") as fh:
            checks = json.load(fh)
        checks = checks if isinstance(checks, list) else []
    except (OSError, ValueError):
        checks = []
    have = {str(c.get("id")) for c in checks if isinstance(c, dict)}
    added = []
    for c in template.get("checks") or []:
        if c["id"] not in have:
            checks.append({"id": c["id"], "command": c["command"], "level": c.get("level") or "unit",
                           "covers": [f"app template {template['id']}: {c.get('covers') or c['id']}"]})
            added.append(c["id"])
    if added:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(checks, fh, indent=2)
    return added


def refusal(work: str, template_id: str) -> str:
    """Why a template cannot be given to this tree, or "". A template is chosen when a project starts (the operator's
    rule, 2026-11-25): a tree that already holds code keeps the template it was built on, or none."""
    carried = str(in_tree(work).get("id") or "")
    if not template_id or carried == template_id or not has_code(work):
        return ""
    return (f"a template is chosen only when a project starts: this code already exists"
            + (f" and was built on the template `{carried}`" if carried else " and was built on no template")
            + f", so `{template_id}` cannot be given to it")


def stamp(work: str, template: dict, *, checks: bool, theme: dict | None = None) -> dict:
    """Write the template's rules into a NEW project: `.app-template/` (manifest and RULES.md), the UX theme as
    `.ux-theme/`, the app's AGENTS.md section and, for a build (``checks``), the template's checks in
    `.cc/checks.json`. Never called for code that already exists (the operator's rule, 2026-11-28: an existing project
    shows no template choice and the harness changes nothing in it). ``theme``: the UX theme chosen when the project
    started, in place of the template's own."""
    refused = refusal(work, template["id"])
    if refused:
        raise ValueError(refused)
    ux = dict(template.get("ux") or {})
    worn = theme_of(template, theme) if ux else None
    if worn:
        ux["design"] = worn["id"]
        template = {**template, "ux": ux}
    meta = os.path.join(work, IN_TREE)
    os.makedirs(meta, exist_ok=True)
    manifest = {k: v for k, v in template.items() if not k.startswith("_")}
    manifest["digest"] = digest(template)
    with open(os.path.join(meta, MANIFEST), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    with open(os.path.join(meta, "RULES.md"), "w", encoding="utf-8") as fh:
        fh.write(rules_text(template))
    if worn:
        from common import ux_themes
        ux_themes.apply(work, worn)
    _agents_section(work, rules_text(template) + scaffold_text(work))
    return {"template": template["id"], "theme": worn["id"] if worn else "", "digest": manifest["digest"],
            "checksAdded": _seed_checks(work, template) if checks else []}


def lay_down(work: str, template: dict, theme: dict | None = None) -> dict:
    """Copy the template's scaffold and its theme's files into a project with no code yet (never overwriting a file
    that exists, so a retry finishes what an interrupted one began), then run its offline generators."""
    ux = dict(template.get("ux") or {})
    worn = theme_of(template, theme) if ux else None
    design = worn["_dir"] if worn else ""
    added: list[str] = []
    skeleton = os.path.join(template["_dir"], "scaffold")
    if os.path.isdir(skeleton):
        added += _copy_missing(skeleton, work)
    # What start.sh and stop.sh share (common/app_launch.py, docs/APP_LAUNCH.md): one launcher in every app that runs.
    if str(template.get("type") or "") != "library" and os.path.isdir(SHARED):
        added += _copy_missing(SHARED, work)
    for kind, target in ux.items():
        if kind == "design" or not design:
            continue
        src = os.path.join(design, kind)
        if os.path.isdir(src):
            added += [f"{target}/{p}" for p in _copy_missing(src, os.path.join(work, target))]
    # What a scaffold cannot ship as files, made by the platform's own offline generator: a Flutter app's ios/ and
    # android/ projects are thousands of files tied to the SDK on this machine (`flutter create`, which never
    # overwrites a file the scaffold laid down). A generator that fails is reported; the check then names what is
    # missing, and the team makes it.
    generated: list[dict] = []
    from common import exec as exec_mod
    for argv in template.get("generate") or []:
        try:
            r = exec_mod.run([str(a) for a in argv], cwd=work, check=False)
            generated.append({"command": " ".join(map(str, argv)), "exitCode": r.code, "output": (r.stdout + r.stderr)[-1500:]})
        except Exception as e:  # noqa: BLE001 - the tool is not on this machine: the check says what is missing
            generated.append({"command": " ".join(map(str, argv)), "exitCode": None, "output": f"{type(e).__name__}: {e}"})
    return {"added": added, "generated": generated}


def apply(work: str, template: dict, *, scaffold: bool, theme: dict | None = None) -> dict:
    """``stamp`` and, when ``scaffold`` and the tree holds no code yet, ``lay_down``: a template written into a new
    project in one call. A run's setup does the two in separate steps: ``stamp``, then ``scaffold_project`` (swarm/tasks.py)
    lays down, names, installs, checks and commits, for the first run on a new project whatever its kind."""
    fresh = scaffold and not has_code(work)
    stamped = stamp(work, template, checks=scaffold, theme=theme)
    laid = lay_down(work, template, theme) if fresh else {"added": [], "generated": []}
    return {**stamped, "scaffolded": fresh, **laid}


# ── the scaffold step: a new project made deterministically, before any agent works ─────────────────────────────────
SCAFFOLD_STATE = os.path.join(IN_TREE, "scaffold.json")


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return s or "app"


_GENERATED = re.compile(r"^// Code generated .* DO NOT EDIT\.$", re.M)


def _rename_module(text: str, module: str, new: str) -> str:
    """The Go module path renamed in a file: everywhere in code a person wrote; in a generated file only in its import
    lines. protoc-gen-go embeds the module path in the length-prefixed bytes of its raw descriptors, and rewriting it
    there made the renamed api-grpc-go panic at init (slice bounds out of range in filedesc.unmarshalSeed, 2026-12-04)."""
    pattern = re.compile(rf'(?<![\w./-]){re.escape(module)}(?=[/"\s]|$)')
    if not _GENERATED.search(text):
        return pattern.sub(new, text)
    return re.sub(r'(?m)^(\s*(?:import\s+)?(?:\w+\s+)?")([^"]+)(")', lambda m: m.group(1) + pattern.sub(new, m.group(2)) + m.group(3), text)


def name_project(work: str, project: str) -> list[str]:
    """Give the scaffold the project's name where a name is only a label: the root `package.json`'s name, the Go
    module path (and the imports that spell it), the README's title. Python and Dart package names stay: imports use
    them, and renaming them is the kind of change a build makes, not a scaffold."""
    s = slug(project)
    changed = []

    def rewrite(rel: str, fn) -> None:
        path = os.path.join(work, rel)
        try:
            with open(path, encoding="utf-8") as fh:
                old = fh.read()
        except OSError:
            return
        new = fn(old)
        if new != old:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(new)
            changed.append(rel)

    rewrite("package.json", lambda t: re.sub(r'("name"\s*:\s*")[^"]*(")', rf"\g<1>{s}\g<2>", t, count=1))
    module = ""
    try:
        with open(os.path.join(work, "go.mod"), encoding="utf-8") as fh:
            m = re.match(r"\s*module\s+(\S+)", fh.read())
            module = m.group(1) if m else ""
    except OSError:
        pass
    if module and module != s:
        for base, dirs, names in os.walk(work):
            dirs[:] = [d for d in dirs if d not in _SKIP and not d.startswith(".")]
            for n in names:
                if n == "go.mod" or n.endswith(".go"):
                    rel = os.path.relpath(os.path.join(base, n), work)
                    rewrite(rel, lambda t: _rename_module(t, module, s))
        # A new module path sorts the imports differently: gofmt puts them back in order (the probe of 2026-11-28 found
        # the renamed scaffold failing its own gofmt check).
        go_files = [os.path.join(work, rel) for rel in changed if rel.endswith(".go")]
        if go_files and shutil.which("gofmt"):
            from common import exec as exec_mod
            exec_mod.run(["gofmt", "-w", *go_files], cwd=work, check=False)
    rewrite("README.md", lambda t: re.sub(r"\A# [^\n]*", f"# {project}", t, count=1))
    return changed


def scaffold_record(work: str) -> dict:
    return _read_json(os.path.join(work, SCAFFOLD_STATE))


def scaffold_text(work: str, commit: str = "", *, prompt: bool = False) -> str:
    """What the agents are told about a project the harness scaffolded: build on it, never bootstrap again. The record
    is committed with the scaffold, so it cannot name its own commit: the prompt adds it (``commit``)."""
    rec = scaffold_record(work)
    if not rec:
        return ""
    checks = rec.get("checks") or []
    green = bool(checks) and all(c.get("exitCode") == 0 for c in checks)
    ran = "; ".join(f"`{c.get('command')}` {'passed' if c.get('exitCode') == 0 else 'FAILED'} in "
                    f"{round(float(c.get('seconds') or 0))} s" for c in checks)
    lines = ["", "## The project is already scaffolded", "",
             f"The harness laid this project down from the template `{rec.get('template')}` in the commit "
             f"\"{rec.get('message')}\"" + (f" (`{commit[:12]}`)" if commit else "") + ", "
             f"before any agent worked: the scaffold, its design files and its generators, dependencies installed and "
             f"locked, the first build and tests run ({ran or 'no check'}).", ""]
    # The app's AGENTS.md outlives this run: it says only what stays true. A failed first check is this run's news,
    # said in its prompts (``prompt``).
    if green or not prompt:
        lines += ["- Build on it. Do NOT plan or do a setup, init or install item, and never run a project generator "
                  "(`npm create`, `npm init`, `create-*`, `django-admin startproject`, `rails new`, `spring init`, "
                  "`go mod init`, `cargo new`, `flutter create`) or re-create a file the scaffold has.",
                  "- Each new feature follows the example resource's layers and its tests; replace or remove the example "
                  "(`notes`) where the request has no use for it.",
                  "- Add a dependency only from the template's stack, with the ecosystem's own command, so the lockfile "
                  "stays in step."]
    else:
        tail = "\n".join(f"    {ln}" for ln in str((checks[-1] if checks else {}).get("output") or "").splitlines()[-15:])
        lines += ["- The scaffold's own check FAILED. Making it pass is the first work of the run, before any feature; "
                  "do not re-create the project to get there. Its last output:", "", tail]
    return "\n".join(lines) + "\n"


def scaffold_note(work: str, record: dict) -> None:
    """Record the scaffold in the tree (`.app-template/scaffold.json`) and say it in the app's AGENTS.md section."""
    os.makedirs(os.path.join(work, IN_TREE), exist_ok=True)
    with open(os.path.join(work, SCAFFOLD_STATE), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2)
    template = in_tree(work)
    if template:
        _agents_section(work, rules_text(template) + scaffold_text(work))


# ── the check ────────────────────────────────────────────────────────────────────────────────────────────────────
def _dependency_names(path: str, text: str) -> set[str]:
    name = os.path.basename(path)
    out: set[str] = set()
    if name == "package.json":
        try:
            pkg = json.loads(text)
        except ValueError:
            return out
        for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            out |= set((pkg.get(key) or {}).keys())
        return out
    if name == "go.mod":
        return set(re.findall(r"^\s*(?:require\s+)?([\w.\-]+/[\w.\-/]+)\s+v", text, re.M))
    if name == "pom.xml":
        return {f"{g}:{a}" for g, a in re.findall(r"<groupId>\s*([^<\s]+)\s*</groupId>\s*<artifactId>\s*([^<\s]+)\s*"
                                                  r"</artifactId>", text)}
    if name in ("build.gradle", "build.gradle.kts"):
        return {m for m in re.findall(r"['\"]([\w.\-]+:[\w.\-]+)(?::[^'\"]*)?['\"]", text)}
    if name == "pubspec.yaml":
        return set(re.findall(r"^\s{2}([a-z0-9_]+)\s*:", text, re.M))
    if name == "Cargo.toml":
        return set(re.findall(r"^\s*([A-Za-z0-9_\-]+)\s*=", text, re.M))
    # Python, by distribution name: pyproject.toml's dependency lists, or a requirements file's lines.
    if name == "pyproject.toml":
        import tomllib
        try:
            doc = tomllib.loads(text)
        except ValueError:
            return out
        project = doc.get("project") or {}
        specs = list(project.get("dependencies") or [])
        for group in (project.get("optional-dependencies") or {}, doc.get("dependency-groups") or {}):
            for items in group.values():
                specs += [s for s in items if isinstance(s, str)]
        specs += list((doc.get("build-system") or {}).get("requires") or [])
        specs += list((((doc.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}).keys())
    else:
        specs = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith(("#", "-"))]
    return {re.split(r"[\s<>=!~\[;@]", str(s).strip(), maxsplit=1)[0].lower() for s in specs if str(s).strip()}


def dependencies(work: str) -> dict[str, list[str]]:
    """Every dependency the app names, with the files naming it."""
    found: dict[str, list[str]] = {}
    for base, dirs, names in os.walk(work):
        dirs[:] = [d for d in dirs if d not in _SKIP and not d.startswith(".")]
        for name in names:
            if name in DEPENDENCY_FILES or (name.startswith("requirements") and name.endswith(".txt")):
                path = os.path.join(base, name)
                try:
                    with open(path, encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
                except OSError:
                    continue
                for dep in _dependency_names(path, text):
                    found.setdefault(dep, []).append(os.path.relpath(path, work))
    return found


def _forbidden(dep: str, pattern: str) -> bool:
    pattern = pattern.lower()
    dep = dep.lower()
    return dep == pattern or (pattern.endswith("*") and dep.startswith(pattern[:-1]))


def check(work: str, *, run: str = "") -> dict:
    """``{"applies", "ok", "problems", "summary"}`` for the template the tree carries."""
    from common import auth_gateway
    problems = auth_gateway.problems(work, run)
    template = in_tree(work)
    if not template:
        return {"applies": bool(problems), "ok": not problems, "problems": problems,
                "summary": "no app template in this tree"}
    for path in required_layout(template):
        # A pattern (`src/*/__init__.py`) stands for a name the app chooses: a library's package is named after it.
        if not (glob.glob(os.path.join(work, path)) if any(c in path for c in "*?[") else os.path.exists(os.path.join(work, path))):
            problems.append(f"layout: `{path}` is missing ({template['layout'][path]})")
    deps = dependencies(work)
    for d in template.get("dependencies") or []:
        for pattern in d.get("forbid") or []:
            for dep, files in sorted(deps.items()):
                if _forbidden(dep, pattern):
                    problems.append(f"dependency stack: `{dep}` ({', '.join(sorted(set(files)))}) is forbidden for "
                                    f"{d.get('role')}: use {d.get('use')}")
    for need in template.get("requiredDependencies") or []:
        if not any(_forbidden(dep, need) for dep in deps):
            problems.append(f"dependency stack: `{need}` is not a dependency of the app")
    try:
        with open(os.path.join(work, ".cc", "checks.json"), encoding="utf-8") as fh:
            have = {str(c.get("id")): str(c.get("command")) for c in json.load(fh) if isinstance(c, dict)}
    except (OSError, ValueError, AttributeError):
        have = {}
    for c in template.get("checks") or []:
        if have.get(c["id"]) != c["command"]:
            problems.append(f"checks: `{c['id']}` must stay in .cc/checks.json as `{c['command']}`")
    design = {}
    from common import ux_themes
    if (template.get("ux") or {}).get("design") and os.path.isdir(os.path.join(work, ux_themes.IN_TREE)):
        from common import design_check
        design = design_check.check(work, root=ux_themes.IN_TREE)
        if design.get("applies") and not design.get("ok"):
            problems += [f"design: token {t} is not defined in the app" for t in design.get("missing") or []][:40]
            problems += [f"design: {d}" for d in design.get("different") or []][:40]
            problems += [f"design: a colour outside the design system: {s}" for s in design.get("stray") or []][:80]
    ok = not problems
    summary = (f"the app keeps to its template `{template['id']}`: layout, dependency stack, checks"
               + (" and design" if design.get("applies") else "") if ok else
               f"{len(problems)} thing(s) off the template `{template['id']}`")
    return {"applies": True, "ok": ok, "problems": problems, "summary": summary, "template": template["id"]}


def report(result: dict) -> str:
    if result.get("ok"):
        return str(result.get("summary") or "")
    return "\n".join([str(result["summary"]), "",
                      f"The template is in {IN_TREE}/RULES.md (and the app's AGENTS.md). It is a MUST: change the app, "
                      "not the template.", ""] + [f"- {p}" for p in result.get("problems") or []])
