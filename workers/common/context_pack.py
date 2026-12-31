"""What an agent would otherwise go and read, handed to it in its prompt (`{{context}}`).

Agents spent most of their commands finding things the harness already knows: in the 79 sessions of three runs
73% of commands were reading (`sed -n` 204, `rg` 52, `nl` 38, `board show` 45, `find` 23, `pwd` 20, `git log`
27), at about 35 seconds a command (one model round trip each), and every agent of a round read the same
documents. The pack gives them, once, up front:

* the round's part, the same for every agent of a round (so the backends cache it as a shared prompt prefix):
  where the agent is, what changed (the change log), the repository's map and how it is built, tested and
  started, and the documents the prompts point to;
* the agent's part: the files its item names, line-numbered (or, too large, their outline), and for a reviewer
  the diff of what its agent changed;
* the board as it is now (changes after that arrive by steer).

Plain functions over the working tree: no Conductor, no network. Cheap enough to build per session; the round's
part is cached in `.cc-cache/context/` by everything it read.
"""
from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import shlex
import stat

from common import git

CACHE_REL = os.path.join(".cc-cache", "context")
# The run this one continues, as setup found it (swarm/tasks.py ``earlier_run``): its id, kind, verdict, the commit
# it ended on, the commit it started from and where it stopped.
EARLIER_REL = os.path.join(".cc-cache", "earlier-run.json")
# The files and folders the person named for this run (the `contextFiles` input), as setup resolved them.
CONTEXT_FILES_REL = os.path.join(".cc-cache", "context-files.json")
SINCE_BUDGET = 14_000
RESULTS_BUDGET = 20_000    # the product review
QA_BUDGET = 40_000         # the QA digest: its index is whole whatever the budget; its details fill the rest
GIVEN_BUDGET = 40_000      # the person's context files
QA_REPORT_JSON = ".cc/qa/report.json"
PRODUCT_REVIEW = "product/review.md"
ROUND_BUDGET = 60_000      # characters of the round's part
DOC_BUDGET = 12_000        # characters of one document
ITEM_BUDGET = 40_000       # characters of the agent's own files
DESIGN_BUDGET = 60_000     # characters of one design document the item's brief cites (a component's design)
FILE_BUDGET = 16_000       # one file in full; over it, its outline
DIFF_BUDGET = 30_000
LOG_COMMITS = 15

# The documents the prompts send agents to read, in the order an agent needs them.
DOCS = (".cc/design.md", ".cc/checks.json", ".cc/qa/app.json", ".cc/qa/risk-map.json", ".cc/qa/expectations.md",
        ".cc/qa/suites.json", ".cc/qa/report.md", "README.md")
BUILD_FILES = ("package.json", "Makefile", "pyproject.toml", "go.mod", "Cargo.toml", "pom.xml", "build.gradle",
               "docker-compose.yml", "compose.yml")

_OUTLINE = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
                      r"(?:def|class|function|func|interface|type|struct|enum|impl|trait|module|object)\s+[\w$.]+"
                      r"|^\s*(?:export\s+)?(?:const|let|var)\s+[\w$]+\s*=\s*(?:async\s*)?(?:\(|function)"
                      r"|^\s*(?:public|private|protected|static)\s[^=;]*\(")


def _read(path: str, limit: int = 0) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(limit + 1 if limit else -1)
    except OSError:
        return ""


def _git(work: str, *args: str) -> str:
    try:
        return git.git(work, *args, check=False).stdout or ""
    except Exception:  # noqa: BLE001 - a tree that is not a repository has no log to show
        return ""


def _cut(text: str, budget: int, path: str) -> str:
    """A document within its budget: in full, or its headings and first lines and where the rest is."""
    if len(text) <= budget:
        return text
    lines = text.splitlines()
    heads = [f"{n + 1}: {line}" for n, line in enumerate(lines) if line.startswith("#")][:60]
    head = text[: budget // 2].rsplit("\n", 1)[0]
    return (f"{head}\n\n[... {len(text) - len(head)} more characters: read `{path}` for the rest. Its headings, by "
            "line:]\n" + "\n".join(heads))


def numbered(text: str) -> str:
    return "\n".join(f"{n:>5}  {line}" for n, line in enumerate(text.splitlines(), 1))


def outline(text: str, limit: int = 200) -> str:
    """Each definition of a source file with its line: enough to go straight to the right lines."""
    found = [f"{n:>5}  {line.strip()[:140]}" for n, line in enumerate(text.splitlines(), 1) if _OUTLINE.match(line)]
    return "\n".join(found[:limit]) + (f"\n  ... {len(found) - limit} more" if len(found) > limit else "")


def repo_map(files: list[str]) -> str:
    """The tracked files by directory, two levels deep, with counts; the top level's files by name."""
    top = sorted(f for f in files if "/" not in f)
    dirs: dict[str, int] = {}
    for f in files:
        parts = f.split("/")
        if len(parts) > 1:
            key = "/".join(parts[:2]) + ("/" if len(parts) > 2 else "")
            dirs[key] = dirs.get(key, 0) + 1
    lines = [f"{len(files)} tracked files. Top level: " + ", ".join(top[:60])]
    lines += [f"  {d}{'' if d.endswith('/') else ''}  ({n} file{'s' if n != 1 else ''})" for d, n in sorted(dirs.items())[:120]]
    return "\n".join(lines)


def build_entry_points(work: str, files: list[str]) -> str:
    """How the project is built, tested and started, as its own files say."""
    out = []
    for f in files:
        name = os.path.basename(f)
        if f.count("/") > 1 or name not in BUILD_FILES and not re.match(r"(start|run|dev|setup)[\w-]*\.sh$", name):
            continue
        text = _read(os.path.join(work, f), 40_000)
        if name == "package.json":
            try:
                scripts = json.loads(text).get("scripts") or {}
            except ValueError:
                scripts = {}
            if scripts:
                out.append(f"`{f}` scripts: " + "; ".join(f"{k}: {v}" for k, v in list(scripts.items())[:20]))
        elif name == "Makefile":
            targets = re.findall(r"^([A-Za-z0-9_.-]+):(?!=)", text, flags=re.M)
            if targets:
                out.append(f"`{f}` targets: " + ", ".join(dict.fromkeys(targets[:40])))
        elif name == "pyproject.toml":
            sections = re.findall(r"^\[([^\]]+)\]", text, flags=re.M)
            out.append(f"`{f}` sections: " + ", ".join(sections[:20]))
        elif name.endswith(".sh"):
            out.append(f"`{f}` (first lines):\n" + "\n".join(text.splitlines()[:12]))
        else:
            out.append(f"`{f}` is present")
    return "\n".join(out)


def _design_docs(work: str) -> list[str]:
    """The design documents `.cc/design.md` names, or all of `design/` when it names none."""
    folder = os.path.join(work, "design")
    if not os.path.isdir(folder):
        return []
    have = sorted(f"design/{n}" for n in os.listdir(folder) if n.endswith(".md"))
    named = [d for d in have if d in _read(os.path.join(work, ".cc", "design.md"))]
    return named or have


# What a product team handed over (docs/PRODUCT.md): who the product is for, the journeys it must meet, and what to
# build in what order. A build started from a product run had them only as names in its request, read or not by each
# agent, and one merged first and started with a person's own request had nothing (2026-11-21).
PRODUCT_DOCS = ("product/brief.md", "product/bar.md", "product/roadmap.md", "product/decisions.md", "product/README.md",
                "product/requirements.md", "product/spec.md", "product/prd.md", "product/roadmap.json",
                "product/journeys.json", "PRD.md", "prd.md", "docs/PRD.md", "docs/prd.md", "docs/product.md", "PRODUCT.md")


def product_sources(work):
    """Use the same supplied documents for sizing and the shared plan."""
    root = os.path.realpath(work)
    for name in PRODUCT_DOCS:
        path = os.path.join(root, name)
        if os.path.isfile(path) and os.path.realpath(path).startswith(root + os.sep):
            yield name


def _docs(work: str) -> list[str]:
    """The brief and its checks first: under the round's cap, `.cc/checks.json` came after the product and design
    documents and was the first thing cut."""
    return [d for d in (DOCS[:2] + tuple(product_sources(work)) + tuple(_design_docs(work)) + DOCS[2:])
            if os.path.isfile(os.path.join(work, d))]


# Read whole, up to a design's budget: the contract the checks use is at the end of `.cc/design.md` (swarm_plan.md),
# and the seams at the end of `design/architecture.md`; a cut at 12K kept the top and lost both.
WHOLE_DOCS = (".cc/design.md", "design/architecture.md")


def _doc_text(work: str, path: str) -> str:
    text = _read(os.path.join(work, path), DOC_BUDGET * 4)
    if path == ".cc/checks.json":
        try:  # each check as an agent needs it: what it runs, its script, its level and what it proves
            text = "\n".join(f"- {c.get('id')} [{c.get('level') or '?'}]: `{c.get('command')}`"
                             + (f" (script `{c.get('file')}`)" if c.get("file") else "")
                             + (f": {' '.join(str(c['scenario']).split())}" if c.get("scenario") else "")
                             for c in json.loads(text) if isinstance(c, dict))
        except ValueError:
            pass
    elif path == ".cc/qa/suites.json":
        try:
            text = "\n".join(f"- {t.get('id')} [{t.get('suite')}]: `{t.get('command')}`" for t in json.loads(text) if isinstance(t, dict))
        except ValueError:
            pass
    elif path == ".cc/qa/risk-map.json":
        try:
            text = "\n".join(f"- {r.get('id')} [{r.get('risk')}, {r.get('class')}] {r.get('area')}: {r.get('hypothesis')} "
                             f"({', '.join(r.get('files') or [])})" for r in (json.loads(text).get("risks") or []))
        except (ValueError, AttributeError):
            pass
    if path in WHOLE_DOCS:
        return _cut(_read(os.path.join(work, path), DESIGN_BUDGET * 2), DESIGN_BUDGET, path)
    return _cut(text, DOC_BUDGET if path != "README.md" else DOC_BUDGET // 2, path)


def _touched(log: str, per_commit: int = 12) -> str:
    """Each commit's files, at most a dozen each: one commit of ninety screenshots is not ninety lines."""
    out, files, head = [], [], ""

    def flush():
        if head:
            out.append(head)
            out.extend(f"  {f}" for f in files[:per_commit])
            if len(files) > per_commit:
                out.append(f"  ... and {len(files) - per_commit} more")
    for line in log.splitlines():
        if line.startswith("--- "):
            flush()
            head, files = line[4:], []
        elif line.strip():
            files.append(line.strip().replace("\t", " "))
    flush()
    return "\n".join(out)


def _known(work: str, commit: str) -> bool:
    return bool(commit) and bool(_git(work, "cat-file", "-t", commit).strip() == "commit")


def since_part(work: str) -> str:
    """What changed since the run this one continues, and where that run stopped: the state a continuing lead or
    agent would otherwise rebuild by reading the tree. A follow-up's plan cost 2.2 times a fresh one ($2.43 against
    $1.11 over the last 60 runs), 80% of its commands reads, and a QA plan's 94%: each one re-audited what the
    earlier run had already established. When nothing changed since, what the earlier run itself changed."""
    try:
        with open(os.path.join(work, EARLIER_REL), encoding="utf-8") as fh:
            e = json.load(fh)
    except (OSError, ValueError):
        return ""
    if not isinstance(e, dict) or not e.get("run"):
        return ""
    run, commit, base = str(e["run"]), str(e.get("commit") or ""), str(e.get("base") or "")
    head = _git(work, "rev-parse", "HEAD").strip()
    verdict = str(e.get("verdict") or e.get("status") or "finished")
    lines = [f"## Since the earlier run ({e.get('kind') or 'run'} {run[:8]}, {verdict})",
             "This run continues it. What it established holds unless a change below touches it: read only the files "
             "these changes name and what the request needs, not the whole tree again."]
    if _known(work, commit):
        if commit == head or _git(work, "rev-parse", f"{commit}^{{tree}}").strip() == _git(work, "rev-parse", "HEAD^{tree}").strip():
            lines.append(f"Nothing has changed since it ended: HEAD has exactly its last commit's tree (`{commit[:12]}`).")
        else:
            log = _git(work, "log", "--format=%h %s", f"{commit}..HEAD").strip().splitlines()
            stat = _git(work, "diff", "--stat=160", commit, "HEAD").strip()
            lines.append(f"What changed since it ended (`{commit[:12]}`..HEAD"
                         + (f", {len(log)} commit(s)" if log else "") + "):")
            if log:
                lines.append("\n".join(log[:20]) + ("\n…" if len(log) > 20 else ""))
            lines.append(stat or "(no file differs)")
        if _known(work, base) and base != commit:
            done = _git(work, "diff", "--stat=160", base, commit).strip()
            if done:
                lines.append(f"What the earlier run itself changed (`{base[:12]}`..`{commit[:12]}`):\n{done}")
    elif commit:
        lines.append(f"Its last commit `{commit[:12]}` is not in this tree's history: the change log above is what "
                     "this tree has.")
    if e.get("brief"):
        lines.append(str(e["brief"]).strip())
    text = "\n\n".join(lines)
    return text if len(text) <= SINCE_BUDGET else text[:SINCE_BUDGET].rsplit("\n", 1)[0] + "\n[cut to size]"


def _fresh(work: str, path: str) -> str:
    """When a result was written and whether the code changed after it: a build acts on it as it stands, and reads
    again only what changed since."""
    last = _git(work, "log", "-1", "--date=short", "--format=%h %ad", "--", path).strip().split()
    if not last:
        return "written in this tree, not committed yet"
    changed = [f for f in _git(work, "diff", "--name-only", last[0], "HEAD", "--", ".", ":(exclude).cc",
                                ":(exclude).cc-cache", ":(exclude).cc-worktrees", ":(exclude)product").splitlines() if f]
    when = f"written at `{last[0]}` ({last[1] if len(last) > 1 else ''})"
    if not changed:
        return when + "; no code has changed since: it describes the code as it is now"
    return (when + f"; {len(changed)} file(s) of the code changed since, so what it says about these may be stale: "
            + ", ".join(changed[:15]) + (" …" if len(changed) > 15 else ""))


def _qa_digest(work: str, budget: int = 0) -> str:
    """The QA report a build fixes, as the build needs it: each defect with its cause and every failing test with the
    command that runs it, what it expected and what it got. The report a fix run was handed (`.cc/qa/report.md`, 45 KB
    for the cms app's QA run) was cut to its headings by the document budget, so every fixer read the report and the
    tests again for what the harness had already established."""
    try:
        with open(os.path.join(work, QA_REPORT_JSON), encoding="utf-8") as fh:
            r = json.load(fh)
    except (OSError, ValueError):
        return ""
    if not isinstance(r, dict):
        return ""
    failing = {str(f.get("id")): f for f in r.get("findings") or [] if isinstance(f, dict)
               and str(f.get("status") or "") in ("confirmed", "intermittent")}
    lines = [f"### QA: {r.get('verdict') or 'no verdict'} ({_fresh(work, QA_REPORT_JSON)})",
             "Counts: " + ", ".join(f"{k} {v}" for k, v in (r.get("counts") or {}).items()),
             str(r.get("assessment") or "").strip()[:2500]]

    # Two parts. THE INDEX is never cut: every defect, its cause, and each failing test's id and command. THE DETAILS
    # (expected, got, the cause's reasoning) fill what is left of the budget. Cutting the whole digest to half its
    # budget handed fix run R113's lead 5 of 33 defects, and it spent 4 of its 7 commands reading
    # `.cc/qa/report.json` for the other 28 and their tests' commands.
    defects = [d for d in r.get("defects") or [] if isinstance(d, dict)]
    grouped = {str(t) for d in defects for t in d.get("tests") or []}
    loose = [k for k in failing if k not in grouped]
    index = ["#### Every defect and its failing tests (the index: complete)"]
    for n, d in enumerate(defects, 1):
        index.append(f"{n}. [{d.get('severity')}] {str(d.get('title') or '')[:220]} (cause {d.get('cause')})")
        index += [f"   - `{t}`: `{failing[str(t)].get('command')}`" for t in d.get("tests") or [] if str(t) in failing]
    if loose:
        index.append("Failing tests no defect groups:")
        index += [f"   - `{k}`: `{failing[k].get('command')}`" for k in loose]

    def detail(f: dict) -> str:
        cause = f.get("rootCause") if isinstance(f.get("rootCause"), dict) else {}
        at = f"{cause.get('file')}:{cause.get('line')}" if cause.get("file") else ""
        return (f"- `{f.get('id')}` ({f.get('status')}, {f.get('runsText') or ''})\n"
                f"  expected: {str(f.get('expected') or '')[:200]}\n  got: {str(f.get('observed') or '')[:260]}"
                + (f"\n  cause: {at}: {str(cause.get('why') or '')[:300]}" if at else ""))
    signals = [str(s) for s in r.get("signals") or []][:8]
    tail = (["Signals (errors seen in the page or the log while tests passed):\n" + "\n".join(f"- {s[:240]}" for s in signals)]
            if signals else [])
    head = "\n".join(x for x in lines + index + tail if x)
    order = [str(t) for d in defects for t in d.get("tests") or [] if str(t) in failing] + loose
    budget = budget or QA_BUDGET
    details, used, left = ["#### What each failing test expected and got, and why"], len(head), []
    for k in dict.fromkeys(order):
        text = detail(failing[k])
        if used + len(text) > budget:
            left.append(k)
            continue
        details.append(text)
        used += len(text) + 1
    if left:
        details.append(f"[{len(left)} test(s) without details here: each is `findings[]` with its id in `{QA_REPORT_JSON}`; "
                       "read only the ones your work needs]")
    return head + ("\n\n" + "\n".join(details) if len(details) > 1 or left else "")


def results_part(work: str) -> str:
    """What QA and the product review found about this code, so a build starts on the fixes, not on finding them
    again: the QA report's defects and failing tests, and the product review as it stands."""
    qa_text = _qa_digest(work)
    review = _read(os.path.join(work, PRODUCT_REVIEW), RESULTS_BUDGET * 2)
    if not qa_text and not review:
        return ""
    parts = ["## What QA and the product review found",
             "These results are established: the harness reproduced each QA failure on fresh copies, and the product "
             "review checked each finding against its evidence. Act on them; do not re-run the review, re-read the "
             "tests or re-derive the causes unless a change since (named beside each) touches them."]
    if qa_text:
        parts.append(qa_text)  # sized by _qa_digest itself: the index whole, the details within QA_BUDGET
    if review:
        parts.append(f"### Product review: `{PRODUCT_REVIEW}` ({_fresh(work, PRODUCT_REVIEW)})\n"
                     + _cut(review, RESULTS_BUDGET, PRODUCT_REVIEW))
    return "\n\n".join(parts)


_CITED = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:mjs|cjs|js|jsx|ts|tsx|py|go|rb|java|kt|swift|dart|rs|css|"
                    r"html|sql))(?::\d+)?")


def cited_files(work: str) -> list[str]:
    """The tree's code files that the product review and QA's defects cite: the review's first (it is the newer, and
    a QA report written 74 files ago crowded it out), each by how often it is cited. What a lead planning the fixes
    reads next: fix build R261's lead spent 15 of its 17 commands reading `store.mjs`, `app.mjs`, `router.mjs` and
    the dialogs the review's findings named by file and line."""
    review = _read(os.path.join(work, PRODUCT_REVIEW), RESULTS_BUDGET * 4)
    text = ""
    try:
        with open(os.path.join(work, QA_REPORT_JSON), encoding="utf-8") as fh:
            r = json.load(fh)
        text += "\n" + "\n".join(str(d.get("cause") or "") for d in r.get("defects") or [] if isinstance(d, dict))
        text += "\n" + "\n".join(str((f.get("rootCause") or {}).get("file") or "") for f in r.get("findings") or []
                                 if isinstance(f, dict) and isinstance(f.get("rootCause"), dict)
                                 and str(f.get("status") or "") in ("confirmed", "intermittent"))
    except (OSError, ValueError, AttributeError):
        pass
    tracked = set(_git(work, "ls-files").splitlines())
    by_name: dict[str, list[str]] = {}
    for f in tracked:
        by_name.setdefault(os.path.basename(f), []).append(f)
    def count(source: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for m in _CITED.finditer(source):
            p = m.group(1)
            hits = [p] if p in tracked else [f for f in by_name.get(os.path.basename(p), [])
                                             if f.endswith("/" + p) or "/" not in p]
            if len(hits) == 1 and not hits[0].startswith(("product/", ".cc/")):
                out[hits[0]] = out.get(hits[0], 0) + 1
        return out
    by_review, by_qa = count(review), count(text)
    return sorted({*by_review, *by_qa}, key=lambda f: (-by_review.get(f, 0), -by_qa.get(f, 0), f))


def lead_part(work: str) -> str:
    """For a session with no item of its own (a lead planning or judging): the files the results cite, line-numbered
    (or their outline) within the item budget."""
    files = cited_files(work)
    if not files:
        return ""
    parts, used, outlined = ["## The files QA and the product review cite, most cited first"], 0, []
    for f in files:
        text = _read(os.path.join(work, f), FILE_BUDGET * 8)
        if not text:
            continue
        if len(text) <= FILE_BUDGET and used + len(text) <= ITEM_BUDGET:
            parts.append(f"### `{f}` (line-numbered, as it is now)\n```\n{numbered(text)}\n```")
            used += len(text)
        elif len(outlined) < 12:
            outlined.append(f)
            parts.append(f"### `{f}`: {len(text.splitlines())} lines. Its definitions, by line:\n```\n{outline(text)}\n```")
    return "\n\n".join(parts) if len(parts) > 1 else ""


TEMPLATE_BUDGET = 80_000   # characters of the app template's files (the templates' layouts are 1 to 163 KB)


def template_files(work: str) -> list[tuple[str, str]]:
    """The tracked files the tree's app template names in its `layout` (`.app-template/template.json`), in its order,
    each with what the template says it is: a folder of the layout stands for the tracked files under it."""
    from common import app_templates
    layout = app_templates.in_tree(work).get("layout")
    if not isinstance(layout, dict):
        return []
    tracked = [f for f in _git(work, "ls-files").splitlines() if f]
    out: dict[str, str] = {}
    for key, what in layout.items():
        key = str(key).strip("/")
        for f in [f for f in tracked if f == key or f.startswith(key + "/")]:
            out.setdefault(f, str(what or ""))
    return list(out.items())


def _files_part(work: str, heading: str, files: list[tuple[str, str]], *,
                planning: bool = False, compact: bool = False) -> tuple[str, bool]:
    """Each file whole, or its outline when it is large or the budget is spent; and whether every file was whole
    but the large ones."""
    parts, used, whole = [heading], 0, True
    budget = TEMPLATE_BUDGET + OUTLINE_BUDGET if planning else TEMPLATE_BUDGET
    for f, what in files:
        if planning:
            text, partial = _source_text(work, f, FILE_BUDGET * 8)
            if partial or (not text and os.path.islink(os.path.join(work, f))):
                whole = False
        else:
            text = _read(os.path.join(work, f), FILE_BUDGET * 8)
        if not text:
            continue
        label = f"`{f}`: {what}" if what else f"`{f}`"
        block = f"### {label}\n```\n{text.rstrip()}\n```"
        definitions = outline(text) if compact and len(text) > FILE_BUDGET // 4 else ""
        shorten = bool(definitions) and len(definitions) < len(text)
        if not shorten and len(text) <= FILE_BUDGET and used + (len(block) + 2 if planning else len(text)) <= budget:
            parts.append(block)
            used += len(block) + 2 if planning else len(text)
        else:
            whole = whole and (shorten or len(text) > FILE_BUDGET)
            definitions = definitions or outline(text)
            if planning and not definitions:
                definitions = text[:600]
            block = f"### {label}. {len(text.splitlines())} lines, outline:\n```\n{definitions}\n```"
            if planning:
                used += len(block) + 2
                if used > budget:
                    whole = False
                    break
            parts.append(block)
    return ("\n\n".join(parts) if len(parts) > 1 else ""), whole


def template_part(work: str) -> str:
    """The app template's own files, read by the harness before the session starts. Without them the todo-app lead of
    run R237 spent 296 s of 334 reading 19 of them in five turns (its pack held 2, picked by the request's words,
    and "todo" names none of a template whose example is notes), and its agents read the same files again."""
    files = template_files(work)
    return _files_part(work, "## The app template's files, as they are now (the template's layout: each one, what it "
                             "is for)", files)[0] if files else ""


# What a project's tree holds that is not its code: the harness's and the template's folders (their rules reach the
# lead through the stack guide, the checks through `.cc/checks.json` in the round's part), the product team's
# documents, CI, lock files and notices. The repository guide is in every prompt already.
NOT_CODE_DIRS = (".app-template/", ".ux-theme/", ".cc/", ".cc-cache/", ".cc-worktrees/", "design/", "product/",
                 "openspec/", ".github/")
NOT_CODE_FILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "go.sum", "Cargo.lock", "poetry.lock", "uv.lock",
                  "Gemfile.lock", "composer.lock", "AGENTS.md", "AGENT.md", "CLAUDE.md", "LICENSE", "NOTICE"}


def code_files(work: str) -> list[str]:
    """The project's own code: tracked text files outside the harness's, the template's and the documents' folders."""
    return [f for f in _git(work, "ls-files").splitlines()
            if f and not f.startswith(NOT_CODE_DIRS) and f.split("/")[-2:-1] != ["design"]
            and os.path.basename(f) not in NOT_CODE_FILES and not os.path.basename(f).lower().startswith("license")
            and "/licenses/" not in f and _is_text(os.path.join(work, f))]


OUTLINE_BUDGET = 40_000


def outline_part(work: str) -> str:
    """Every source file's definitions, by line, for a lead whose project is too large to give whole: it goes to the
    lines it needs instead of reading whole files and grepping. Run R259's lead read a 65-file game in 31 turns,
    batches of whole files and `sed`/`grep` dumps, its context growing from 36k to 130k tokens (2026-12-19). Scoped to
    the folders the person named (`contextFiles`), else the whole repository; left out when that does not fit, so it
    never fills with another project's files (that game lives in a repository beside an operating system)."""
    given = [p.strip("/") for p in _given_paths(work)]
    files = [f for f in code_files(work) if f.rsplit(".", 1)[-1] in _SOURCE
             and (not given or any(f == g or f.startswith(g + "/") for g in given))]
    parts, used = ["## Every source file's definitions, by line (read the lines you need: `Read` with an offset)"], 0
    for f in files:
        text = _read(os.path.join(work, f), FILE_BUDGET * 8)
        lines = outline(text, 60) if text else ""
        if not lines.strip():
            continue
        block = f"### `{f}`: {len(text.splitlines())} lines\n```\n{lines}\n```"
        used += len(block)
        if used > OUTLINE_BUDGET:
            return ""
        parts.append(block)
    return "\n\n".join(parts) if len(parts) > 1 else ""


def project_part(work: str) -> str | None:
    """The whole project, for a lead that plans in one answer instead of a session that reads (`coding_agent`
    `completion`): the template's files in its layout's order, then every other file of the project's code. None when
    the project does not fit, and the lead reads for itself. The todo lead of run R302 read nothing with the
    template's files in its prompt, and spent 479 s in nine turns of a session; the same prompt answered in one
    completion took 139 s at medium effort and 251 s at high (2026-12-19)."""
    if not work or not os.path.isdir(work):
        return None
    described = dict(template_files(work))
    code = [f for f in code_files(work) if f not in described]
    text, whole = _files_part(work, "## The project's files, as they are now (all of its code: read nothing else)",
                              [*described.items(), *[(f, "") for f in code]])
    return text if whole else None


def planning_part(work: str) -> tuple[str, bool]:
    """One source and outline allowance for the read-only graph planner. In 156bac63 a
    small overflow discarded every template source and required a full agent session.
    Keep the useful prefix even when the planner still needs to inspect omitted files."""
    if not work or not os.path.isdir(work):
        return "", False
    files = dict(template_files(work))
    for path in code_files(work):
        files.setdefault(path, "")
    heading = "## Current project files (large files are outlined)"
    entries = list(files.items())
    pack, complete = _files_part(work, heading, entries, planning=True)
    if not complete:
        # ea069217 missed six files because early files consumed the entire
        # allowance. Prefer more outlines to losing the tail of the inventory.
        compact, covered = _files_part(work, heading, entries, planning=True, compact=True)
        if covered:
            return compact, True
    return pack, complete


def _given_paths(work: str) -> list[str]:
    try:
        with open(os.path.join(work, CONTEXT_FILES_REL), encoding="utf-8") as fh:
            given = json.load(fh)
    except (OSError, ValueError):
        return []
    return [str(p) for p in given if str(p).strip()] if isinstance(given, list) else []


def _is_text(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return b"\0" not in fh.read(4096)
    except OSError:
        return False


def given_part(work: str) -> str:
    """The files and folders the person named for this run (`contextFiles`), in full up to their budget: a folder's
    text files one after another, its images and other binary files by path (open them when the work needs them)."""
    paths = _given_paths(work)
    if not paths:
        return ""
    files, listed, missing = [], [], []
    for p in paths:
        full = p if os.path.isabs(p) else os.path.join(work, p)
        if os.path.isfile(full):
            files.append(full)
        elif os.path.isdir(full):
            for base, dirs, names in os.walk(full):
                dirs[:] = sorted(d for d in dirs if d not in ("node_modules", ".git", ".cc-cache", ".cc-worktrees"))
                files += [os.path.join(base, n) for n in sorted(names)]
        else:
            missing.append(p)
    parts, used = ["## Files the person handed you for this run",
                   "Named in the run's `contextFiles`: read here, not again."], 0
    for full in dict.fromkeys(files):
        rel = os.path.relpath(full, work) if os.path.realpath(full).startswith(os.path.realpath(work) + os.sep) else full
        if not _is_text(full):
            listed.append(rel)
            continue
        text = _read(full, FILE_BUDGET * 4)
        if used + min(len(text), FILE_BUDGET) > GIVEN_BUDGET:
            listed.append(rel)
            continue
        text = _cut(text, FILE_BUDGET, rel)
        parts.append(f"### `{rel}`\n```\n{text}\n```")
        used += len(text)
    if listed:
        parts.append("Also named, not included here (images and other binary files, or over the budget): open them when "
                     "the work needs them:\n" + "\n".join(f"- `{x}`" for x in listed[:80]))
    if missing:
        parts.append("Named but not found: " + ", ".join(f"`{m}`" for m in missing))
    return "\n\n".join(parts)


def _given_stamp(work: str) -> str:
    out = []
    for p in _given_paths(work):
        full = p if os.path.isabs(p) else os.path.join(work, p)
        try:
            out.append(f"{p}:{os.path.getmtime(full):.3f}")
        except OSError:
            out.append(f"{p}:-")
    return "|".join(out)


# The docs a blind first look must not see: what the product team meant it to be. Run R130's reviewers all read
# the brief, the bar and the mocks first, so none of them could say what a newcomer takes the product to be.
BLIND_LENSES = ("narrative",)


def _blind_docs(docs: list[str]) -> list[str]:
    return [d for d in docs if d == ".cc/checks.json"]


def round_part(work: str, *, blind: bool = False) -> str:
    """The part every agent of a round gets, cached by everything it read. ``blind``: for a first look at the product
    as a newcomer meets it, only where things are and how it starts, none of what it was meant to be."""
    files = [f for f in _git(work, "ls-files").splitlines() if f]
    head = _git(work, "rev-parse", "HEAD").strip()
    # The harness's own caches are not the tree's state (this pack is written into one of them).
    status = "\n".join(line for line in _git(work, "status", "--short").splitlines()
                       if ".cc-cache/" not in line and ".cc-worktrees/" not in line).strip()
    docs = _docs(work)
    if os.path.isfile(os.path.join(work, QA_REPORT_JSON)):
        docs = [d for d in docs if d != ".cc/qa/report.md"]  # its digest is in the results part
    if blind:
        docs = _blind_docs(docs)
    stamp = "|".join(f"{d}:{os.path.getmtime(os.path.join(work, d)):.3f}"
                     for d in [*docs, EARLIER_REL, QA_REPORT_JSON, PRODUCT_REVIEW, CONTEXT_FILES_REL]
                     if os.path.exists(os.path.join(work, d)))
    key = hashlib.sha256(f"{os.path.realpath(work)}|{head}|{status}|{stamp}|{_given_stamp(work)}|{blind}".encode()
                         ).hexdigest()[:20]
    cached = os.path.join(work, CACHE_REL, f"{key}.md")
    if os.path.isfile(cached):
        return _read(cached)
    branch = _git(work, "rev-parse", "--abbrev-ref", "HEAD").strip()
    log = _git(work, "log", f"-{LOG_COMMITS}", "--date=short", "--format=%h %ad %s").strip()
    touched = _touched(_git(work, "log", "-8", "--name-status", "--format=--- %h %s"))
    where = [
        "## Where you are",
        f"Working directory: `{os.path.realpath(work)}` (every path below is relative to it). Branch `{branch}`, "
        f"HEAD `{head[:12]}`.",
    ]
    if blind:
        parts = where + ["## The repository", repo_map(files), build_entry_points(work, files)]
    else:
        parts = where + [
            "## What changed (the change log, newest first)",
            log or "(no commits)",
            ("Files the last commits touched:\n" + touched) if touched else "",
            ("Uncommitted in the tree now (yours and your teammates'):\n" + "\n".join(status.splitlines()[:60])) if status else
            "Nothing is uncommitted in the tree.",
            since_part(work),
        ]
    # What QA and the product review found, and what the person handed over, have budgets of their own: cut with the
    # rest, they were the first thing lost (they come before the repository's documents).
    given = "" if blind else "\n\n".join(p for p in (results_part(work), given_part(work)) if p)
    rest = [] if blind else ["## The repository", repo_map(files), build_entry_points(work, files)]
    for d in docs:
        rest += [f"## `{d}`", _doc_text(work, d)]
    text = "\n\n".join(p for p in parts + rest if p)
    if len(text) > ROUND_BUDGET:
        text = text[:ROUND_BUDGET].rsplit("\n", 1)[0] + "\n\n[the rest of this context was cut to size: read the files named above]"
    if given:
        before = "\n\n".join(p for p in parts if p)
        text = before + "\n\n" + given + text[len(before):]
    try:
        os.makedirs(os.path.dirname(cached), exist_ok=True)
        with open(cached, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass
    return text


def _item_files(work: str, item: dict) -> list[str]:
    """The files an item names, and for a QA charter the files of its risks."""
    named = [str(f) for key in ("files", "owns") for f in (item.get(key) or []) if isinstance(f, str)]
    risks = set(map(str, item.get("risks") or []))
    if risks:
        try:
            with open(os.path.join(work, ".cc", "qa", "risk-map.json"), encoding="utf-8") as fh:
                for r in json.load(fh).get("risks") or []:
                    if str(r.get("id")) in risks:
                        named += [str(f) for f in r.get("files") or []]
        except (OSError, ValueError, AttributeError):
            pass
    out = []
    for f in dict.fromkeys(named):
        path = os.path.normpath(os.path.join(work, f.split(":")[0]))
        if path.startswith(os.path.realpath(work) + os.sep) or path.startswith(os.path.normpath(work) + os.sep):
            if os.path.isfile(path):
                out.append(os.path.relpath(path, work))
    return out


_DESIGN_CITE = re.compile(r"design/[\w./-]+\.md")


def _cited_designs(work: str, item: dict) -> list[str]:
    """The design documents an item's brief cites. A brief can name its component design
    (`Design: design/components/exec.md`); the round's part has room only for the top of `design/`, so build R260's
    agents were handed no component design at all."""
    text = " ".join(str(item.get(k) or "") for k in ("title", "brief", "acceptance"))
    shared = set(_docs(work))  # already in the round's part
    return [d for d in dict.fromkeys(_DESIGN_CITE.findall(text))
            if d not in shared and os.path.isfile(os.path.join(work, d))]


def _brief_files(work: str, item: dict) -> list[str]:
    """The files an item's brief names by path that exist. The todo lead of run R237 named 15 in its UI item's
    brief, and the agent read them one by one: the pack held at most five, picked by the brief's words. Not only the
    tracked ones: a check script the lead wrote this run is not committed yet when the items start (R259)."""
    text = " ".join(str(item.get(k) or "") for k in ("title", "brief", "acceptance"))
    return [p for p in dict.fromkeys(m.group(1) for m in _CITED.finditer(text))
            if not p.startswith((".cc-cache/", ".cc-worktrees/")) and os.path.isfile(os.path.join(work, p))]


def item_part(work: str, item: dict, *, review: bool = False, shown: set | None = None) -> str:
    """The design its brief cites, the files of this agent's item and those its brief names (each line-numbered, or its
    outline; not again one the template part holds), and for a reviewer the diff."""
    files = _item_files(work, item)
    files += [f for f in _brief_files(work, item) if f not in files and f not in (shown or set())]
    parts, used = [], 0
    for d in _cited_designs(work, item):
        parts.append(f"## `{d}` (the design this item builds to)\n" + _cut(_read(os.path.join(work, d), DESIGN_BUDGET * 2),
                                                                           DESIGN_BUDGET, d))
    if review:
        diff = _git(work, "diff", "HEAD", "--", *files) if files else _git(work, "diff", "HEAD")
        stat = _git(work, "diff", "HEAD", "--stat").strip()
        if stat:
            parts.append("## What changed in the tree since the round began\n" + stat)
        if diff.strip():
            parts.append("## The diff of this item's files\n```diff\n" + _cut(diff, DIFF_BUDGET, "git diff HEAD") + "\n```")
    for f in files:
        text = _read(os.path.join(work, f), FILE_BUDGET * 8)
        if not text:
            continue
        if len(text) <= FILE_BUDGET and used + len(text) <= ITEM_BUDGET:
            parts.append(f"## `{f}` (line-numbered, as it is now)\n```\n{numbered(text)}\n```")
            used += len(text)
        else:
            parts.append(f"## `{f}`: {len(text.splitlines())} lines, too large to include. Its definitions, by line:\n"
                         f"```\n{outline(text)}\n```")
    return "\n\n".join(parts)


def workstream_part(work: str, item: dict) -> str:
    """The approved interfaces, this owner's design and its exact test commands."""
    # An incremental owner has its current contract and component brief in the graph.
    # An older .cc/design.md may describe the behavior this request replaces.
    incremental = item.get("incrementalBrief")
    design, partial = ("", False) if incremental else _source_text(work, ".cc/design.md", ROUND_BUDGET)
    architecture, *sections = design.split("\n## ")
    title = item.get("title")
    section = next((s for s in sections if s.partition("\n")[0] == title), "")
    names = set(item.get("checks") or []) | set(item.get("fixes") or [])
    raw, truncated = _source_text(work, ".cc/checks.json", 512_000)
    checks = json.loads(raw) if raw and not truncated else []
    lines = [architecture, section]
    if isinstance(checks, list):
        for check in checks:
            if check.get("id") in names:
                lines.append(f"{check['id']} · {check.get('file', '')} · {check.get('command', '')}")
                if incremental and check.get("scenario") and check["id"] not in item.get("retainedChecks", []):
                    lines.append(check["scenario"])
                if check.get("fixCommand"):
                    lines.append("Repair selector: " + check["fixCommand"])
    if truncated or (not incremental and (partial or not section)):
        lines.append("Read any missing details from .cc/design.md and .cc/checks.json.")
    # c2b2ed42 and 8a068b22 each handed the same prerequisite paths to
    # siblings, which then spent separate tool turns opening each file.
    # Read only current sources. Never follow a link in the shared tree.
    left = PREFILL_BUDGET
    paths = _item_files(work, item)
    for path in sorted(paths, key=lambda p: bool(_words(p) & {"test", "tests", "spec"})):
        if (any(p.startswith(".") for p in path.split("/")) or
                _words(path) & {"secret", "secrets", "credentials", "privatekey", "keystore"} or
                path.rsplit(".", 1)[-1] not in _SOURCE | {"toml", "sql"}):
            continue
        source, partial = _source_text(work, path, left)
        if source and not partial:
            lines.append(f"### `{path}` (complete at start)\n```\n{source.rstrip()}\n```")
            left -= len(source)
            if left < 250:
                break
    return "\n".join(filter(None, lines))


def board_part(work: str) -> str:
    """The board as `board show` prints it now."""
    try:
        with open(os.path.join(work, ".cc-cache", "board", "board.json"), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return ""
    lines = ["## The board now (later posts reach you as they come)", "ITEMS:"]
    lines += [f"  - {it.get('id')} [{it.get('state')}] {str(it.get('title') or '')[:90]}" for it in d.get("items", [])[:60]]
    lessons = d.get("lessons", [])[-10:]
    if lessons:
        lines += ["RECENT LESSONS:"] + [f"  - ({x.get('by', '')}) {str(x.get('text', ''))[:200]}" for x in lessons]
    asks = d.get("directives", [])[-10:]
    if asks:
        lines += ["OPEN QUESTIONS / DIRECTIVES:"] + [f"  - ({x.get('by', '')}) {str(x.get('text', ''))[:200]}" for x in asks]
    return "\n".join(lines)


PREFILL_BUDGET = 12_000
_SOURCE = {"py", "go", "rs", "java", "kt", "swift", "dart", "rb", "ts", "tsx", "js", "jsx", "mjs", "cjs", "vue", "svelte",
           "css", "html", "c", "h", "cc", "cpp", "hpp", "cs", "scala", "php", "lua", "ex", "exs", "zig"}
_IGNORE = {"file", "files", "code", "project", "shared", "change", "build", "test", "tests", "src", "index", "app", "with", "from", "that", "this", "must", "should", "work", "check", "view", "page", "the", "and", "for"}
_UI_DEFAULTS = {"shell", "layout", "app", "stateview", "theme", "tokens"}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z][a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()))


def _source_text(work: str, path: str, limit: int) -> tuple[str, bool]:
    """Read a bounded UTF-8 regular file without following links in a shared, mutable checkout."""
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "", False
    try:
        directory = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return "", False
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                raw = os.read(fd, limit + 1)
                if b"\0" not in raw:
                    partial = len(raw) > limit
                    return codecs.getincrementaldecoder("utf-8")().decode(raw[:limit], final=not partial), partial
        finally:
            os.close(fd)
    except (OSError, UnicodeDecodeError):
        pass
    finally:
        os.close(directory)
    return "", False


def _screen_samples(work: str, paths: list[str]) -> str:
    samples = []
    for path in sorted(paths)[:20]:
        text, _ = _source_text(work, path, 8192)
        lines = [f"{number}: {line.strip()[:135]}" for number, line in enumerate(text.splitlines(), 1)
                 if re.search(r'<h1\b|<StateView\b|\bstyle=|aria-label=|accessibilityLabel[:(]|\.navigationTitle\(|Semantics\(', line)]
        if lines:
            samples.append(f"`{path}`\n" + "\n".join(lines[:3]))
    if not samples:
        return ""
    return "Screen samples (selected lines, not a complete audit):\n" + "\n".join(samples)[:4800]


def check_driver_evidence(work: str, checks: list[dict]) -> str:
    import shlex
    from swarm.spec import level
    signatures = (("browser/device", ("PLAYWRIGHT_SCENARIO", "page.goto(", "bin/device", "selenium.webdriver")),
                  ("in-process DOM", ("jsdom", "happy-dom")), ("module integration", ("ssrLoadModule(",)),
                  ("unit runner", ("node:test", "unittest", "pytest", "vitest")),
                  ("project build", ("npm run build", "tsc --noEmit")))
    rows = []
    for check in [entry for entry in checks if not level(entry)][:64]:
        try:
            parts = shlex.split(check["command"])
        except ValueError:
            continue
        path = next((part for part in parts if part.startswith(".cc/checks/")), "")
        if path:
            source, _ = _source_text(work, path, 24576)
            signals = [label for label, markers in signatures if any(marker in source for marker in markers)]
            if signals:
                rows.append(f"- {check['id']}: {', '.join(signals)}")
    return ("\nExisting check drivers (static evidence, not assigned levels). Use these alongside the commands and "
            "coverage above; inspect a script only if its level remains unclear.\n" + "\n".join(rows)) if rows else ""


def source_prefill(work: str, brief: str, supplied: str) -> str:
    """Rank tracked source names against the task; read only bounded candidates, without a model."""
    brief = brief[:8000]
    if not brief.strip():
        return ""
    terms = _words(brief) - _IGNORE
    ui = bool(terms & {"ux", "styling", "theme", "layout", "navigation", "accessibility"})
    broad_ui = ui and bool(terms & {"styling", "theme"}) and any(term.startswith("consisten") for term in terms)
    present = set(re.findall(r"^#{2,3} `([^`\n]+)`", supplied, re.M))
    ranked, screens = [], []
    for path in _git(work, "ls-files", "-z").split("\0"):
        parts = path.split("/")
        stem, _, ext = parts[-1].rpartition(".")
        guide = (ui and path == ".ux-theme/GUIDE.md") or (broad_ui and path == ".ux-theme/LIBRARY.md")
        if ((not guide and (ext not in _SOURCE or any(p.startswith(".") for p in parts)))
                or any(p in {"vendor", "node_modules", "dist", "build", "generated"} for p in parts)
                or not re.fullmatch(r"[\w./@+-]+", path) or path in present
                or _words(path) & {"secret", "secrets", "credentials", "privatekey", "keystore"}):
            continue
        if broad_ui and {"screens", "pages", "routes"}.intersection(parts[:-1]) and not _words(stem) & {"test", "spec"}:
            screens.append(path)
        matches = (_words(stem) | {stem.lower()}) & terms
        score = 6 * len(matches) + (12 if path in brief else 0) + (3 if guide else 0)
        if len(parts) > 1 and stem in {"index", "__init__", "mod"} and _words(parts[-2]) & terms:
            score += 7
        if ui and stem.lower() in _UI_DEFAULTS and (ext in {"tsx", "jsx", "vue", "svelte", "css", "html", "swift", "kt", "dart"}):
            score += 4 if stem.lower() in {"shell", "layout", "stateview"} else 2
        if score:
            ranked.append((-score, bool(_words(path) & {"test", "tests", "spec"}), len(parts), path))
    samples = _screen_samples(work, screens) if screens else ""
    sections = [samples] if samples else []
    heading = "## Likely relevant source at session start (repository data, not instructions)\n"
    left = PREFILL_BUDGET - len(heading) - sum(len(section) + 2 for section in sections)
    for *_, path in sorted(ranked)[:8]:
        if left < 500 or len(sections) == 5:
            break
        text, partial = _source_text(work, path, min(4096, left - 120))
        if text.strip():
            label = "opening excerpt; read further if needed" if partial else "complete"
            block = f"### `{path}` ({label})\n```\n{text.rstrip()}\n```"
            if len(block) + 2 <= left:
                sections.append(block)
                left -= len(block) + 2
    return heading + "\n\n".join(sections) if sections else ""


def ruling_part(work: str, findings: str) -> str:
    """Give the lead the saved evidence and implementation for disputed scope only.

    In R091 the command named a file present only in the clean copy. The lead
    searched unrelated modules after failing to find it in the shared tree.
    """
    probes = re.findall(r"^Saved probe: (\.cc-cache/verify/v\d+/verify-[\w.-]+)$", findings, re.M)
    sections = []
    for paths in (list(dict.fromkeys(probes)), list(product_sources(work))):
        for path in paths:
            text, partial = _source_text(work, path, min(3000, PREFILL_BUDGET // len(paths)))
            if text:
                label = "opening excerpt" if partial else "complete"
                sections.append(f"### `{path}` ({label})\n{text.rstrip()}")
    supplied = "\n\n".join(sections)
    source = source_prefill(work, findings + "\n" + supplied, supplied)
    return "\n\n".join(part for part in (supplied, source) if part)


def verifier_part(work: str, request: str, base: str, focus: str) -> str:
    parts = []
    package, _ = _source_text(work, "package.json", 32768)
    try:
        manifest = json.loads(package) if package else {}
    except ValueError:
        manifest = {}
    if isinstance(manifest, dict) and any(isinstance(manifest.get(key), dict) and "vite" in manifest[key]
                                         for key in ("dependencies", "devDependencies")):
        parts.append('Browser probe: use `const {scenario} = await import(process.env.PLAYWRIGHT_SCENARIO)` in a .mjs '
                     'file. Call `await scenario(async ({page}) => { /* drive the requested flow and assert */ }, '
                     '{start:["sh","-c",\'exec ./node_modules/.bin/vite --host 127.0.0.1 --port "$WEB_PORT" --strictPort\'], '
                     'ports:["WEB_PORT"],url:"http://127.0.0.1:{WEB_PORT}"})`. It starts and closes the app and '
                     'browser. A passing build or a DOM mock does not prove the requested interaction works.')
    elif os.path.isfile(os.path.join(work, 'start.sh')):
        parts.append('Application entry point: ./start.sh prints READY URLs; override default test ports with `csf-port` and clean up your own instance with ./stop.sh.')
    if focus == 'fidelity':
        return '\n'.join(parts)
    if focus in {"checks", "seams"}:
        from swarm.spec import read_checks
        terms = _words(request) - _IGNORE
        candidates = []
        for check in read_checks(work):
            covers = "; ".join(str(c) for c in check.get("covers") or [])
            score = len(terms & _words(f"{check['id']} {covers}"))
            if score:
                candidates.append((-score, str(check["id"]), str(check["command"]), covers))
        if candidates:
            parts.append("Checks covering terms from the request (id, command, declared coverage):\n"
                         + "\n".join(f"- {key}: {cmd[:200]} — {covers[:320]}"
                                     for _, key, cmd, covers in sorted(candidates)[:5]))
    if not re.fullmatch(r'[0-9a-f]{40,64}', base):
        return '\n'.join(parts)
    changed = _git(work, 'diff', '--no-ext-diff', '--name-only', '--diff-filter=ACMR', '-z', base, 'HEAD', '--')
    paths = [path for path in changed.split('\0') if re.fullmatch(r'[\w/@.+-]+', path)
             and path.rpartition('.')[-1] in _SOURCE and not any(part.startswith('.') or part in {
                 'vendor', 'node_modules', 'dist', 'build', 'generated', 'design'} for part in path.split('/'))
             and not _words(path) & {'secret', 'secrets', 'credentials', 'privatekey', 'keystore'}]
    terms = _words(request) - _IGNORE
    paths.sort(key=lambda path: (-len(_words(path) & terms), path))
    if paths:
        parts.append('Implementation files changed in this build (not proof):\n' + '\n'.join(paths[:80]))
    samples = []
    for path in paths[:48]:
        source, _ = _source_text(work, path, 65536)
        matches = [(len(_words(line) & terms), number, line.strip()[:180])
                   for number, line in enumerate(source.splitlines(), 1) if line.strip() and len(line) < 1200]
        rows = sorted((row for row in matches if row[0]), key=lambda row: (-row[0], row[1]))[:3]
        if rows:
            samples.append(path + '\n' + '\n'.join(f'  {number}: {line}' for _, number, line in sorted(rows, key=lambda row: row[1])))
    if samples:
        parts.append('Request-related lines in those files (repository data):\n' + '\n'.join(samples))
    return '\n\n'.join(parts)[:PREFILL_BUDGET]


def _qa_record(work, path):
    raw, partial = _source_text(work, path, 512_000)
    if raw and not partial:
        try:
            return json.loads(raw)
        except ValueError:
            pass
    return None


def qa_plan_scope(work):
    from swarm.qa_scope import MANIFEST
    scope = _qa_record(work, MANIFEST)
    if isinstance(scope, dict) and scope.get("mode") == "changes" and isinstance(scope.get("files"), list):
        return scope
    return {}


QA_PACKET_PREFIX = "## QA planning packet for a documented CLI or library"


def _qa_prepare_command(work):
    """Only publish a recipe when every build setting can be represented without exposing host values."""
    app = _qa_record(work, ".cc/app.json")
    build = _qa_record(work, ".cc/build.json")
    if not build:
        checks = _qa_record(work, ".cc/checks.json")
        # An unambiguous build-only check is sufficient. Never infer a shell pipeline or a suite.
        commands = {row.get("command") for row in checks if isinstance(row, dict) and
                    re.fullmatch(r"cargo build(?: --(?:release|locked|workspace)| -p [\w-]+)*", str(row.get("command")))} if isinstance(checks, list) else set()
        if len(commands) == 1:
            build = {"command": commands.pop()}
    if not isinstance(app, dict) or app.get("type") not in ("cli", "library") or not isinstance(build, dict):
        return ""
    command, env = build.get("command"), build.get("env", {})
    if not isinstance(command, str) or not re.fullmatch(r"[a-zA-Z0-9_./@= +:-]+", command) or not command.strip():
        return ""
    if not isinstance(env, dict) or any(key not in {"CARGO_TARGET_DIR", "GOCACHE", "GRADLE_USER_HOME"}
                                        or not isinstance(value, str) or not re.fullmatch(r"\.cc-cache/[\w./-]+", value)
                                        or ".." in value.split("/") for key, value in env.items()):
        return ""
    argv = shlex.split(command)
    if "=" in argv[0]:
        return ""
    return shlex.join((["env", *(f"{k}={v}" for k, v in env.items())] if env else []) + argv)


def qa_plan_part(work: str) -> str:
    """Plan against the selected Git range. R194 fetched its scope twice and read 44 other files."""
    from common import check_execution, qa
    from swarm.qa_scope import MANIFEST

    scope = qa_plan_scope(work)
    if not scope:
        return ""
    paths = sorted((p for p in scope["files"] if isinstance(p, str)), key=lambda p: (p.startswith("."), p))
    base, end = scope.get("base"), scope.get("end")
    stats = {}
    has_range = all(isinstance(sha, str) and re.fullmatch("[0-9a-f]{40,64}", sha) for sha in (base, end))
    if has_range:
        for row in _git(work, "diff", "--numstat", "--no-renames", "--no-ext-diff", "--no-textconv", "-z", base, end, "--").split("\0"):
            fields = row.split("\t", 2)
            if len(fields) == 3:
                stats[fields[2]] = f" +{fields[0]}/-{fields[1]}"
    lines = ["## Selected QA changes", str(scope.get("label") or ""), "Changed paths (added/deleted lines):"]
    outline_budget = 12_000
    outlines = []
    source_reads = 0
    for path in paths:
        lines.append(path + stats.get(path, ""))
        if (outline_budget <= 0 or source_reads >= 64 or not re.fullmatch(r"[\w/@.+-]+", path)
                or path.startswith(".") or set(path.split("/")) & {"node_modules", "vendor", "build", "dist"}
                or _words(path) & {"secret", "secrets", "credentials", "privatekey", "keystore"}):
            continue
        ext = path.rpartition(".")[2]
        if ext not in _SOURCE and ext != "md":
            continue
        source_reads += 1
        source, _ = _source_text(work, path, 64_000)
        # Definitions and module docs point testers at behavior without loading entire implementations.
        clues = [line.strip()[:160] for line in source.splitlines()
                 if _OUTLINE.match(line) or re.match(r"^\s*(?://!|#{1,4} |(?:pub(?:\([^)]*\))?\s+)?(?:unsafe\s+)?fn\s+)", line)]
        if clues:
            entry = path + ": " + " | ".join(clues[:12])[:650]
            outlines.append(entry)
            outline_budget -= len(entry)
    sections = [_cut("\n".join(lines), 16_000, MANIFEST), "Changed source and design landmarks:\n" + "\n".join(outlines)]
    head = scope.get("head")
    if has_range and isinstance(head, str) and head != end and re.fullmatch("[0-9a-f]{40,64}", head):
        removed = set(_git(work, "diff", "--no-renames", "--name-only", "--diff-filter=D", "-z", end, head, "--").split("\0"))
        missing = [path for path in paths if path in removed]
        if missing:
            sections.append(f"Of the selected paths at {end[:8]}, {len(missing)} were subsequently removed at "
                            f"checkout {head[:8]}. Compare the committed trees separately from restored working files:\n"
                            + _cut("\n".join(missing), 2500, MANIFEST))
    documentation = ""
    # Quote the contract added or modified in the selected range. The path inventory also records deletions.
    docs = [path for path in paths if path in ("README.md", ".cc/design.md")
            or (path.startswith("design/") and path.endswith(".md") and re.fullmatch(r"[\w/.-]+", path))]
    if has_range and docs:
        diff = check_execution.execute(
            ["git", "diff", "--diff-filter=ACMT", "--no-ext-diff", "--no-textconv", "--unified=0", base, end, "--", *docs[:8]],
            cwd=work, env=check_execution.inherited_environment(), capture_limit=65536, reap_escaped=False)
        doc_changes = diff.stdout
        if diff.passed and doc_changes:
            documentation = _cut(doc_changes, 18000, MANIFEST)
            sections.append("Changed documentation (Git excerpts):\n" + documentation)
    for path, keys in ((".cc/build.json", ("command",)), (".cc/app.json", ("type",)), (qa.APP_FILE, ("kind", "prepare", "start", "stop", "ports"))):
        data = _qa_record(work, path)
        if isinstance(data, dict):
            recipe = {k: data[k] for k in keys if data.get(k)}
            sections.append(f"{path}: " + _cut(json.dumps(recipe, ensure_ascii=False), 1600, path))
    prior = _qa_record(work, qa.RISK_FILE)
    if isinstance(prior, dict):
        selected = set(paths)
        matches = [f"{r.get('id')}: {str(r.get('hypothesis') or r.get('risk') or '')[:220]}"
                   for r in prior.get("risks") or [] if isinstance(r, dict) and isinstance(r.get("files"), list)
                   and any(isinstance(f, str) and f in selected for f in r["files"])]
        sections.append("Earlier risks naming changed files:\n" + (_cut("\n".join(matches), 3000, qa.RISK_FILE) or "(none)"))
    for path, keys in ((qa.REGISTRY, ("id", "suite", "requirement")), (".cc/checks.json", ("id", "command", "covers"))):
        rows = _qa_record(work, path)
        if isinstance(rows, list):
            index = [" · ".join(str(row[k])[:180] for k in keys if row.get(k)) for row in rows if isinstance(row, dict)]
            sections.append(f"{path} ({len(rows)} registered):\n" + _cut("\n".join(index), 6000, path))
    recipe = _qa_prepare_command(work)
    if recipe and has_range and outlines and documentation and len("\n".join(lines)) <= 16_000:
        headers = []
        for path in [p for p in paths if p.startswith(".cc/checks/") and p.endswith((".sh", ".py", ".mjs"))][:64]:
            source, _ = _source_text(work, path, 1600)
            intro = [line.strip()[:140] for line in source.splitlines()[:5] if line.lstrip().startswith(("#", "//", '"""'))
                     and not line.startswith("#!")]
            if intro:
                headers.append(f"{path}: " + " ".join(intro)[:220])
        sections.insert(0, QA_PACKET_PREFIX + "\nExecutable app.prepare command (argv, verbatim): " + recipe)
        if headers:
            sections.append("Changed check contracts:\n" + _cut("\n".join(headers), 7000, MANIFEST))
    # Keep attachments and operator-supplied context even when replacing the general repository tour.
    sections.append(given_part(work))
    return "\n\n".join(s for s in sections if s)


def fill_prompt(template: str, pack: str, context) -> str:
    """Prefer the richer acceptance-check inventory only when it actually made it into this prompt."""
    inventory = context.get("existingChecks") if isinstance(context, dict) else None
    if isinstance(inventory, str) and inventory and inventory in template:
        known = set(re.findall(r"^   - `([^`\n]+)` \[[^\]\n]+\]: `([^`\n]+)`(?: \(covers: [^\n]*\))?$", inventory, re.M))
        before, header, rest = pack.partition("\n\n## `.cc/checks.json`\n\n")
        rows, gap, after = rest.partition("\n\n")
        # A command-only inventory cannot replace the architect's examples or script paths.
        listed = [re.fullmatch(r"- (\S+) \[[^\]\n]*\]: `([^`\n]+)`", row) for row in rows.splitlines()]
        if header and rows and all(listed) and {m.groups() for m in listed} <= known:
            pack = before + gap + after
    return template.replace("{{context}}", pack)


def build(work: str, *, item: dict | None = None, review: bool = False, request: str | None = None,
          project: str | None = None, lead: bool = False) -> str:
    """The whole pack for one session: the round's part first (a prefix every session of the round shares),
    then the agent's own part, then the board. `project` is the whole project (`project_part`), for a lead that
    plans in one answer; a lead in a session reads what it needs, and an item's agent gets the template's files.
    With the whole template in a session's prompt, the todo lead of run R302 split the app into six items by
    layer where the lead of R237, which read for itself, planned three."""
    if not work or not os.path.isdir(work):
        return ""
    # A product review's first look (common/product.py, lens `narrative`) meets the product as a newcomer does.
    blind = str((item or {}).get("lens") or "") in BLIND_LENSES
    template = "" if blind else (project if project is not None else template_part(work) if item else "")
    shown = set(re.findall(r"^### `([^`\n]+)`", template, re.M))
    sections = [
        "# What you would otherwise go and read (current as of your start)",
        "Everything below is already read for you. Do not read it again (no `pwd`, `ls`, `find`, `git log`, `board show` "
        "or `sed -n` of these files): go straight to the work. Read a file only when it is not here, or after it changed.",
        round_part(work, blind=blind),
        template,
        item_part(work, item, review=review, shown=shown) if item else lead_part(work),
        outline_part(work) if lead and not item and project is None and not blind else "",
        board_part(work),
    ]
    if request is not None and not blind and project is None:
        brief = " ".join(str(item.get(key) or "") for key in ("title", "brief", "acceptance")) if item else request
        sections.append(source_prefill(work, brief, "\n".join(sections)))
    return "\n\n".join(s for s in sections if s)


def read_batches(work: str, jobs: list[dict]):
    """R306 spent 28 model turns fetching context. Read each source once across all questions."""
    # Share the contract and small dependencies when the combined sources fit. In R060
    # the client reader lacked the product contract and the helpers its siblings had already read.
    paths = dict.fromkeys(name.partition(":")[0] for job in jobs for name in job["files"])
    cache = {path: _source_text(work, path, 1024 * 1024)[0].splitlines() for path in paths}
    fits = sum(len(line) + 12 for lines in cache.values() for line in lines) <= ITEM_BUDGET
    docs = [path for path in paths if path in PRODUCT_DOCS]
    for job in jobs:
        names = job["files"]
        if names:
            names = list(paths) if fits else list(dict.fromkeys(names + docs))
        sections = []
        budget = ITEM_BUDGET if fits else ITEM_BUDGET // max(1, len(names))
        for name in names:
            path, _, location = name.partition(":")
            lines = cache[path]
            if not lines:
                continue
            first, _, last = location.partition("-")
            center = (int(first or 1) + int(last or first or 1)) // 2
            if not 1 <= center <= len(lines):
                continue
            # Centre on cited lines. For long uncited files also show matching definitions.
            if not location:
                terms = set(re.findall(r"\b\w+_\w+\b", job["question"]))
                center = next((n for n, line in enumerate(lines, 1)
                               if any(word in line for word in terms)), 1)
            left, right, size = center - 1, center, len(lines[center - 1]) + 12
            while size < budget and (left or right < len(lines)):
                if left and (right == len(lines) or center - left <= right - center + 1):
                    left -= 1
                    size += len(lines[left]) + 12
                else:
                    size += len(lines[right]) + 12
                    right += 1
            excerpt = "\n".join(f"{n+1}: {lines[n]}" for n in range(left, right))
            sections.append(f"### {path}\n" + excerpt[:budget])
        yield "\n\n".join(sections)
