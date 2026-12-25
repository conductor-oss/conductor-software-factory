"""Canonical, template-aware pull-request description policy.

Every harness-created PR has exactly one Markdown section: ``## Summary``.
Issue-backed workflows may derive that summary from the primary field in a
repository's GitHub issue template; reproduction steps, alternatives,
verification narratives, warnings, and harness metadata are never published.
"""

from __future__ import annotations

import re
from pathlib import Path


HEADING = "## Summary"
MAX_SUMMARY_CHARS = 500
CHANGE_KINDS = ('Feature', 'Fix', 'Review', 'Documentation', 'Tests', 'Refactor', 'Maintenance')
CHANGE_NOTE_SCHEMA = {'type': 'object', 'properties': {
    'kind': {'type': 'string', 'enum': list(CHANGE_KINDS)},
    'title': {'type': 'string'}, 'description': {'type': 'string'}},
    'required': ['kind', 'title', 'description']}


def change_note(value):
    if not isinstance(value, dict) or value.get('kind') not in CHANGE_KINDS:
        return None
    title, description = value.get('title'), value.get('description')
    if not isinstance(title, str) or not isinstance(description, str):
        return None
    title = ' '.join(title.split())
    description = _compact(description)
    if not title or len(title) > 72 or not description:
        return None
    return {'title': title, 'kind': value['kind'], 'description': description}


def delivered_change_note(run):
    from common import blackboard
    for fact in reversed(blackboard.read_facts(run, kind='public_change_note')):
        if fact.get('author') == 'harness' and (note := change_note(fact.get('data'))):
            return note
    return None


_TEMPLATE_SUFFIXES = {".md", ".markdown", ".yml", ".yaml"}
_PRIMARY_HINTS = (
    "summary",
    "describe the bug",
    "describe the feature request",
    "the feature, motivation and pitch",
    "description",
)
_PLACEHOLDER_FRAGMENTS = (
    "a clear and concise description",
    "please provide a clear and concise description",
    "add any other context",
)


def issue_template_files(repo: str | Path) -> list[Path]:
    root = Path(repo) / ".github" / "ISSUE_TEMPLATE"
    if not root.is_dir():
        return []
    return sorted(path for path in root.iterdir()
                  if path.is_file() and path.suffix.lower() in _TEMPLATE_SUFFIXES)


def _label(line: str) -> str:
    value = line.strip()
    heading = re.match(r"^#{1,6}\s+(.+?)\s*#*$", value)
    if heading:
        return heading.group(1).strip()
    bold = re.match(r"^\*\*(.+?)\*\*\s*$", value)
    if bold:
        return bold.group(1).strip()
    return ""


def _template_labels(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    if path.suffix.lower() in {".yml", ".yaml"}:
        labels = re.findall(r"^\s*label:\s*['\"]?(.+?)['\"]?\s*$", text,
                            flags=re.MULTILINE | re.IGNORECASE)
    else:
        labels = [label for line in text.splitlines() if (label := _label(line))]
    unique: list[str] = []
    for label in labels:
        clean = re.sub(r"\s+", " ", label).strip(" :'\"")
        if clean and clean.casefold() not in {item.casefold() for item in unique}:
            unique.append(clean)
    return unique


def _label_priority(label: str) -> tuple[int, str]:
    normalized = label.casefold()
    for index, hint in enumerate(_PRIMARY_HINTS):
        if hint in normalized:
            return index, normalized
    return len(_PRIMARY_HINTS), normalized


def _extract_labeled_section(text: str, wanted: str) -> str:
    lines = text.splitlines()
    wanted_key = wanted.casefold().strip()
    start = None
    for index, line in enumerate(lines):
        if _label(line).casefold() == wanted_key:
            start = index + 1
            break
    if start is None:
        return ""
    selected: list[str] = []
    for line in lines[start:]:
        if _label(line):
            break
        selected.append(line)
    return "\n".join(selected)


def _first_summary_block(value: object) -> str:
    """Select one prose block, never the later sections of a supplied story."""
    text = str(value or "")
    explicit = _extract_labeled_section(text, "Summary")
    if explicit.strip():
        return explicit
    selected: list[str] = []
    started = False
    for raw in text.splitlines():
        line = raw.strip()
        if _label(line):
            if started:
                break
            continue
        if not line:
            if started:
                break
            continue
        selected.append(line)
        started = True
    return "\n".join(selected)


def _compact(value: object) -> str:
    text = str(value or "")
    text = re.sub(r"\A---\s*\n.*?\n---\s*(?:\n|\Z)", "", text,
                  flags=re.DOTALL)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    pieces: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or re.fullmatch(r"[-_*]{3,}", line):
            continue
        label = _label(line)
        if label:
            continue
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^\d+[.)]\s+", "", line)
        if any(fragment in line.casefold() for fragment in _PLACEHOLDER_FRAGMENTS):
            continue
        pieces.append(line)
    summary = re.sub(r"\s+", " ", " ".join(pieces)).strip()
    summary = re.sub(r"^(?:summary|description)\s*:\s*", "", summary,
                     flags=re.IGNORECASE)
    if len(summary) > MAX_SUMMARY_CHARS:
        prefix = summary[:MAX_SUMMARY_CHARS - 1]
        summary = (prefix.rsplit(" ", 1)[0].rstrip() or prefix) + "…"
    return summary


def _closes_number(value: object) -> int:
    """Normalize an issue reference; 0 means "do not link an issue"."""
    try:
        number = int(str(value).strip() or 0)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def format_summary(repo: str | Path | None, summary: object, *, issue_body: object = "",
                   closes: object = 0) -> dict:
    """Return the only legal PR body plus auditable template-source metadata.

    ``closes`` appends the GitHub auto-close reference as a trailing line. It is
    not a second section, so the one-``## Summary``-section invariant holds; it
    has to be applied *here* because this function is the single chokepoint that
    every published body passes through, and the compaction above deliberately
    keeps only the first prose block -- a ``Closes #n`` line concatenated onto
    the caller's text upstream is silently dropped before it ever reaches the PR.
    """
    templates = issue_template_files(repo) if repo is not None else []
    selected = ""
    source = "provided_summary"
    if templates and str(issue_body or "").strip():
        labels = sorted(
            {label for path in templates for label in _template_labels(path)},
            key=_label_priority,
        )
        for label in labels:
            candidate = _compact(_extract_labeled_section(str(issue_body), label))
            if candidate:
                selected = candidate
                source = f"issue_template:{label}"
                break
    if not selected:
        selected = _compact(_first_summary_block(summary))
    if not selected:
        selected = "Automated change."
        source = "fallback"
    body = f"{HEADING}\n\n{selected}"
    number = _closes_number(closes)
    if number:
        body = f"{body}\n\nCloses #{number}"
    return {
        "body": body,
        "summary": selected,
        "summarySource": source,
        "closesIssue": number,
        "issueTemplateFiles": [path.name for path in templates],
    }


