"""A command-line tool the work needs and this host lacks (docs/PERMISSIONS.md, kind `tool`).

Such a request was a `harness` request: noted, the people told, nothing waiting. Run face0016's check needed `rg`, the
host had none, and the check stayed red for rounds while its escalation sat noted (2026-12-03). Now the run waits for an
answer, and there are three:

- someone installs it: the run sees it on the PATH (it looks while it waits) and carries on, no click needed;
- an approver grants it ("install it for me"): the harness installs it here, with Homebrew, checks it runs, carries on;
- an approver denies it: the work goes on without it, and the agents are told.

``TOOL_INSTALL=auto`` installs a missing tool at once, without asking; ``ask`` (the default) asks.
"""
from __future__ import annotations

import os
import re
import shutil

# The Homebrew formula for a command whose formula has another name; any other command is its own formula.
FORMULAS = {
    "cargo": "rust", "mix": "elixir", "mvn": "maven", "python3": "python",
    "mksquashfs": "squashfs", "unsquashfs": "squashfs", "sqfstar": "squashfs", "sqfscat": "squashfs",
    "rg": "ripgrep", "ag": "the_silver_searcher", "fd": "fd", "http": "httpie", "psql": "libpq", "pg_dump": "libpq",
    "convert": "imagemagick", "magick": "imagemagick", "gsed": "gnu-sed", "gawk": "gawk", "gtar": "gnu-tar",
    "rsvg-convert": "librsvg", "dot": "graphviz", "protoc": "protobuf", "kubectl": "kubernetes-cli",
    "aws": "awscli", "gcloud": "google-cloud-sdk", "mysql": "mysql-client", "redis-cli": "redis", "nc": "netcat",
    "sqlite3": "sqlite", "pdftotext": "poppler", "tsc": "", "node": "node", "npx": "node", "npm": "node",
}
MISSING = re.compile(r"(not (?:on|in) (?:the )?PATH|not installed|is missing|missing tool|unavailable|not available|"
                     r"command not found|lacks|no such (?:command|executable)|need \S+ requirement fails)", re.I)
NAMED = re.compile(r"`([A-Za-z0-9][A-Za-z0-9._+-]{0,40})`")
ON_PATH = re.compile(r"`?\b([A-Za-z0-9][A-Za-z0-9._+-]{0,40})`? on (?:the )?PATH\b")


def mode() -> str:
    return "auto" if str(os.environ.get("TOOL_INSTALL") or "ask").strip().lower() == "auto" else "ask"


# A grant authorizes one command. It cannot turn a description, option, path or
# sandbox diagnosis into an installer argument.
COMMAND = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
RESTRICTED = re.compile(r"\bsandbox(?:ed)?\b|operation not permitted|permission denied|access denied|"
                        r"shmget|mach_port|\b(?:eperm|eacces)\b", re.I)


# Session relays are supplied by the harness. A package manager must never
# satisfy a request for one of these names, including a legacy or auto grant.
SESSION_COMMANDS = {"require-tool", "with-docker", "with-network"}


def installable(command: str, why: str = "") -> bool:
    return bool(COMMAND.fullmatch(command) and command not in SESSION_COMMANDS and not RESTRICTED.search(why))


def requested_command(kind: str, target: str, why: str) -> str:
    if kind not in ("tool", "harness"):
        return ""
    name = target if kind == "tool" else tool_of(target, why)
    if name.startswith("`") and name.endswith("`"):
        name = name[1:-1]
    return name if installable(name, f"{target} {why}") else ""


def tool_of(target: str, why: str = "") -> str:
    """The command a request says is missing ("`rg` on PATH for …", "ripgrep (`rg`) availability"), or ""."""
    text = f"{target} {why}"
    if not MISSING.search(text) and not ON_PATH.search(text) and "availability" not in text.lower():
        return ""
    for m in NAMED.finditer(str(target)):
        name = m.group(1)
        if "/" in name or re.search(r"\.(sh|py|json|md|js|mjs|cjs|ts|ya?ml|toml|txt|lock)$", name):
            continue  # a file the request names, not the command
        return name
    m = ON_PATH.search(text)
    return m.group(1) if m else ""


def _path() -> str:
    from common import check_execution
    return str(check_execution.inherited_environment().get("PATH") or os.environ.get("PATH") or "")


def on_path(tool: str) -> str:
    """Where the command is on the PATH the harness runs checks and agents with, or ""."""
    return shutil.which(tool, path=_path()) or "" if tool else ""


def provision_action(authorized: bool, present: bool, failed_here: bool) -> str:
    """A prior failure suppresses duplicate installs only for this host and provider."""
    if not authorized:
        return "refuse"
    if present:
        return "ready"
    return "blocked" if failed_here else "install"


def session_action(denied: bool, missing: bool, assessment: bool) -> str:
    """A review of red checks can report findings. Only measurement can turn them green."""
    if denied:
        return "block"
    if missing:
        return "report" if assessment else "block"
    return "preserve"


def install_command(tool: str) -> list[str] | None:
    """How this host installs ``tool``: Homebrew where it is (macOS, Linuxbrew); None when no installer is known."""
    if not installable(tool):
        return None
    brew = shutil.which("brew", path=_path())
    formula = FORMULAS.get(tool, tool)
    if not brew or not formula:
        return None
    return [brew, "install", formula]


def install(tool: str, *, runner=None, ready=None) -> tuple[bool, str]:
    """Install ``tool`` on this host and check it is on the PATH now: (installed, what happened)."""
    if not installable(tool):
        return False, "expected one executable name"
    available = ready or (lambda: bool(on_path(tool)))
    if available():
        return True, f"{tool} is on this host already: {on_path(tool)}"
    cmd = install_command(tool)
    if not cmd:
        return False, f"no installer for {tool} on this host (no Homebrew): install it by hand"
    if runner is None:
        from common import exec as ex
        runner = ex.run
    try:
        res = runner(cmd, check=False)
    except OSError as exc:
        return False, f"could not start installer for {tool}: {exc.strerror}"
    where = on_path(tool)
    if res.code == 0 and available():
        return True, f"installed {tool} with `{' '.join(cmd[1:])}`: {where}"
    if ready and res.code == 0:
        return False, f"The installer finished but the required {tool} probe still fails."
    tail = (res.stderr or res.stdout or "").strip()[-400:]
    return False, f"`{' '.join(cmd[1:])}` " + (f"exited {res.code}" if res.code else f"ran but {tool} is not on the PATH") \
        + (f": {tail}" if tail else "")
