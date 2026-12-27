"""The console's launch forms: one entry per workflow, its fields and their defaults.

A test (`tests/test_catalog.py`) asserts these field defaults never drift from the registered workflow
JSONs under `workers/workflows/`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path



def _mobile_platform_default() -> str:
    """The form's default is the factory's setting (MOBILE_PLATFORM, common/stacks.py); left at it, nothing is sent and
    the run uses the setting."""
    try:
        from common import stacks
        return stacks.mobile_platform()
    except Exception:  # noqa: BLE001 - the form renders without the workers' module
        return "ios"


def _mobile_platform_field() -> "Field":
    return Field("mobilePlatform", "Mobile platform", "enum", _mobile_platform_default(), choices=("ios", "android", "both"),
                 help="when the request is a mobile app: build and check it for iOS, Android, or both (each platform "
                      "doubles its builds and device checks). The default is MOBILE_PLATFORM in .env")

def _template_field() -> "Field":
    """The app template a new project is built on (common/app_templates.py): empty for none, or the one the code
    already carries. The choices are the templates on this machine, the enterprise's first."""
    try:
        from common import app_templates
        rows = app_templates.listing()
    except Exception:  # noqa: BLE001 - the form renders without the workers' module
        rows = []
    return Field("template", "Template", "enum", "", choices=("",) + tuple(r["id"] for r in rows),
                 labels=("None (or the one the code already carries)",) + tuple(r["name"] for r in rows),
                 help="for a new project only (an empty or new folder): what the app is built on and must keep to, "
                      "its scaffolding, design and dependency stack (docs/APP_TEMPLATES.md)")


def _theme_field() -> "Field":
    """The UX theme a new project is designed and built in (common/ux_themes.py): empty for the template's theme, the
    one the code already wears, or Material 3 for a product."""
    try:
        from common import ux_themes
        rows = ux_themes.listing()
    except Exception:  # noqa: BLE001 - the form renders without the workers' module
        rows = []
    return Field("theme", "UX theme", "enum", "", choices=("",) + tuple(r["id"] for r in rows),
                 labels=("Default (the template's, or Material 3 for a product)",)
                 + tuple(f"{r['name']}: {r['personality']}" for r in rows),
                 help="for a new project only: the design system it is designed and built in, its colours, type, "
                      "components and motion (ux-themes/, docs/UX_THEMES.md)")


@dataclass(frozen=True)
class Field:
    name: str                         # form field id (usually == the workflow input key)
    label: str
    kind: str                         # text|int|float|bool|bool_choice|enum|gh_issue|gh_pr|multiline
    default: object = None            # None => required
    help: str = ""
    choices: tuple[str, ...] = ()     # for enum
    labels: tuple[str, ...] = ()      # for enum: what each choice reads as on the form (default: the choice itself)
    advanced: bool = False            # collapsed under "Advanced"
    # Workflow input key(s) this field writes. Default: itself. A synthetic field like
    # "backend" writes several (planAgent + codeAgent) — lets one control drive many inputs.
    maps_to: tuple[str, ...] = ()
    # The value the launcher form initializes to, WHEN it should differ from the workflow
    # `default`. Used by the HITL gate fields: workflow default is False (so CLI/automation
    # runs gate-off), but the launch form starts checked so interactive runs pause for review.
    # `build_payload` still compares against `default`, so a checked box sends the changed
    # value. None => fall back to `default`.
    tui_default: object = None
    # Interactive launchers must collect this value even when the workflow has a
    # server-side default. This preserves the workflow's CLI/automation default while
    # preventing the form from silently treating an unanswered question as that default.
    explicit: bool = False

    @property
    def required(self) -> bool:
        return self.default is None

    @property
    def must_fill(self) -> bool:
        """An interactive start must supply a non-blank value: a required field, or an explicit text
        field whose server-side default is only a blank placeholder."""
        return self.required or (self.explicit and self.kind in ("text", "multiline"))

    @property
    def form_default(self) -> object:
        """The value the launcher initializes the widget to (tui_default if set)."""
        return self.tui_default if self.tui_default is not None else self.default

    @property
    def targets(self) -> tuple[str, ...]:
        return self.maps_to or (self.name,)


# The run's skills (workers/common/skills.py): the run-wide list, and a role's own, which the console folds into the one
# `skills` input (app.py _merge_role_skills).
_SKILLS_FIELDS = (
    Field("skills", "Skills", "text", "", advanced=True,
          help="blank or all: every installed skill, for every agent (Claude, Codex, Antigravity); none; "
          "or names, comma-separated; a Claude Code plugin's as plugin:name"),
    Field("roleSkills", "Skills by role", "multiline", "", advanced=True,
          help="a role's own skills, beside the ones above. Required: its agent must apply the skill and report what "
          "it found. A required skill that starts sub-agents (team-review) runs its role on Claude. Outside the "
          'console, as JSON: {"review": [{"name": "conductor-dev:team-review", "required": true}]}'),
)


@dataclass(frozen=True)
class WorkflowSpec:
    name: str                         # conductor workflow name
    action: str                       # human label, e.g. "Review a pull request"
    blurb: str
    fields: tuple[Field, ...]

    def build_payload(self, values: dict) -> dict:
        """Turn form values into a start payload: required fields always sent; optional
        fields sent only when changed from their default (workflows apply their own
        inputTemplate defaults server-side). A field may fan out to several input keys."""
        payload: dict = {}
        for f in self.fields:
            if f.name not in values:
                continue
            val = values[f.name]
            if not f.required and not f.explicit:
                if val == f.default or val is None or val == "":
                    continue
            for key in f.targets:
                payload[key] = val
        return payload


# --------------------------------------------------------------------------- helpers


def normalize_local_paths(values: dict, *, cwd: str | None = None) -> dict:
    """Expand user-facing local paths before they become durable workflow inputs."""
    normalized = dict(values or {})
    raw = normalized.get("repoPath")
    if isinstance(raw, str) and raw.strip():
        path = Path(raw.strip()).expanduser()
        if not path.is_absolute():
            path = Path(cwd or Path.cwd()) / path
        normalized["repoPath"] = str(path.resolve(strict=False))
    source = normalized.get("specSource")
    if isinstance(source, str) and source.strip():
        raw_source = source.strip()
        local_source = raw_source.removeprefix("file://")
        is_remote = raw_source.startswith(("git@", "ssh://", "http://", "https://"))
        if not is_remote:
            path = Path(local_source).expanduser()
            if not path.is_absolute():
                path = Path(cwd or Path.cwd()) / path
            prefix = "file://" if raw_source.startswith("file://") else ""
            normalized["specSource"] = prefix + str(path.resolve(strict=False))
    raw_context = normalized.get("contextPaths")
    if isinstance(raw_context, str):
        raw_context = [line.strip() for line in raw_context.splitlines() if line.strip()]
    if isinstance(raw_context, list):
        resolved = []
        for item in raw_context:
            path = Path(str(item).strip()).expanduser()
            if not path.is_absolute():
                path = Path(cwd or Path.cwd()) / path
            resolved.append(str(path.resolve(strict=False)))
        normalized["contextPaths"] = resolved
    return normalized


# Inputs where any one of several will do ("where to work", "what to do"). A workflow input with a
# default never registers as required, so the launch form checks these groups itself.
AT_LEAST_ONE_OF_GROUPS: dict[str, tuple[tuple[str, ...], ...]] = {
    # The swarm works from a link (an issue, pull request or repository) or from a local checkout and a
    # request; a repository link still needs the request, which intake says when it is missing.
    "chore": (("repoPath", "link"), ("description", "tool", "command")),
    "swarm": (("link", "repoPath"), ("link", "description")),
    # A QA run tests a folder or a link; what to look at has a default.
    "qa": (("link", "repoPath"),),
    # A product run works in a folder (a new, empty one for a new product) or a link, from a request.
    "product": (("link", "repoPath"), ("link", "description")),
    # A deploy ships a folder (usually a finished build's branch, which the console fills in) or a link.
    "deploy": (("link", "repoPath"),),
}


# --------------------------------------------------------------------------- shared field sets

_MODEL_PROFILE = Field("modelProfile", "Model profile", "text", "", advanced=True,
                       help="profile name; blank = the configured default")


# --------------------------------------------------------------------------- the catalog

CATALOG: dict[str, WorkflowSpec] = {
    "chore": WorkflowSpec("chore", "Start a chore", "Run a tool or describe a task for this repository.", (
        Field("repoPath", "Repository folder", "text", "", help="Existing checkout or a new folder on the selected worker. Chores start from committed files."),
        Field("link", "Repository", "text", "", help="Use a repository URL instead of a local folder."),
        Field("category", "Category", "text", ""),
        Field("tool", "Tool", "text", ""),
        Field("description", "What needs doing?", "multiline", ""),
        Field("command", "Exact command", "text", "", help="An executable and arguments, run as entered on the worker."),
        Field("ceilingUsd", "Chore spend ceiling $", "float", 50),
        _MODEL_PROFILE,
        *_SKILLS_FIELDS,
    )),
    "swarm": WorkflowSpec(
        name="swarm",
        action="Build with a swarm",
        blurb="An architect agent designs, writes the acceptance checks and splits the work; a team of "
              "agents builds it in parallel in one shared clone and works out conflicts themselves; the "
              "architect judges each round until the checks pass. The result is a branch in your repo.",
        fields=(
            Field("link", "Link", "text", "", help="Repository, issue or change request. Choose Publish for non-GitHub providers."),
            Field("repoPath", "Repo path", "text", "", help="local checkout; with a link, leave empty to work in "
                  "a temporary checkout"),
            Field("description", "What to build", "multiline", "", help="the whole request; with an issue or "
                  "pull request link, anything to add"),
            _template_field(),
            Field("authentication", "Require sign-in (Auth0 / OIDC)", "bool", False,
                  help="Protect the generated app with Auth0 or another OpenID Connect provider. Try sign-in locally with Docker Dex."),
            _theme_field(),
            Field("ceilingUsd", "Spend ceiling $", "float", 60),
            _mobile_platform_field(),
            Field("specs", "Spec", "enum", "auto", choices=("auto", "tla", "openspec", "none"),
                  help="auto: the architect decides per request; tla: a TLA+ model, the program replayed against "
                  "every transition; openspec: requirements and scenarios, each proven by a check; none"),
            Field("design", "Design documents", "enum", "auto", choices=("auto", "always", "none"),
                  help="auto: the architect writes them when the change needs them and skips them for small fixes"),
            *_SKILLS_FIELDS,
            Field("architects", "Architects", "text", "auto", advanced=True,
                  help="auto: the lead architect decides whether to hand deep parts' designs to designers (none for "
                  "a small change); 1: the lead alone; N: the lead and at most N-1 designers"),
            Field("verifiers", "Verifiers", "text", "auto", advanced=True,
                  help="Auto probes specific unresolved questions only. "
                  "Use 0 to disable probes or 1–4 to request a count. Required checks still run."),
            Field("publishHarnessFiles", "Include the harness's files (.cc/) in the pull request", "bool", False,
                  advanced=True, help="off: the pull request carries only the project's own changes"),
            Field("publish", "Publish", "enum", "", choices=("", "pr", "branch", "none"), advanced=True,
                  help="GitHub links default to pr. Other providers and local runs default to none."),
            Field("base", "Base branch", "text", "", advanced=True, help="default: the repository's default branch"),
            Field("ready", "Mark ready", "enum", "", choices=("", "ci", "never", "trigger"), advanced=True,
                  help="Use trigger only when authorized to leave draft before checks run. CI is verified again after readiness."),
            Field("requireCi", "Require published CI evidence", "bool", False, advanced=True),
            Field("requiredCi", "Required CI check names, comma separated", "text", "", advanced=True),
            Field("requiredChecks", "Required local check IDs, comma separated", "text", "", advanced=True),
            Field("ciRounds", "Follow-up runs for failing CI", "int", 2, advanced=True),
            Field("commentOnIssue", "Comment on the issue when ready", "bool", False, advanced=True),
            Field("contextFiles", "Context files", "multiline", "", advanced=True,
                  help="files or folders (one per line, relative to the repository or absolute) every agent is handed "
                  "in its starting pack, read once instead of by each agent; QA's report and the product review in "
                  "the tree are always included"),
            Field("maxWidth", "Max parallel agents", "int", 10, advanced=True),
            Field("maxRounds", "Max rounds", "int", 8, advanced=True),
            Field("mergeBranch", "Merge in branch", "text", "", advanced=True,
                  help="an integration run: this branch is merged into the repository's checked-out branch and the "
                  "team resolves its conflicts (the console's Resolve and merge sets it)"),
            Field("mergeStrategy", "Merge strategy", "enum", "", choices=("", "ours"), advanced=True,
                  help="ours: two competing builds; this checkout's line is kept and the other recorded as merged "
                  "without its files (the console's Choose between two builds sets it)"),
            _MODEL_PROFILE,
        ),
    ),
    # The QA area's form (docs/QA.md) is its own page in the console; these are its fields and defaults, so
    # the form, the validation and the start payload have one definition.
    "qa": WorkflowSpec(
        name="qa",
        action="Test with a QA team",
        blurb="A QA lead maps where the code can break; testers and challengers work charters in parallel on a "
              "shared board; the harness runs every test itself on fresh copies of the code. The result is a "
              "report on a qa/ branch. Nothing in the code is changed.",
        fields=(
            Field("repoPath", "Folder", "text", "", help="the code to test: a local checkout"),
            Field("link", "GitHub link", "text", "", help="a repository, a branch or a pull request"),
            Field("qaScope", "QA scope", "enum", "changes", choices=("changes", "full"),
                  help="Changes only tests behavior affected by the Git diff. Full project covers the repository."),
            Field("targetUrl", "Running URL", "text", "", help="empty: QA starts the app from the code. A URL: QA "
                  "tests that deployed environment; chaos never runs there"),
            Field("suites", "Suites", "text", "auto", help="auto: the QA lead decides, without chaos; auto,chaos: "
                  "with it; or a list of functional, browser, visual, a11y, chaos, performance"),
            Field("description", "Focus", "multiline", "", help="what worries you; empty: everything"),
            Field("maxRounds", "Rounds", "int", 3, help="1 is a quick pass; more rounds dig deeper"),
            Field("baselines", "Baselines", "enum", "compare", choices=("compare", "update"),
                  help="update: accept the current look and speed as the new baselines"),
            Field("ceilingUsd", "Spend ceiling $", "float", 75),
            Field("maxWidth", "Max parallel charters", "int", 12, advanced=True),
            *_SKILLS_FIELDS,
            _MODEL_PROFILE,
        ),
    ),
    "product": WorkflowSpec(
        name="product",
        action="Shape a product",
        blurb="A product team works out who the product is for and what the best one would be, sets a measurable bar, "
              "sketches the experience and can review an existing product. Build receives the brief, acceptance "
              "criteria, mocks, decisions and roadmap in product/.",
        fields=(
            Field("description", "What it is", "multiline", "", help="as short as you like: \"a CRM\""),
            Field("productV2", "Product v2 (preview)", "bool", False,
                  help="Use focused research, shared evidence and independent review. Keep the classic workflow by leaving this off."),
            Field("review", "Review what was built", "bool", False,
                  help="a product review of the code in this folder: every journey on the running product, its UX, UI "
                       "and API against the product's hand-over, with findings a build can fix (docs/PRODUCT.md)"),
            _template_field(),
            _theme_field(),
            Field("repoPath", "Folder", "text", "", help="a new folder for a new product (it is created), or an "
                  "existing product to critique"),
            Field("link", "GitHub link", "text", "", help="a repository to critique"),
            Field("ceilingUsd", "Budget $", "float", 100),
            Field("maxRounds", "Rounds", "int", 3, help="it hands over earlier when its lead is satisfied"),
            _mobile_platform_field(),
            Field("maxWidth", "Max parallel lenses", "int", 8, advanced=True),
            *_SKILLS_FIELDS,
            _MODEL_PROFILE,
        ),
    ),
    # docs/REVIEW.md. The pr_review workflow, always with its review gate on (the console sets approve): the reviewer's
    # draft waits on the run's page and nothing is posted on GitHub until a person decides there. The console turns the
    # link into the workflow's repo and prNumber.
    "pr_review": WorkflowSpec(
        name="pr_review",
        action="Review a pull request",
        blurb="Choose a single reviewer or a team. You get one draft: LGTM, "
              "or the changes the author must make, each on its line. Nothing is posted on GitHub until you decide on the "
              "run's page: approve, request changes, ask the reviewer to look deeper, or post nothing.",
        fields=(
            Field("link", "Pull request", "text", None,
                  help="a pull request link (https://github.com/owner/name/pull/12) or owner/name#12"),
            Field("reviewMode", "Review mode", "enum", "quick", choices=("quick", "detailed"),
                  labels=("Quick review", "Detailed review"),
                  help="Quick uses one reviewer. Detailed splits files among 2–8 parallel reviewers and a lead who verifies their findings."),
            Field("reviewGuidance", "What to look at", "multiline", "",
                  help="optional: what you want checked, such as a behaviour, a risk or a part of the code; the reviewer "
                  "focuses on it"),
            Field("maxBudgetUsd", "Spend ceiling $", "float", 50),
            Field("maxInvestigationPasses", "Follow-up questions", "int", 5, advanced=True,
                  help="how many times you can ask the reviewer to look deeper before deciding (at most 5)"),
            *_SKILLS_FIELDS,
            _MODEL_PROFILE,
        ),
    ),
    # docs/DEPLOY.md. Started from a finished build (its branch is the folder); the cloud settings come from
    # .env (DEPLOY_GCP_PROJECT, DEPLOY_GCP_REGION) when the form leaves them empty.
    "deploy": WorkflowSpec(
        name="deploy",
        action="Deploy to Cloud Run",
        blurb="A fixed sequence: the harness packages the code by recipe, builds the image, runs it as a revision that "
              "takes no traffic, checks its health, switches all traffic to it, watches it and rolls back if it does not "
              "hold. The first deploy asks an approver for what it creates in your Google Cloud project.",
        fields=(
            Field("description", "Deployment instructions", "multiline", "", help="the brief for this deployment"),
            Field("repoPath", "Folder", "text", "", help="the code to deploy: a finished build's branch"),
            Field("link", "GitHub link", "text", "", advanced=True, help="a repository or branch to deploy instead"),
            Field("service", "Service name", "text", "", help="empty: the folder's name"),
            Field("gcpProject", "Google Cloud project", "text", "", help="empty: DEPLOY_GCP_PROJECT"),
            Field("gcpRegion", "Region", "text", "", help="empty: DEPLOY_GCP_REGION"),
            Field("public", "Public", "bool", False, help="off: only accounts you allow can open it (asked separately)"),
            Field("ceilingUsd", "Run budget $", "float", 10, advanced=True,
                  help="spent only when no packaging recipe fits the code"),
            Field("watchMinutes", "Watch after the switch (minutes)", "int", 3, advanced=True,
                  help="for a release with an earlier one to roll back to; a first release is not watched"),
            Field("arRepo", "Image repository", "text", "software-factory", advanced=True),
            *_SKILLS_FIELDS,
            _MODEL_PROFILE,
        ),
    ),
}
