"""The fixed `gcloud` commands a deploy runs (docs/DEPLOY.md), as the operator's logged-in account.

Agents never run these and never see a credential: they write a Dockerfile and a release file, and this module,
called by the harness's own deploy steps and by the console, does the rest. Every command names its project
(and region, where the command takes one) from the run's settings, never from gcloud's current configuration:
this machine's kubectl and gcloud point at whatever the operator last used, and a deploy must land only where
the approver granted it.

A failed command is classified (``CloudError.kind``) so the step can wait instead of failing (rule #1): an
expired login waits for the operator to sign in again; a disabled API, billing, a missing permission, a quota or
an organisation policy goes to an approver with gcloud's own words; anything else is retried by Conductor.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets as _secrets
import shlex
import shutil
import signal
import tempfile
import time

from . import check_execution
from .exec import run as _exec_run

from common import csf_home, csf_port

_CLASSES = (
    ("auth", r"reauthenticat|gcloud auth login|invalid_grant|problem refreshing your current auth tokens|"
             r"do not currently have an active account|Reauthentication required"),
    ("api", r"SERVICE_DISABLED|has not been used in project|API has not been used|is not enabled for project|"
            r"API \[[\w.]+\] not enabled"),
    ("billing", r"BILLING_DISABLED|billing account|requires billing to be enabled|Billing must be enabled"),
    ("org-policy", r"constraints/[\w.]+|[Oo]rganization [Pp]olicy|violates.*policy"),
    ("quota", r"QUOTA_EXCEEDED|[Qq]uota exceeded|RESOURCE_EXHAUSTED|exceeds? (?:the )?quota"),
    # An API turned on moments ago refuses its first calls as if the caller lacked serviceusage.services.use, for a few
    # minutes, even for the project's owner (deploy run R054: Cloud Build, a minute after the run enabled it).
    ("propagating", r"serviceusage\.services\.use|Propagation of the new permission"),
    ("denied", r"PERMISSION_DENIED|does not have permission|[Pp]ermission .{0,60}denied|not authorized"),
    ("exists", r"already exists|ALREADY_EXISTS|is already in use"),
    ("not-found", r"NOT_FOUND|not found|could not be found|does not exist|Cannot find"),
)
# What only a person can settle: the step asks an approver with gcloud's own words and waits.
FOR_AN_APPROVER = ("api", "billing", "org-policy", "quota", "denied")
PROXY_COMPONENT = "cloud-run-proxy"


class CloudError(RuntimeError):
    def __init__(self, kind: str, command: str, message: str):
        super().__init__(f"{command}: {message[-1500:]}")
        self.kind, self.command, self.message = kind, command, message


def classify(text: str) -> str:
    for kind, pattern in _CLASSES:
        if re.search(pattern, str(text or "")):
            return kind
    return "error"


def gcloud_path() -> str:
    return os.environ.get("DEPLOY_GCLOUD") or shutil.which("gcloud") or "gcloud"


def _home() -> str:
    return os.path.join(csf_home.home(), "deploy")


class Cloud:
    """One service's cloud, named by ``deploy.names``. ``runner(argv) -> (code, stdout, stderr)`` replaces the real
    gcloud in tests."""

    def __init__(self, n: dict, runner=None):
        self.n = n
        self._runner = runner

    # ── plumbing ──────────────────────────────────────────────────────────────────────────────────────────
    def _run(self, args: list[str], *, region: bool = False, fmt: str = "") -> str:
        argv = [gcloud_path(), *args, f"--project={self.n['project']}", "--quiet"]
        if region:
            argv.append(f"--region={self.n['region']}")
        if fmt:
            argv.append(f"--format={fmt}")
        if self._runner:
            code, out, err = self._runner(argv)
        else:
            r = _exec_run(argv, check=False)
            code, out, err = r.code, r.stdout, r.stderr
        if code != 0:
            words = " ".join(args[:3])
            raise CloudError(classify(err or out), f"gcloud {words}", (err or out).strip())
        return out

    def _json(self, args: list[str], *, region: bool = False):
        out = self._run(args, region=region, fmt="json")
        try:
            return json.loads(out or "null")
        except ValueError:
            return None

    def _maybe(self, args: list[str], *, region: bool = False):
        """The JSON of a describe, or None when the thing does not exist."""
        try:
            return self._json(args, region=region)
        except CloudError as e:
            if e.kind == "not-found":
                return None
            raise

    def _create(self, args: list[str], *, region: bool = False) -> bool:
        """Create something; False when it was already there."""
        try:
            self._run(args, region=region)
            return True
        except CloudError as e:
            if e.kind == "exists":
                return False
            raise

    # ── the one-time setup a grant covers ─────────────────────────────────────────────────────────────────
    def enable_apis(self, apis) -> list[str]:
        """Turn on the APIs that are off; the ones this call turned on (a fresh API needs minutes before it serves)."""
        on = set((self._run(["services", "list", "--enabled"], fmt="value(config.name)") or "").split())
        missing = [a for a in apis if a not in on]
        if missing:
            self._run(["services", "enable", *missing])
        return missing

    def ensure_repository(self) -> bool:
        return self._create(["artifacts", "repositories", "create", self.n["arRepo"], "--repository-format=docker",
                             f"--location={self.n['region']}", "--description=Software Factory releases"])

    def ensure_service_account(self) -> bool:
        return self._create(["iam", "service-accounts", "create", self.n["serviceAccountId"],
                             "--display-name=Software Factory: " + self.n["service"]["production"]])

    def grant_project_role(self, role: str) -> None:
        self._run(["projects", "add-iam-policy-binding", self.n["project"],
                   f"--member=serviceAccount:{self.n['serviceAccount']}", f"--role={role}", "--condition=None"])

    # ── images ────────────────────────────────────────────────────────────────────────────────────────────
    def image_digest(self, tag: str) -> str:
        """The digest of the image built for ``tag`` (a commit), or "" when none is."""
        got = self._maybe(["artifacts", "docker", "images", "describe", f"{self.n['image']}:{tag}"])
        return str(((got or {}).get("image_summary") or {}).get("digest") or "")

    def build(self, tree: str, tag: str, dockerfile: str = "Dockerfile") -> tuple[bool, str]:
        """Build ``dockerfile`` (a path in the tree) with Cloud Build (no local Docker daemon is needed) and push it as
        ``tag``. ``(built, the end of the build's log)``. A build that fails on the code (a Dockerfile step) is
        (False, log); one that fails on the cloud (a login, a permission) raises CloudError. A Dockerfile other than the
        root one (a recipe's `.cc/deploy/Dockerfile`) is built by a one-step build config, kept outside the tree."""
        image = f"{self.n['image']}:{tag}"
        config = ""
        try:
            if dockerfile and dockerfile != "Dockerfile":
                fd, config = tempfile.mkstemp(prefix="sf-cloudbuild-", suffix=".json")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"steps": [{"name": "gcr.io/cloud-builders/docker",
                                          "args": ["build", "-f", dockerfile, "-t", image, "."]}], "images": [image]}, fh)
                args = ["builds", "submit", tree, f"--config={config}"]
            else:
                args = ["builds", "submit", tree, f"--tag={image}"]
            out = self._run(args, region=True)
            return True, out[-3000:]
        except CloudError as e:
            if e.kind in ("auth", "propagating", *FOR_AN_APPROVER):
                raise
            return False, e.message[-6000:]
        finally:
            if config:
                os.unlink(config)

    def images(self) -> list[dict]:
        return self._maybe(["artifacts", "docker", "images", "list", self.n["image"], "--include-tags"]) or []

    def delete_image(self, digest: str) -> None:
        self._run(["artifacts", "docker", "images", "delete", f"{self.n['image']}@{digest}", "--delete-tags"])

    # ── services and revisions ────────────────────────────────────────────────────────────────────────────
    def describe(self, service: str) -> dict | None:
        return self._maybe(["run", "services", "describe", service], region=True)

    def revisions(self, service: str) -> list[dict]:
        return self._maybe(["run", "revisions", "list", f"--service={service}"], region=True) or []

    def deploy(self, service: str, image: str, *, release: int, commit: str, run: str, env: dict, secrets: dict,
               sql: bool, public: bool, no_traffic: bool, destructive: bool) -> dict:
        """One revision of ``service`` from ``image`` (a digest reference). ``no_traffic`` keeps every request on
        the live revision until ``switch``; a new service cannot be created without traffic, so its first
        revision takes it."""
        exists = self.describe(service) is not None
        args = ["run", "deploy", service, f"--image={image}", f"--service-account={self.n['serviceAccount']}",
                f"--min-instances={_d().MIN_INSTANCES}", f"--max-instances={_d().MAX_INSTANCES}",
                f"--cpu={_d().CPU}", f"--memory={_d().MEMORY}",
                f"--revision-suffix=r{release}-{commit[:7]}", f"--tag={_d().tag(release)}",
                "--labels=" + ",".join(f"{k}={v}" for k, v in {
                    "release": f"r{release}", "commit": commit[:12], "run": run[:8] or "none",
                    "norollback": "true" if destructive else "false", "managed-by": "software-factory"}.items()),
                ]
        # Who may call it: a new service is private unless the deploy asked for public. An existing one keeps the access
        # it has (a person may have made it public from the console) unless this deploy asks for public.
        if public:
            args.append("--allow-unauthenticated")
        elif not exists:
            args.append("--no-allow-unauthenticated")
        if env:
            # A value may hold a comma: gcloud's list syntax takes another delimiter between ^ and ^.
            args.append("--set-env-vars=^@@^" + "@@".join(f"{k}={v}" for k, v in sorted(env.items())))
        if secrets:
            args.append("--set-secrets=" + ",".join(f"{k}={v}:latest" for k, v in sorted(secrets.items())))
        if sql:
            args.append(f"--add-cloudsql-instances={self.n['sqlConnection']}")
        if no_traffic and exists:
            args.append("--no-traffic")
        self._run(args, region=True)
        return self.describe(service) or {}

    def is_public(self, service: str) -> bool:
        """Whether anyone may call the service (allUsers holds roles/run.invoker)."""
        policy = self._maybe(["run", "services", "get-iam-policy", service], region=True) or {}
        return any(b.get("role") == "roles/run.invoker" and "allUsers" in (b.get("members") or [])
                   for b in policy.get("bindings") or [])

    def set_public(self, service: str, public: bool) -> None:
        """Let anyone call the service, or only accounts granted it. An organisation policy that forbids public
        services refuses the first (``org-policy``)."""
        verb = "add-iam-policy-binding" if public else "remove-iam-policy-binding"
        try:
            self._run(["run", "services", verb, service, "--member=allUsers", "--role=roles/run.invoker"], region=True)
        except CloudError as e:
            if public or "not found" not in e.message.lower() and "does not exist" not in e.message.lower():
                raise

    def switch(self, service: str, revision: str) -> dict:
        self._run(["run", "services", "update-traffic", service, f"--to-revisions={revision}=100"], region=True)
        return self.describe(service) or {}

    def delete_revision(self, name: str) -> None:
        self._run(["run", "revisions", "delete", name], region=True)

    def delete_service(self, service: str) -> bool:
        try:
            self._run(["run", "services", "delete", service], region=True)
            return True
        except CloudError as e:
            if e.kind == "not-found":
                return False
            raise

    def run_job(self, job: str, image: str, command: str, *, env: dict, secrets: dict, sql: bool) -> str:
        """Run ``command`` once in the image (a migration, a seed) as a Cloud Run job, and wait for it. The command
        is split as a shell would split it and run without a shell: an image need not have one."""
        argv = shlex.split(command)
        args = ["run", "jobs", "deploy", job, f"--image={image}", f"--service-account={self.n['serviceAccount']}",
                f"--command={argv[0]}", "--execute-now", "--wait", "--max-retries=0", "--tasks=1"]
        if argv[1:]:
            args.append("--args=^@@^" + "@@".join(argv[1:]))
        if env:
            args.append("--set-env-vars=^@@^" + "@@".join(f"{k}={v}" for k, v in sorted(env.items())))
        if secrets:
            args.append("--set-secrets=" + ",".join(f"{k}={v}:latest" for k, v in sorted(secrets.items())))
        if sql:
            args.append(f"--set-cloudsql-instances={self.n['sqlConnection']}")
        return self._run(args, region=True)

    def deploy_worker_pool(self, pool: str, image: str, command: str, *, release: int, commit: str, run: str,
                           env: dict, secrets: dict, sql: bool) -> str:
        """The app's background process (``command``, split as a shell would and run without one) as a Cloud Run
        worker pool from ``image``: one instance, always on, no address. Each call moves it to that image."""
        argv = shlex.split(command)
        args = ["run", "worker-pools", "deploy", pool, f"--image={image}", f"--service-account={self.n['serviceAccount']}",
                f"--command={argv[0]}", "--instances=1", f"--cpu={_d().CPU}", f"--memory={_d().MEMORY}",
                f"--revision-suffix=r{release}-{commit[:7]}",
                "--labels=" + ",".join(f"{k}={v}" for k, v in {
                    "release": f"r{release}", "commit": commit[:12], "run": run[:8] or "none",
                    "managed-by": "software-factory"}.items())]
        if argv[1:]:
            args.append("--args=^@@^" + "@@".join(argv[1:]))
        if env:
            args.append("--set-env-vars=^@@^" + "@@".join(f"{k}={v}" for k, v in sorted(env.items())))
        if secrets:
            args.append("--set-secrets=" + ",".join(f"{k}={v}:latest" for k, v in sorted(secrets.items())))
        if sql:
            args.append(f"--set-cloudsql-instances={self.n['sqlConnection']}")
        return self._run(args, region=True)

    def delete_worker_pool(self, pool: str) -> bool:
        try:
            self._run(["run", "worker-pools", "delete", pool], region=True)
            return True
        except CloudError as e:
            if e.kind == "not-found":
                return False
            raise

    def delete_job(self, job: str) -> None:
        try:
            self._run(["run", "jobs", "delete", job], region=True)
        except CloudError as e:
            if e.kind != "not-found":
                raise

    # ── secrets ───────────────────────────────────────────────────────────────────────────────────────────
    def secret_exists(self, sid: str) -> bool:
        return self._maybe(["secrets", "describe", sid]) is not None

    def secret_put(self, sid: str, value: str) -> None:
        """Store ``value`` as the secret's newest version. It passes through a file only this user can read, removed
        at once: never a command line (other users see those) and never a log."""
        fd, path = tempfile.mkstemp(prefix="sf-secret-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(value)
            if not self._create(["secrets", "create", sid, "--replication-policy=automatic", f"--data-file={path}"]):
                self._run(["secrets", "versions", "add", sid, f"--data-file={path}"])
        finally:
            os.unlink(path)

    def secret_grant(self, sid: str) -> None:
        self._run(["secrets", "add-iam-policy-binding", sid, f"--member=serviceAccount:{self.n['serviceAccount']}",
                   "--role=roles/secretmanager.secretAccessor"])

    # ── Cloud SQL ─────────────────────────────────────────────────────────────────────────────────────────
    def ensure_instance(self) -> bool:
        """The Postgres instance, created once (Cloud SQL takes several minutes; gcloud waits for it)."""
        if self._maybe(["sql", "instances", "describe", self.n["sqlInstance"]]) is not None:
            return False
        return self._create(["sql", "instances", "create", self.n["sqlInstance"], f"--database-version={_d().SQL_VERSION}",
                             f"--tier={_d().SQL_TIER}", "--edition=ENTERPRISE", f"--region={self.n['region']}",
                             "--storage-auto-increase"])

    def ensure_database(self, env: str) -> bool:
        return self._create(["sql", "databases", "create", self.n["database"][env], f"--instance={self.n['sqlInstance']}"])

    def set_database_user(self, env: str, password: str) -> None:
        """The environment's database user, with a new password. Cloud SQL takes it only on the command line;
        the password is a fresh random one the harness stores in Secret Manager and nowhere else."""
        user = self.n["dbUser"][env]
        if not self._create(["sql", "users", "create", user, f"--instance={self.n['sqlInstance']}", f"--password={password}"]):
            self._run(["sql", "users", "set-password", user, f"--instance={self.n['sqlInstance']}", f"--password={password}"])

    def delete_instance(self) -> bool:
        """Delete the Postgres instance and every database in it. Permanent: only a teardown whose person typed the
        instance's name calls it."""
        try:
            self._run(["sql", "instances", "delete", self.n["sqlInstance"]])
            return True
        except CloudError as e:
            if e.kind == "not-found":
                return False
            raise

    def backup(self, description: str) -> None:
        self._run(["sql", "backups", "create", f"--instance={self.n['sqlInstance']}", f"--description={description[:100]}"])

    def database_url(self, env: str, password: str) -> str:
        return (f"postgresql://{self.n['dbUser'][env]}:{password}@localhost/{self.n['database'][env]}"
                f"?host=/cloudsql/{self.n['sqlConnection']}")

    # ── what happened after a switch ──────────────────────────────────────────────────────────────────────
    def server_errors(self, service: str, revision: str, since_iso: str, until_iso: str = "") -> int:
        flt = (f'resource.type="cloud_run_revision" AND resource.labels.service_name="{service}" AND '
               f'resource.labels.revision_name="{revision}" AND httpRequest.status>=500 AND timestamp>="{since_iso}"'
               + (f' AND timestamp<"{until_iso}"' if until_iso else ""))
        got = self._json(["logging", "read", flt, "--limit=1000"])
        return len(got or [])

    # ── reaching a private service from this machine ──────────────────────────────────────────────────────
    def proxy_installed(self) -> bool:
        out = self._run(["components", "list", f"--filter=id={PROXY_COMPONENT}"], fmt="value(state.name)")
        return "Installed" in out and "Not Installed" not in out

    def proxy(self, service: str, tag: str = "") -> str:
        """A local address for a private service (``tag``: one tagged revision), with the operator's identity
        attached by gcloud. One proxy per service and tag, kept running and reused: the deploy's health check and the
        console's Open all go through it, and no agent ever holds a token."""
        key = re.sub(r"[^a-z0-9-]+", "-", f"{self.n['project']}-{self.n['region']}-{service}-{tag or 'all'}".lower())
        state = os.path.join(_home(), "proxies", key + ".json")
        held = _read(state)
        if (held and _alive(int(held.get("pid") or 0)) and _is_our_proxy(int(held["pid"]), service)
                and csf_port.owner(held["port"], held.get("launch")) == "owned" and csf_port.connected(held["port"])):
            return f"http://127.0.0.1:{held['port']}"
        if self._runner:
            return "http://127.0.0.1:1"  # tests: no process
        try:
            return csf_port.infrastructure("Cloud Run proxy", lambda: self._start_proxy(service, tag, state))
        except OSError as exc:
            raise CloudError("error", "gcloud run services proxy", str(exc)) from exc

    def _start_proxy(self, service, tag, state):
        import secrets
        token = secrets.token_hex(16)
        port = int(csf_port.allocate(["PORT"], token)["PORT"])
        os.makedirs(os.path.dirname(state), exist_ok=True)
        argv = [gcloud_path(), "run", "services", "proxy", service, f"--project={self.n['project']}",
                f"--region={self.n['region']}", f"--port={port}", *([f"--tag={tag}"] if tag else [])]
        try:
            log = state[:-5] + ".log"
            since = os.path.getsize(log) if os.path.isfile(log) else 0
            pid = check_execution.start_detached(argv, log,
                    env=check_execution.inherited_environment({"CSF_LAUNCH_ID": token}))
        except OSError as exc:
            raise CloudError("error", "gcloud run services proxy", str(exc)) from exc
        for _ in csf_port.startup_ticks("Cloud Run proxy", pid, log, since):
            status = csf_port.owner(port, token)
            if status == "foreign":
                if csf_port.tagged(pid, token):
                    os.kill(pid, signal.SIGTERM)
                raise csf_port.AddressConflict(f"foreign listener on {port}")
            if status == "owned" and csf_port.connected(port):
                break
        else:
            with open(state[:-5] + ".log", "rb") as fh:
                tail = fh.read()[-1500:].decode("utf-8", "replace")
            raise CloudError(classify(tail), "gcloud run services proxy", tail.strip() or "the proxy exited")
        with open(state, "w", encoding="utf-8") as fh:
            json.dump({"pid": pid, "port": port, "launch": token, "service": service, "tag": tag, "argv": argv[1:5],
                       "startedAt": time.time()}, fh)
        return f"http://127.0.0.1:{port}"

    def stop_proxy(self, service: str, tag: str = "") -> bool:
        key = re.sub(r"[^a-z0-9-]+", "-", f"{self.n['project']}-{self.n['region']}-{service}-{tag or 'all'}".lower())
        state = os.path.join(_home(), "proxies", key + ".json")
        held = _read(state)
        pid = int(held.get("pid") or 0)
        stopped = False
        if pid and _alive(pid) and _is_our_proxy(pid, service):
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)  # gcloud and the proxy binary it runs
                stopped = True
            except OSError:
                pass
        try:
            os.unlink(state)
        except OSError:
            pass
        return stopped


# ── one deploy of a service at a time ─────────────────────────────────────────────────────────────────────
def _lease_path(n: dict) -> str:
    return os.path.join(_home(), "leases", f"{n['project']}-{n['region']}-{n['service']['production']}.json")


def _run_status(run: str) -> str:
    from . import conductor_config
    try:
        return str((conductor_config.api("GET", f"/workflow/{run}?includeTasks=false") or {}).get("status") or "")
    except Exception:  # noqa: BLE001 - Conductor unreachable: treat the holder as alive, and look again
        return "RUNNING"


def take_lease(n: dict, run: str) -> str:
    """Take the service's lease for ``run``; the run holding it ("" when ``run`` now holds it). A holder whose run
    has ended (stopped, finished, failed) no longer holds it: a run stopped mid-release never locks the service."""
    path = _lease_path(n)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        held = _read(path)
        holder = str(held.get("run") or "")
        if holder and holder != run and _run_status(holder) in ("RUNNING", "PAUSED"):
            return holder
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"run": run, "ts": time.time()}, fh)
        return ""


def drop_lease(n: dict, run: str) -> None:
    path = _lease_path(n)
    if not os.path.exists(path):
        return
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if str(_read(path).get("run") or "") == run:
            os.unlink(path)


def _d():
    from . import deploy
    return deploy


def new_password() -> str:
    return _secrets.token_urlsafe(24)


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_list(path: str) -> list:
    try:
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)
        return got if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _is_our_proxy(pid: int, service: str) -> bool:
    """Only a process this module started is ever stopped: the pid must still be gcloud proxying this service."""
    r = _exec_run(["ps", "-o", "command=", "-p", str(pid)], check=False)
    return "services proxy" in r.stdout and service in r.stdout


def probe(url: str) -> tuple[bool, int, str]:
    """One GET: ``(2xx, status, the start of the body)``. Bound the probe of the configured service."""
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=2) as r:  # noqa: S310 - our own proxy
            body = r.read(400).decode("utf-8", "replace")
            return 200 <= r.status < 300, r.status, body
    except urllib.error.HTTPError as e:
        return False, e.code, e.read(400).decode("utf-8", "replace")
    except OSError as e:
        return False, 0, str(e)
