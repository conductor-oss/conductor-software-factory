"""Deploy: the rules of the `deploy` workflow (docs/DEPLOY.md), free of Conductor and of the cloud.

A finished build is a branch. A deploy run puts it on Google Cloud Run, the operator's own account, as a fixed
sequence: package it by recipe (common/deploy_recipes.py; an agent only when no recipe fits), build the image, run it
as a revision that takes no traffic, check its health, switch, watch it and roll back if it does not hold. Deploy is
independent of QA: any finished build can be deployed. Nothing here runs a command: `cloud_run.py` does, and
`swarm/deploy.py` wires the two.
"""
from __future__ import annotations

import json
import os
import re

FLOW = "deploy"
DIR = ".cc/deploy"
RELEASE_FILE = f"{DIR}/release.json"
REPORT_MD = f"{DIR}/report.md"
# Revisions and images kept for a rollback; older ones are deleted after a release settles.
KEEP = 5
# After the switch, how long a release that has an earlier one to go back to is watched before the run settles.
WATCH_MINUTES = 3
PACKAGE_ATTEMPTS = 3
DEFAULT_AR_REPO = "software-factory"
# The smallest bill that serves a preview: no instance while idle, two at most.
MIN_INSTANCES, MAX_INSTANCES, CPU, MEMORY = 0, 2, "1", "512Mi"
SQL_TIER, SQL_VERSION = "db-f1-micro", "POSTGRES_16"
APIS = ("run.googleapis.com", "cloudbuild.googleapis.com", "artifactregistry.googleapis.com",
        "secretmanager.googleapis.com", "iam.googleapis.com")
SQL_API = "sqladmin.googleapis.com"
ENVS = ("production",)
FIX_REQUEST = "Fix what stopped this code from deploying"

RELEASE_SCHEMA = {"type": "object", "properties": {
    # What the package step found: `web` serves pages, `api` serves only an API. Anything else is not deployed here.
    "kind": {"type": "string", "enum": ["web", "api", "cli", "library", "device"]},
    # Empty when it deploys; otherwise the reason it cannot (a CLI, an app that keeps its data on its own disk).
    "notDeployable": {"type": "string"},
    # A path that answers 2xx once the app is up, without signing in.
    "health": {"type": "string"},
    # `postgres`: the harness gives the app DATABASE_URL (Cloud SQL). `none`: the app keeps no data.
    "database": {"type": "string", "enum": ["postgres", "none"]},
    # Run in the image before a release takes traffic: `npm run migrate`. Empty when there is none.
    "migrate": {"type": "string"},
    # Run in the image after the migration, before a release takes traffic: registers what the app defines on an
    # outside service, such as its Conductor workflows (`npm run workflows:register`). Empty when there is none.
    "register": {"type": "string"},
    # A background process the app runs beside its server, from the same image: `npm run worker` (a Conductor
    # worker, a queue consumer). It runs as a Cloud Run worker pool, one instance always on. Empty when there is none.
    "worker": {"type": "string"},
    # The Dockerfile the image is built from: the repository's own `Dockerfile`, or `.cc/deploy/Dockerfile` that a
    # recipe wrote.
    "dockerfile": {"type": "string"},
    # Plain configuration, never a secret.
    "env": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "value": {"type": "string"}}, "required": ["name", "value"]}},
    # Secrets the app reads: `generate` ones are made by the harness (a session key); the others a person provides.
    "secrets": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "generate": {"type": "boolean"}, "why": {"type": "string"}},
        "required": ["name", "generate", "why"]}},
    # Managed services other than Postgres the app needs (redis, a queue): not provided yet; the release waits.
    "stores": {"type": "array", "items": {"type": "string"}},
    # This release's migration drops or rewrites what the previous release reads: no automatic rollback past it.
    "destructiveMigration": {"type": "boolean"},
    "summary": {"type": "string"}},
    "required": ["kind", "notDeployable", "health", "database", "migrate", "register", "worker", "dockerfile", "env", "secrets", "stores",
                 "destructiveMigration", "summary"]}

_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_HARNESS_ENV = {"PORT", "DATABASE_URL", "K_SERVICE", "K_REVISION", "K_CONFIGURATION"}


def _mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _slug(text: str, limit: int) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    s = re.sub(r"^[^a-z]+", "", s)  # Cloud Run, service-account and Cloud SQL names start with a letter
    return s[:limit].rstrip("-")


# ── names ─────────────────────────────────────────────────────────────────────────────────────────────────
def service_name(repo_path: str, asked: str = "") -> str:
    """The production service's name: what the person asked for, else the repository's folder name. At most 30
    characters: a tagged revision's address joins the tag and the service name, and Cloud Run refuses a long one."""
    base = os.path.basename(str(repo_path or "").split("/.cc-worktrees/")[0].rstrip("/"))
    return _slug(asked, 30) or _slug(base, 30) or "app"


def names(settings: dict, service: str) -> dict:
    """Every cloud name one service uses, derived once so each step and the console agree."""
    project, region = str(settings["project"]), str(settings["region"])
    repo = str(settings.get("arRepo") or DEFAULT_AR_REPO)
    # A service account id is 6 to 30 characters.
    sa_id = ("sf-" + service)[:30].rstrip("-")
    sa_id = sa_id if len(sa_id) >= 6 else sa_id + "-run"
    instance = f"{service}-db"
    return {
        "project": project, "region": region, "arRepo": repo,
        "service": {"production": service},
        "image": f"{region}-docker.pkg.dev/{project}/{repo}/{service}",
        "serviceAccount": f"{sa_id}@{project}.iam.gserviceaccount.com", "serviceAccountId": sa_id,
        "sqlInstance": instance, "sqlConnection": f"{project}:{region}:{instance}",
        "database": {"production": "production"},
        "dbUser": {"production": "app_production"},
        "job": {"production": f"{service}-migrate"},
        "registerJob": {"production": f"{service}-register"},
        "workerPool": {"production": f"{service}-worker"},
        }


def secret_id(service: str, env: str, name: str) -> str:
    return f"{service}-{env}-" + re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")


# ── the release file ──────────────────────────────────────────────────────────────────────────────────────
def read_release(work: str) -> dict:
    try:
        with open(os.path.join(work, RELEASE_FILE), encoding="utf-8") as fh:
            got = json.load(fh)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def release_problems(release: dict, work: str) -> list[str]:
    """What stops a release file and its tree from being built and run on Cloud Run ([] when nothing does)."""
    r = _mapping(release)
    out = []
    if not r:
        return [f"there is no {RELEASE_FILE}"]
    if str(r.get("notDeployable") or "").strip():
        return [str(r["notDeployable"]).strip()]
    if r.get("kind") not in ("web", "api"):
        out.append(f"kind {r.get('kind')!r}: only a web app or an API is deployed")
    dockerfile = str(r.get("dockerfile") or "Dockerfile")
    if dockerfile.startswith("/") or ".." in dockerfile.split("/") or not os.path.isfile(os.path.join(work, dockerfile)):
        out.append(f"there is no Dockerfile at `{dockerfile}`")
    health = str(r.get("health") or "")
    if not health.startswith("/"):
        out.append(f"health {health!r} is not a path")
    if r.get("database") not in ("postgres", "none"):
        out.append(f"database {r.get('database')!r}: postgres or none")
    for e in _list(r.get("env")):
        name = str(_mapping(e).get("name") or "")
        if not _ENV_NAME.match(name) or name in _HARNESS_ENV:
            out.append(f"env {name!r}: not a variable the app may set (the harness sets {', '.join(sorted(_HARNESS_ENV))})")
    for s in _list(r.get("secrets")):
        name = str(_mapping(s).get("name") or "")
        if not _ENV_NAME.match(name) or name in _HARNESS_ENV:
            out.append(f"secret {name!r}: not a variable name the app may use")
    return out


def provided_secrets(release: dict) -> list[str]:
    """The secrets a person must put in Secret Manager: the app needs them and the harness cannot make them."""
    return sorted({str(_mapping(s).get("name")) for s in _list(_mapping(release).get("secrets"))
                   if not _mapping(s).get("generate") and str(_mapping(s).get("name") or "").strip()})


def generated_secrets(release: dict) -> list[str]:
    return sorted({str(_mapping(s).get("name")) for s in _list(_mapping(release).get("secrets"))
                   if _mapping(s).get("generate") and str(_mapping(s).get("name") or "").strip()})


# ── what a release needs, and the one permission request that covers it ───────────────────────────────────
def resources(n: dict, release: dict, *, public: bool) -> list[str]:
    """Everything a release creates or changes in the operator's cloud, in words, in a stable order."""
    r = _mapping(release)
    out = [f"enable the APIs {', '.join(APIS + ((SQL_API,) if r.get('database') == 'postgres' else ()))}",
           f"an Artifact Registry repository `{n['arRepo']}` in {n['region']}",
           f"a service account `{n['serviceAccountId']}` that the services run as, with access to their own secrets only",
           f"a Cloud Run service `{n['service']['production']}`, "
           + ("public (anyone with the address)" if public else "private (only accounts you allow)")]
    if r.get("database") == "postgres":
        out.append(f"a Cloud SQL Postgres instance `{n['sqlInstance']}` ({SQL_TIER}) holding the app's database; a backup "
                   "of the instance before every migration; the role cloudsql.client for the service account")
    if str(r.get("worker") or "").strip():
        out.append(f"a Cloud Run worker pool `{n['workerPool']['production']}` running `{r['worker']}` from the same "
                   "image, one instance always on, moved to a release only once production keeps it")
    if str(r.get("register") or "").strip():
        out.append(f"a Cloud Run job `{n['registerJob']['production']}` that runs `{r['register']}` before each release")
    provided = provided_secrets(r)
    if provided:
        out.append(f"secrets you provide in Secret Manager: {', '.join(provided)}")
    for store in _list(r.get("stores")):
        out.append(f"a managed {store}: not provided by the harness yet")
    return out


def estimate(release: dict) -> str:
    """The monthly cost at list price while idle, in words. Approximate: the harness reads no bill."""
    parts = ["Cloud Run: nothing while idle (no instance runs), billed per request while used",
             "images: cents a month (the last 5 kept)"]
    if _mapping(release).get("database") == "postgres":
        parts.append(f"Cloud SQL {SQL_TIER} with 10 GB: about $10 a month, whether used or not")
    if str(_mapping(release).get("worker") or "").strip():
        # Instance-based billing at list price: $0.000018 a vCPU-second and $0.000002 a GiB-second, all month.
        gib = float(MEMORY.rstrip("Mi")) / 1024 if MEMORY.endswith("Mi") else float(MEMORY.rstrip("Gi"))
        monthly = (float(CPU) * 0.000018 + gib * 0.000002) * 30 * 24 * 3600
        parts.append(f"the worker pool: one instance ({CPU} vCPU, {MEMORY}) always on, about ${monthly:.0f} a month")
    return "; ".join(parts)


def permission_request(n: dict, release: dict, *, public: bool) -> dict:
    """The request an approver grants before the first release, and again whenever a release needs something
    new. Its target names what is granted, so a repository-wide grant covers exactly this and nothing more: a
    database, public access or another secret later is a new target, asked again."""
    r = _mapping(release)
    extra = []
    if r.get("database") == "postgres":
        extra.append("+postgres")
    if public:
        extra.append("+public")
    if provided_secrets(r):
        extra.append("+secrets:" + ",".join(provided_secrets(r)))
    if str(r.get("worker") or "").strip():
        extra.append("+worker")
    target = f"cloud-run {n['project']}/{n['region']}/{n['service']['production']}" + "".join(f" {e}" for e in extra)
    why = ("Deploy this code to Google Cloud Run in your project. It creates or changes: "
           + "; ".join(resources(n, r, public=public)) + f". Cost: {estimate(r)}.")
    return {"kind": "deploy", "target": target, "why": why}


# ── revisions, rollback, pruning ──────────────────────────────────────────────────────────────────────────
def _labels(rev: dict) -> dict:
    return _mapping(_mapping(rev.get("metadata")).get("labels"))


def tag(release: int) -> str:
    """A release's Cloud Run traffic tag (the address of its revision before it takes traffic). Cloud Run wants at
    least three characters: `r1` was refused ("service.spec.traffic[1].tag: must be at least 3 characters long", deploy
    run 31664f39)."""
    return f"rel{int(release)}"


def release_of(rev: dict) -> int:
    m = re.fullmatch(r"r(\d+)", str(_labels(rev).get("release") or ""))
    return int(m.group(1)) if m else 0


def next_release(revisions: list[dict]) -> int:
    return max((release_of(r) for r in revisions), default=0) + 1


def live_revision(service: dict | None) -> str:
    """The revision taking all the traffic ("" when none does: a new service, or a split nobody made here)."""
    for t in _list(_mapping(_mapping(service).get("status")).get("traffic")):
        if int(_mapping(t).get("percent") or 0) == 100:
            return str(t.get("revisionName") or "")
    return ""


def rollback_target(revisions: list[dict], live: str) -> tuple[str, str]:
    """``(revision, why)``: the release before the live one, or ("", why not). A rollback past a release that
    declared a destructive migration is refused: the older code would read a schema it no longer understands,
    and the backup taken before that migration is the way back."""
    by_name = {str(_mapping(r.get("metadata")).get("name")): r for r in revisions}
    cur = by_name.get(live)
    if not cur:
        return "", "no revision takes all the traffic"
    if str(_labels(cur).get("norollback") or "") == "true":
        return "", (f"{live} migrated the database destructively: the release before it cannot read the data. "
                    "Restore the backup taken before that release instead.")
    older = sorted((r for r in revisions if 0 < release_of(r) < release_of(cur)), key=release_of, reverse=True)
    if not older:
        return "", "there is no earlier release to go back to"
    return str(_mapping(older[0].get("metadata")).get("name")), f"back to {_labels(older[0]).get('release')}"


def prune(revisions: list[dict], keep_names: set[str], keep: int = KEEP) -> list[str]:
    """The revisions to delete: everything but the newest ``keep`` releases and any that takes traffic."""
    ranked = sorted(revisions, key=lambda r: (release_of(r), str(_mapping(r.get("metadata")).get("creationTimestamp") or "")),
                    reverse=True)
    out = []
    for n, r in enumerate(ranked):
        name = str(_mapping(r.get("metadata")).get("name") or "")
        if n >= keep and name and name not in keep_names:
            out.append(name)
    return out


# ── the watch after the switch ────────────────────────────────────────────────────────────────────────────
def watch_verdict(probes: list[bool], new_errors: int, baseline_errors: int) -> tuple[bool, str]:
    """Whether the new revision holds under real traffic: ``(holds, why)``. Two failed probes in a row, or more
    server errors than the revision before it had over the same length of time (and a margin of two, for a
    one-off), roll it back."""
    run = worst = 0
    for good in probes:
        run = 0 if good else run + 1
        worst = max(worst, run)
    if worst >= 2:
        return False, f"{worst} health probes in a row failed"
    if new_errors > baseline_errors + 2:
        return False, f"{new_errors} server errors, against {baseline_errors} for the release before over the same time"
    return True, f"{len(probes)} probes, {sum(1 for p in probes if not p)} failed; {new_errors} server errors (before: {baseline_errors})"


# ── the report, and the request that fixes a release that did not go out ─────────────────────────────────
def report(outcome: dict) -> str:
    o = _mapping(outcome)
    lines = [f"# Deploy: {o.get('verdict') or 'NOT_DEPLOYED'}", ""]
    if o.get("service"):
        lines += [f"- Service: `{o['service']}` in {o.get('project')}/{o.get('region')}"]
    if o.get("release"):
        lines += [f"- Release: r{o['release']} of commit `{str(o.get('commit') or '')[:12]}`, image `{o.get('image') or ''}`"]
    if o.get("revision"):
        lines += [f"- Production revision: `{o['revision']}`" + (f" at {o['url']}" if o.get("url") else "")]
    if o.get("watch"):
        lines += [f"- Watch after the switch: {o['watch']}"]
    if o.get("rolledBackTo"):
        lines += [f"- Rolled back to `{o['rolledBackTo']}`"]
    if o.get("why"):
        lines += ["", "## Why it did not go out" if o.get("verdict") != "DEPLOYED" else "## Notes", "", str(o["why"])]
    if o.get("steps"):
        lines += ["", "## Steps", ""] + [f"- {s}" for s in _list(o.get("steps"))]
    return "\n".join(lines).strip() + "\n"


def fix_request(outcome: dict, run: str = "") -> str:
    """A deploy that did not go out, as the request of a build run that fixes it ("" when it went out)."""
    o = _mapping(outcome)
    if o.get("verdict") == "DEPLOYED" or not str(o.get("why") or "").strip():
        return ""
    return (f"{FIX_REQUEST}" + (f" (deploy run {run[:8]})" if run else "") + ". The deploy stopped here:\n\n"
            + str(o["why"]).strip()
            + "\n\nThe packaging is in `" + RELEASE_FILE + "` and the Dockerfile it names. Fix the code (or its packaging) "
            "so the next deploy goes out.")
