"""The `deploy` workflow's harness steps (docs/DEPLOY.md): prepare (packaging by recipe), build, release (a revision
that takes no traffic yet, and its health) and settle (switch, watch, keep or roll back). Deploy is independent of QA:
any finished build can be deployed. No agent runs unless no recipe fits the code. The rules are in common/deploy.py and the cloud commands in common/cloud_run.py; these are the wiring.

A deploy run never ends FAILED (rule #1). A cloud outage is a wait: an expired gcloud login waits for the operator,
and what only a person can settle (a disabled API, billing, a permission, a quota, an organisation policy) goes to
an approver in gcloud's own words. A release that cannot go out ends the run NOT_DEPLOYED with the reason, and the
console offers a build run that fixes it.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time

from conductor.client.worker.worker_task import worker_task

from common import cloud_run, deploy
from common.results import fail, ok, wait

AUTH_RECHECK_S = 300
PROBES, PROBE_GAP_S = 10, 3      # a cold instance answers within a few probes; then it is reported, not awaited
WATCH_GAP_S = 15
STEP_KIND = "deploy_step"
# How long a freshly enabled API may refuse calls before it is a question for an approver, and how often to try again.
PROPAGATION_S, PROPAGATION_GAP_S = 15 * 60, 60


def _apis_enabled_at(run: str) -> float:
    """When this run turned on APIs (0 when it turned none on)."""
    from common import blackboard as bb
    try:
        return max((float((f.get("data") or {}).get("apisEnabledAt") or 0) for f in bb.read_facts(run, kind=STEP_KIND)), default=0.0)
    except Exception:  # noqa: BLE001 - no board: no wait
        return 0.0


def _mapping(value) -> dict:
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def _true(value) -> bool:
    return str(value).strip().lower() == "true"


def _step(run: str, step: str, text: str, **data) -> None:
    """What the deploy did, on its board: the console's run page and the report read these."""
    if not run:
        return
    from common import blackboard as bb
    try:
        bb.post_fact(run, "harness:deploy", STEP_KIND, {"step": step, "text": text, **data})
    except Exception:  # noqa: BLE001 - the board is a record, never a reason to stop a deploy
        pass


def _settings(i: dict) -> dict:
    return {"project": str(i.get("gcpProject") or "").strip(), "region": str(i.get("gcpRegion") or "").strip(),
            "arRepo": str(i.get("arRepo") or "").strip() or deploy.DEFAULT_AR_REPO}


def _names(i: dict) -> dict:
    n = _mapping(i.get("names"))
    return n if n.get("project") else {}


def _repo_key(i: dict) -> str:
    from swarm import approval
    return approval.repo_key(None, str(i.get("repoPath") or ""))


# ── the cloud's own outages: waits and questions, never a failed run ─────────────────────────────────────
def _guarded(task, step: str, body):
    i = task.input_data or {}
    run = str(i.get("runId") or "")
    try:
        return body()
    except cloud_run.CloudError as e:
        if e.kind == "auth":
            _step(run, step, "waiting for the operator to sign in to gcloud again (`gcloud auth login`): " + e.message[:300])
            return wait(task, AUTH_RECHECK_S, {"waiting": "gcloud login", "message": e.message[:600]},
                        [f"[{step}] gcloud needs the operator to sign in again; looking again in {AUTH_RECHECK_S} s"])
        enabled = _apis_enabled_at(run)
        if e.kind == "propagating" and enabled and time.time() - enabled < PROPAGATION_S:
            # This run turned the APIs on minutes ago: Google Cloud is still enabling them. Not a question for anyone.
            return wait(task, PROPAGATION_GAP_S, {"waiting": "Google Cloud to finish turning on the APIs this run enabled"},
                        [f"[{step}] the APIs were turned on {int(time.time() - enabled)} s ago and do not serve yet: "
                         f"trying again in {PROPAGATION_GAP_S} s"])
        if e.kind in cloud_run.FOR_AN_APPROVER or e.kind == "propagating":
            first = e.message.strip().splitlines()[-1][:160] if e.message.strip() else e.kind
            decision = _ask(task, {"kind": "decision", "target": f"cloud {e.kind}: {first}",
                                   "why": f"The deploy's {step} step was refused by Google Cloud ({e.command}). Fix it in "
                                          f"the project, then grant this request to carry on; deny it to stop the "
                                          f"deploy. gcloud said: {e.message[-1200:]}"},
                            progress=f"waiting for an approver: Google Cloud refused {e.command} ({e.kind})")
            if decision.get("decision") == "grant":
                return wait(task, 5, {"retrying": e.kind}, [f"[{step}] the approver says it is fixed: running {step} again"])
            why = f"Google Cloud refused {e.command} ({e.kind}) and the approver " + (
                "denied carrying on" if decision.get("decision") == "deny" else "did not decide") + f": {e.message[-600:]}"
            _step(run, step, why)
            return ok(task, {"blocked": why}, [f"[{step}] not deployed: {why[:300]}"])
        return fail(task, step, e)
    except Exception as e:  # noqa: BLE001 - anything else: Conductor retries the step
        return fail(task, step, e)


def _ask(task, request: dict, *, progress: str) -> dict:
    from common.progress import ProgressReporter
    from swarm import approval
    i = task.input_data or {}
    reporter = ProgressReporter(task, heartbeat_s=15.0).start()
    try:
        return approval.ask_and_wait(str(i.get("runId") or ""), request, workdir=str(i.get("workdir") or "."),
                                     repo=_repo_key(i), by="harness:deploy", reporter=reporter, progress=progress,
                                     wait_s=float(i.get("permissionWaitMinutes") or 0) * 60)
    finally:
        reporter.stop()


# ── prepare ───────────────────────────────────────────────────────────────────────────────────────────────
@worker_task(task_definition_name="deploy_prepare")
def deploy_prepare(task):
    """What this deploy works with: the settings, the service and its cloud names, the commit, and whether the code
    needs packaging first. Waits its turn when another run is deploying the same service."""
    i = task.input_data or {}
    try:
        from common import git
        run, work = str(i.get("runId") or ""), str(i["workdir"])
        settings = _settings(i)
        service = deploy.service_name(str(i.get("repoPath") or ""), str(i.get("service") or ""))
        if not settings["project"] or not settings["region"]:
            why = ("no Google Cloud project or region to deploy to: set DEPLOY_GCP_PROJECT and DEPLOY_GCP_REGION in .env "
                   "(the console fills a deploy's gcpProject and gcpRegion from them), or pass them when starting the run")
            _step(run, "prepare", why)
            return ok(task, {"blocked": why, "service": service, "package": False})
        n = deploy.names(settings, service)
        holder = cloud_run.take_lease(n, run)
        if holder:
            return wait(task, 30, {"waiting": f"deploy run {holder} of {service}"},
                        [f"[deploy_prepare] {service} is being deployed by run {holder}: this one waits its turn"])
        release = deploy.read_release(work)
        problems = deploy.release_problems(release, work)
        recipe = ""
        if problems and not str(release.get("notDeployable") or "").strip():
            # Packaging by recipe (common/deploy_recipes.py): the same code gets the same Dockerfile on every run. The
            # agent packages only what no recipe fits.
            from common import deploy_recipes
            chosen = deploy_recipes.choose(work)
            if chosen.get("recipe"):
                deploy_recipes.write(work, chosen)
                release = deploy.read_release(work)
                problems = deploy.release_problems(release, work)
                recipe = chosen["recipe"]
                _step(run, "prepare", f"packaged by the `{recipe}` recipe: {chosen['release'].get('summary')}", recipe=recipe)
            else:
                problems.append(f"no recipe fits: {chosen.get('why')}")
                _step(run, "prepare", f"no recipe fits ({chosen.get('why')}): the packaging agent packages it")
        app = cloud_run._read(os.path.join(work, ".cc", "qa", "app.json"))
        guide = ("THE CODE IS NOT PACKAGED YET, OR ITS PACKAGING HAS PROBLEMS:\n" + "\n".join(f"- {p}" for p in problems)
                 if problems else "The code is packaged: build it as it is.")
        if app:
            guide += ("\n\nHOW QA RUNS THIS APP (`.cc/qa/app.json`, proven by its tests):\n"
                      + json.dumps({k: app.get(k) for k in ("kind", "prepare", "start", "url", "ports", "services")}, indent=1))
        _step(run, "prepare", f"deploying {service} to {settings['project']}/{settings['region']}"
              + (": packaging first" if problems else ": already packaged"))
        return ok(task, {"service": service, "names": n, "commit": git.head(work), "package": bool(problems),
                         "recipe": recipe, "packageGuide": guide, "settings": settings, "blocked": ""},
                  [f"[deploy_prepare] {service}: " + ("; ".join(problems) if problems else "packaged")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "deploy_prepare", e)


# ── build ─────────────────────────────────────────────────────────────────────────────────────────────────
def _commit_packaging(work: str, structured: dict) -> str:
    """Keep the package step's work on the deploy branch: its release file, written from its structured answer,
    and every file it changed. The branch is handed back, so the next build continues with the packaging."""
    from common import git
    if structured:
        os.makedirs(os.path.join(work, deploy.DIR), exist_ok=True)
        with open(os.path.join(work, deploy.RELEASE_FILE), "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in structured.items() if k in deploy.RELEASE_SCHEMA["properties"]}, fh, indent=1)
            fh.write("\n")
    git.git(work, "add", "-A")
    if git.git(work, "diff", "--cached", "--quiet", check=False).code != 0:
        git.git(work, "commit", "--quiet", "-m", "Package for Cloud Run (deploy)")
    return git.head(work)


def _setup(cloud, release: dict, run: str) -> list[str]:
    """The one-time setup the grant covers; each part is a no-op when it is already there."""
    n, done = cloud.n, []
    postgres = release.get("database") == "postgres"
    turned_on = cloud.enable_apis(list(deploy.APIS) + ([deploy.SQL_API] if postgres else []))
    if turned_on:
        _step(run, "setup", "turned on the APIs " + ", ".join(turned_on), apisEnabledAt=time.time())
    if cloud.ensure_repository():
        done.append(f"created the image repository {n['arRepo']}")
    if cloud.ensure_service_account():
        done.append(f"created the service account {n['serviceAccountId']}")
    if postgres:
        if cloud.ensure_instance():
            done.append(f"created the Cloud SQL instance {n['sqlInstance']}")
        cloud.grant_project_role("roles/cloudsql.client")
        for env in deploy.ENVS:
            cloud.ensure_database(env)
    for line in done:
        _step(run, "setup", line)
    return done


@worker_task(task_definition_name="deploy_build")
def deploy_build(task):
    """Check the packaging, get the approver's grant for what the release needs, set the cloud up once, and build the
    image for this commit (reused when it was built before). A build that fails on the code goes back to the package
    step with its log."""
    i = task.input_data or {}
    if str(i.get("blocked") or "").strip():
        return ok(task, {"built": False, "package": False, "blocked": str(i["blocked"])})

    def body():
        run, work, n = str(i.get("runId") or ""), str(i["workdir"]), _names(i)
        commit = _commit_packaging(work, _mapping(_mapping(i.get("packaged")).get("structured")))
        release = deploy.read_release(work)
        problems = deploy.release_problems(release, work)
        if str(release.get("notDeployable") or "").strip():
            why = f"the package step found this code cannot run on Cloud Run: {release['notDeployable']}"
            _step(run, "build", why)
            return ok(task, {"built": False, "package": False, "blocked": why})
        if problems:
            log = "The packaging is not finished:\n" + "\n".join(f"- {p}" for p in problems)
            _step(run, "build", log)
            return ok(task, {"built": False, "package": True, "log": log, "blocked": "" if _more(i) else log})
        if release.get("stores"):
            why = (f"the app needs {', '.join(map(str, release['stores']))}, which the harness does not provide on Cloud Run "
                   "yet (only Postgres): the release cannot run without it")
            _step(run, "build", why)
            return ok(task, {"built": False, "package": False, "blocked": why})
        public = _true(i.get("public"))
        request = deploy.permission_request(n, release, public=public)
        decision = _ask(task, request, progress="waiting for an approver to grant the deploy: " + request["target"])
        if decision.get("decision") != "grant":
            why = ("the approver denied the deploy" if decision.get("decision") == "deny" else
                   "nobody granted the deploy") + f" ({request['target']})"
            _step(run, "build", why)
            return ok(task, {"built": False, "package": False, "blocked": why})
        cloud = cloud_run.Cloud(n)
        _setup(cloud, release, run)
        missing = [f"{deploy.secret_id(n['service']['production'], env, s)}" for s in deploy.provided_secrets(release)
                   for env in deploy.ENVS if not cloud.secret_exists(deploy.secret_id(n['service']['production'], env, s))]
        if missing:
            decision = _ask(task, {"kind": "decision", "target": "secrets " + ",".join(missing),
                                   "why": "The app needs secrets only a person can provide. Create each in Secret Manager "
                                          f"in project {n['project']}, then grant this "
                                          f"request: {', '.join(missing)}"},
                            progress="waiting for an approver to provide secrets: " + ", ".join(missing))
            if decision.get("decision") != "grant":
                why = "the secrets the app needs were not provided: " + ", ".join(missing)
                return ok(task, {"built": False, "package": False, "blocked": why})
            return wait(task, 5, {"retrying": "secrets"})
        # The image is the code's: keyed by the code tree without `.cc` (common/git.py code_tree), so an unchanged tree is
        # never built or pushed again. Keyed by commit, every deploy run rebuilt: each makes a packaging or report commit.
        from common import git
        code = git.code_tree(work)
        tag = ("t" + code[:12]) if code else commit[:12]
        digest = cloud.image_digest(tag)
        log = ""
        if not digest:
            _step(run, "build", f"building the image for {tag} with Cloud Build")
            built, log = cloud.build(work, tag, str(release.get("dockerfile") or "Dockerfile"))
            if not built:
                _step(run, "build", "the image did not build: " + log[-600:])
                return ok(task, {"built": False, "package": True, "log": log,
                                 "blocked": "" if _more(i) else "the image did not build after "
                                 f"{deploy.PACKAGE_ATTEMPTS} tries: {log[-1500:]}"})
            digest = cloud.image_digest(tag)
        image = f"{n['image']}@{digest}"
        _step(run, "build", f"image {image}", image=image)
        return ok(task, {"built": True, "package": False, "image": image, "commit": commit, "release": release,
                         "blocked": "", "log": log[-2000:]})
    return _guarded(task, "deploy_build", body)


def _more(i: dict) -> bool:
    """Whether the package step gets another try after this build (the loop's own count, 1-based)."""
    return int(i.get("attempt") or 1) < deploy.PACKAGE_ATTEMPTS


# ── release: production, before it takes traffic ─────────────────────────────────────────────────────────
def _secrets_for(cloud, release: dict, env: str, run: str) -> dict:
    """The environment's secrets, as Cloud Run env name → Secret Manager id: the generated ones made once and
    kept (a session key that changed every release would sign everyone out), the person's own, and DATABASE_URL
    with a password set by the harness."""
    n, svc = cloud.n, cloud.n["service"]["production"]
    out = {}
    for name in deploy.generated_secrets(release):
        sid = deploy.secret_id(svc, env, name)
        if not cloud.secret_exists(sid):
            cloud.secret_put(sid, cloud_run.new_password())
        out[name] = sid
    for name in deploy.provided_secrets(release):
        out[name] = deploy.secret_id(svc, env, name)
    if release.get("database") == "postgres":
        sid = deploy.secret_id(svc, env, "DATABASE_URL")
        if not cloud.secret_exists(sid):
            password = cloud_run.new_password()
            cloud.set_database_user(env, password)
            cloud.secret_put(sid, cloud.database_url(env, password))
        out["DATABASE_URL"] = sid
    for sid in sorted(set(out.values())):
        cloud.secret_grant(sid)
    return out


def _ensure_proxy(task, cloud, service: str, tag: str = "") -> str:
    """A local address for the private service. The proxy is a gcloud component; installing it downloads code, so
    an approver does it the first time (`gcloud components install cloud-run-proxy`)."""
    while not cloud.proxy_installed():
        decision = _ask(task, {"kind": "decision", "target": f"install gcloud component {cloud_run.PROXY_COMPONENT}",
                               "why": "The deploy's health check and the console reach the private service through `gcloud run services proxy`, "
                                      "which needs a gcloud component this machine does not have. Run `gcloud "
                                      f"components install {cloud_run.PROXY_COMPONENT}`, then grant this request."},
                        progress=f"waiting for an approver to install the gcloud component {cloud_run.PROXY_COMPONENT}")
        if decision.get("decision") != "grant":
            raise cloud_run.CloudError("component", "gcloud run services proxy",
                                       f"the {cloud_run.PROXY_COMPONENT} component is not installed and was not approved")
    return cloud.proxy(service, tag)


def _healthy(url: str, path: str) -> tuple[bool, str]:
    said = ""
    for n in range(PROBES):
        good, status, body = cloud_run.probe(url.rstrip("/") + path)
        if good:
            return True, f"{path} answered {status}"
        said = f"{path} answered {status or 'nothing'}: {body[:200]}"
        time.sleep(PROBE_GAP_S)
    return False, said


@worker_task(task_definition_name="deploy_release")
def deploy_release(task):
    """Put the image on the service without moving any traffic to it: a backup and the migration first when the app
    keeps data, then a revision tagged `rel<n>`, which must answer its health path and serve its front page. A new
    service cannot be created without traffic: its first revision takes it at once."""
    i = task.input_data or {}
    if str(i.get("blocked") or "").strip() or not _true(i.get("built")):
        return ok(task, {"promoted": False, "blocked": str(i.get("blocked") or "") or "no image was built"})

    def body():
        from common.progress import ProgressReporter
        run, n = str(i.get("runId") or ""), _names(i)
        cloud = cloud_run.Cloud(n)
        release, image, commit = _mapping(i.get("release")), str(i["image"]), str(i.get("commit") or "")
        postgres = release.get("database") == "postgres"
        env = {str(e.get("name")): str(e.get("value")) for e in _list(release.get("env")) if isinstance(e, dict)}
        prod = n["service"]["production"]
        reporter = ProgressReporter(task, heartbeat_s=15.0).start()
        try:
            number = deploy.next_release(cloud.revisions(prod))
            before = cloud.describe(prod)
            live = deploy.live_revision(before)
            secrets = _secrets_for(cloud, release, "production", run)
            if str(release.get("migrate") or "").strip():
                if postgres and before is not None:
                    reporter.update({"progress": "backing up the database before the migration"})
                    cloud.backup(f"before r{number} ({commit[:12]}), deploy run {run[:8]}")
                    _step(run, "release", f"backed up {n['sqlInstance']} before migrating for r{number}")
                reporter.update({"progress": "migrating the database"})
                cloud.run_job(n["job"]["production"], image, release["migrate"], env=env, secrets=secrets, sql=postgres)
            if str(release.get("register") or "").strip():
                # What the app defines on an outside service (its Conductor workflows), before the release that uses it.
                reporter.update({"progress": f"registering: {release['register']}"})
                cloud.run_job(n["registerJob"]["production"], image, release["register"], env=env, secrets=secrets,
                              sql=postgres)
                _step(run, "release", f"ran `{release['register']}` for r{number}")
            reporter.update({"progress": f"deploying r{number} to {prod} without traffic"})
            after = cloud.deploy(prod, image, release=number, commit=commit, run=run, env=env, secrets=secrets,
                                 sql=postgres, public=_true(i.get("public")), no_traffic=True,
                                 destructive=bool(release.get("destructiveMigration")))
            revision = str(_mapping(after.get("status")).get("latestCreatedRevisionName") or "")
            created = before is None
            # A new service took its first revision's traffic at once; an existing one's new revision is reached by its tag.
            url = _ensure_proxy(task, cloud, prod, "" if created else deploy.tag(number))
            good, said = _healthy(url, str(release.get("health") or "/"))
            if good:
                # The front page must not be a server error. Read only: nothing is written to the app's data.
                _, status, _ = cloud_run.probe(url.rstrip("/") + "/")
                said += f"; / answered {status or 'nothing'}"
                good = 0 < status < 500
            _step(run, "release", f"r{number} as {revision}: {said}", release=number, revision=revision)
            if not good:
                return ok(task, {"promoted": False, "revision": revision, "previous": live, "created": created,
                                 "release": number, "why": f"r{number} is not healthy before taking traffic: {said}"})
            return ok(task, {"promoted": True, "revision": revision, "previous": live, "created": created,
                             "release": number, "why": ""})
        finally:
            reporter.stop()
    return _guarded(task, "deploy_release", body)


# ── settle ────────────────────────────────────────────────────────────────────────────────────────────────
def _iso(t: float) -> str:
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _watch(task, cloud, prod: str, revision: str, previous: str, minutes: float, path: str) -> tuple[bool, str]:
    from common.progress import ProgressReporter
    url = cloud.proxy(prod)
    switched = time.time()
    probes: list[bool] = []
    reporter = ProgressReporter(task, heartbeat_s=15.0).start()
    try:
        while time.time() - switched < minutes * 60 and not reporter.ended():
            good, status, _ = cloud_run.probe(url.rstrip("/") + path)
            probes.append(good)
            reporter.update({"progress": f"watching {revision}: {len(probes)} probes, {probes.count(False)} failed"})
            if len(probes) >= 2 and not probes[-1] and not probes[-2]:
                break  # two in a row: no reason to wait out the window
            time.sleep(WATCH_GAP_S)
    finally:
        reporter.stop()
    window = max(time.time() - switched, 60.0)
    new_errors = cloud.server_errors(prod, revision, _iso(switched))
    baseline = cloud.server_errors(prod, previous, _iso(switched - window), _iso(switched)) if previous else 0
    return deploy.watch_verdict(probes, new_errors, baseline)


@worker_task(task_definition_name="deploy_settle")
def deploy_settle(task):
    """Switch production to the new revision, watch it, keep it or roll back; prune old revisions and images; write the
    report; free the service for the next deploy. A release that did not go out is recorded with its reason."""
    i = task.input_data or {}

    def body():
        from common import budget_gate, git
        run, work, n = str(i.get("runId") or ""), str(i.get("workdir") or ""), _names(i)
        promote = _mapping(i.get("promote"))
        outcome = {"verdict": "NOT_DEPLOYED", "project": n.get("project"), "region": n.get("region"),
                   "service": (n.get("service") or {}).get("production"), "commit": str(i.get("commit") or ""),
                   "image": str(i.get("image") or ""), "release": promote.get("release")}
        why = next((str(x) for x in (i.get("blocked"), promote.get("why")) if str(x or "").strip()), "")
        cloud = cloud_run.Cloud(n) if n else None
        if cloud and _true(promote.get("created")) and not _true(promote.get("promoted")) and promote.get("revision"):
            # A new service cannot be created without traffic: its first revision is live although it failed its check,
            # and there is no earlier one to go back to.
            outcome.update({"verdict": "DEPLOYED_UNHEALTHY", "revision": str(promote["revision"])})
            outcome["url"] = str(_mapping((cloud.describe(n["service"]["production"]) or {}).get("status")).get("url") or "")
        if cloud and _true(promote.get("promoted")):
            prod, revision, previous = n["service"]["production"], str(promote["revision"]), str(promote.get("previous") or "")
            if not _true(promote.get("created")):
                cloud.switch(prod, revision)
                _step(run, "switch", f"{revision} takes all of {prod}'s traffic")
            release = _mapping(i.get("releaseFile"))
            minutes = float(i.get("watchMinutes") if str(i.get("watchMinutes") or "").strip() != "" else deploy.WATCH_MINUTES)
            if not previous or minutes <= 0:
                # A watch protects by switching back to the release before. A first release has none: it passed its
                # check before taking traffic, and watching it changed nothing but how long the run stayed open (ten
                # minutes, deploy runs 70e0ccff and c3044bb1).
                holds, said = True, ("no watch: a first release has no earlier one to go back to" if not previous
                                     else "no watch: watchMinutes is 0")
            else:
                holds, said = _watch(task, cloud, prod, revision, previous, minutes, str(release.get("health") or "/"))
            outcome["watch"] = said
            _step(run, "watch", said)
            if holds:
                outcome["verdict"], outcome["revision"] = "DEPLOYED", revision
                if str(release.get("worker") or "").strip():
                    # The background process moves to a release only once production keeps it: a rolled-back release
                    # leaves the worker on the code production still runs.
                    pool = n["workerPool"]["production"]
                    cloud.deploy_worker_pool(pool, str(i.get("image") or ""), str(release["worker"]),
                                             release=int(promote.get("release") or 0), commit=str(i.get("commit") or ""),
                                             run=run, env={str(e.get("name")): str(e.get("value"))
                                                           for e in _list(release.get("env")) if isinstance(e, dict)},
                                             secrets=_secrets_for(cloud, release, "production", run),
                                             sql=release.get("database") == "postgres")
                    outcome["worker"] = pool
                    _step(run, "worker", f"{pool} runs `{release['worker']}` on r{promote.get('release')}")
            else:
                cloud.switch(prod, previous)
                outcome.update({"verdict": "ROLLED_BACK", "revision": previous, "rolledBackTo": previous})
                why = f"{revision} did not hold after the switch ({said}): production is back on {previous}"
                _step(run, "rollback", why)
            described = cloud.describe(prod) or {}
            outcome["url"] = str(_mapping(described.get("status")).get("url") or "")
            live = {deploy.live_revision(cloud.describe(prod)), revision, previous} - {""}
            for name in deploy.prune(cloud.revisions(prod), live):
                cloud.delete_revision(name)
            keep_digests = {str(i.get("image") or "").rsplit("@", 1)[-1]}
            images = sorted(cloud.images(), key=lambda im: str(im.get("createTime") or ""), reverse=True)
            for im in images[deploy.KEEP:]:
                digest = str(im.get("version") or "")
                if digest and digest not in keep_digests:
                    cloud.delete_image(digest)
            cloud.stop_proxy(prod, deploy.tag(int(promote.get("release") or 0)))
        outcome["why"] = why
        outcome["fixRequest"] = deploy.fix_request(outcome, run)
        text = deploy.report(outcome)
        if work and os.path.isdir(work):
            os.makedirs(os.path.join(work, deploy.DIR), exist_ok=True)
            with open(os.path.join(work, deploy.REPORT_MD), "w", encoding="utf-8") as fh:
                fh.write(text)
            git.git(work, "add", "-A")
            if git.git(work, "diff", "--cached", "--quiet", check=False).code != 0:
                git.git(work, "commit", "--quiet", "-m", f"Deploy report: {outcome['verdict']}")
        if n:
            cloud_run.drop_lease(n, run)
        spend = budget_gate.read_spend(run)["usd"] if run else 0
        _step(run, "settle", f"{outcome['verdict']}" + (f": {why}" if why else ""), verdict=outcome["verdict"])
        return ok(task, {**outcome, "report": text, "spentUsd": spend, "delivered": outcome["verdict"] == "DEPLOYED"},
                  [f"[deploy_settle] {outcome['verdict']}" + (f": {why[:300]}" if why else "")])
    return _guarded(task, "deploy_settle", body)
