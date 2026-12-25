"""The deploy workflow's rules (common/deploy.py) and the shape of the gcloud commands it runs (common/cloud_run.py).
These check pure logic and command lines with a fake gcloud; a deploy is proven by a live run (docs/DEPLOY.md)."""
import json
import os

import pytest

from common import cloud_run, deploy, qa

N = deploy.names({"project": "proj-1", "region": "us-central1"}, "crm")


def _rev(name, release, *, norollback=False, created="2026-11-22T00:00:00Z"):
    return {"metadata": {"name": name, "creationTimestamp": created,
                         "labels": {"release": f"r{release}", "norollback": "true" if norollback else "false"}}}


def test_names_keep_each_cloud_name_inside_its_limit():
    n = deploy.names({"project": "p", "region": "europe-west1"}, deploy.service_name("/x/" + "a" * 80))
    assert len(n["service"]["production"]) <= 30 and set(n["service"]) == {"production"}
    assert 6 <= len(n["serviceAccountId"]) <= 30 and n["serviceAccountId"][0].isalpha()
    assert deploy.names({"project": "p", "region": "r"}, "a")["serviceAccountId"] == "sf-a-run"
    assert deploy.service_name("/repos/My CRM/.cc-worktrees/swarm-1") == "my-crm"
    assert deploy.service_name("/repos/2048", "") == "app"  # a name must start with a letter


def test_a_release_file_names_what_stops_it_from_running_on_cloud_run(tmp_path):
    assert deploy.release_problems({}, str(tmp_path)) == [f"there is no {deploy.RELEASE_FILE}"]
    bad = {"kind": "cli", "health": "health", "database": "sqlite", "env": [{"name": "PORT", "value": "1"}],
           "secrets": [{"name": "DATABASE_URL", "generate": True, "why": ""}], "notDeployable": ""}
    problems = " | ".join(deploy.release_problems(bad, str(tmp_path)))
    for words in ("only a web app or an API", "no Dockerfile", "is not a path", "postgres or none", "env 'PORT'",
                  "secret 'DATABASE_URL'"):
        assert words in problems
    assert deploy.release_problems({"notDeployable": "keeps its data in data.db"}, str(tmp_path)) == ["keeps its data in data.db"]
    (tmp_path / "Dockerfile").write_text("FROM node:22-slim\n")
    good = {"kind": "web", "health": "/health", "database": "none", "env": [], "secrets": [], "notDeployable": ""}
    assert deploy.release_problems(good, str(tmp_path)) == []


def test_the_permission_request_names_exactly_what_a_grant_covers():
    plain = deploy.permission_request(N, {"database": "none", "secrets": []}, public=False)
    assert plain["kind"] == "deploy" and plain["target"] == "cloud-run proj-1/us-central1/crm"
    assert "private" in plain["why"] and "Cloud SQL" not in plain["why"]
    more = deploy.permission_request(N, {"database": "postgres", "secrets": [
        {"name": "STRIPE_KEY", "generate": False, "why": "payments"}, {"name": "SESSION_SECRET", "generate": True, "why": ""}]},
        public=True)
    # Anything new is a new target, so a repository-wide grant of the plain one does not cover it.
    assert more["target"] == "cloud-run proj-1/us-central1/crm +postgres +public +secrets:STRIPE_KEY"
    assert "crm-db" in more["why"] and "about $10 a month" in more["why"] and "STRIPE_KEY" in more["why"]


def _tree(tmp_path, files: dict):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if isinstance(text, str) else json.dumps(text))
    return str(tmp_path)


def test_a_vite_site_is_packaged_by_the_static_recipe_the_same_way_every_time(tmp_path):
    from common import deploy_recipes as rec
    # Blockweald (deploy run 31664f39): a Vite + three.js game whose packaging agent wrote a server of its own.
    work = _tree(tmp_path, {"package.json": {"scripts": {"dev": "vite", "build": "tsc --noEmit && vite build"},
                                             "dependencies": {"three": "1"}, "devDependencies": {"vite": "5"}},
                            "package-lock.json": "{}", ".cc/qa/app.json": {"kind": "web", "start": "bash start.sh",
                                                                           "url": "http://127.0.0.1:{PORT}/"}})
    first, again = rec.choose(work), rec.choose(work)
    assert first["recipe"] == "static" and first == again
    docker = first["files"][rec.DOCKERFILE]
    assert "RUN npm ci" in docker and "nginx-unprivileged" in docker and "/app/dist" in docker
    assert "location = /health" in first["files"][rec.NGINX_CONF] and "try_files $uri $uri/ /index.html" in first["files"][rec.NGINX_CONF]
    rec.write(work, first)
    release = deploy.read_release(work)
    assert release["dockerfile"] == rec.DOCKERFILE and release["health"] == "/health"
    assert deploy.release_problems(release, work) == []


def test_a_node_server_started_by_one_command_gets_the_node_recipe(tmp_path):
    from common import deploy_recipes as rec
    work = _tree(tmp_path, {"package.json": {"scripts": {"start": "node server.js"}, "dependencies": {"express": "4"}},
                            ".cc/qa/app.json": {"kind": "api", "start": "node server.js", "ports": ["API_PORT"],
                                                "url": "http://127.0.0.1:{API_PORT}/healthz"}})
    got = rec.choose(work)
    assert got["recipe"] == "node" and got["release"]["health"] == "/healthz"
    assert 'CMD ["node", "server.js"]' in got["files"][rec.DOCKERFILE] and "ENV API_PORT=8080" in got["files"][rec.DOCKERFILE]


def test_a_build_qa_never_ran_on_is_packaged_from_its_own_start_script(tmp_path):
    from common import deploy_recipes as rec
    work = _tree(tmp_path, {"package.json": {"scripts": {"start": "node index.js"}, "dependencies": {"fastify": "4"}}})
    got = rec.choose(work)
    assert got["recipe"] == "node" and 'CMD ["npm", "start"]' in got["files"][rec.DOCKERFILE]


def test_code_no_recipe_fits_goes_to_the_packaging_agent_and_a_repository_s_own_dockerfile_is_kept(tmp_path):
    from common import deploy_recipes as rec
    crm = _tree(tmp_path / "crm", {"package.json": {"dependencies": {"fastify": "4", "pg": "8"}},
                                   ".cc/qa/app.json": {"kind": "web", "start": "bash start.sh"}})
    assert rec.choose(crm)["recipe"] == "" and "keeps data" in rec.choose(crm)["why"]
    two = _tree(tmp_path / "two", {"package.json": {"dependencies": {"express": "4"}},
                                   ".cc/qa/app.json": {"start": "bash start.sh", "ports": ["A", "B"]}})
    assert rec.choose(two)["recipe"] == ""
    cli = _tree(tmp_path / "cli", {"package.json": {}, ".cc/qa/app.json": {"kind": "cli"}})
    assert "nothing to serve" in rec.choose(cli)["why"]
    own = _tree(tmp_path / "own", {"Dockerfile": "FROM scratch\n", "package.json": {}})
    assert rec.choose(own)["recipe"] == "own" and rec.choose(own)["release"]["dockerfile"] == "Dockerfile"


def test_a_recipe_s_dockerfile_is_built_from_a_build_config_kept_outside_the_tree():
    seen = {}

    def runner(argv):
        path = next(a.split("=", 1)[1] for a in argv if a.startswith("--config="))
        seen["config"], seen["body"] = path, json.load(open(path))
        return 0, "done", ""
    assert cloud_run.Cloud(N, runner=runner).build("/tmp/tree", "abc", ".cc/deploy/Dockerfile")[0] is True
    assert seen["body"]["steps"][0]["args"][:3] == ["build", "-f", ".cc/deploy/Dockerfile"]
    assert not seen["config"].startswith("/tmp/tree") and not os.path.exists(seen["config"])


def test_a_rollback_goes_to_the_release_before_and_never_past_a_destructive_migration():
    revs = [_rev("crm-r1-a", 1), _rev("crm-r2-b", 2), _rev("crm-r3-c", 3)]
    assert deploy.rollback_target(revs, "crm-r3-c") == ("crm-r2-b", "back to r2")
    assert deploy.rollback_target(revs, "crm-r1-a")[0] == ""
    destructive = [_rev("crm-r1-a", 1), _rev("crm-r2-b", 2, norollback=True)]
    target, why = deploy.rollback_target(destructive, "crm-r2-b")
    assert target == "" and "backup" in why
    assert deploy.next_release(revs) == 4 and deploy.next_release([]) == 1


def test_pruning_keeps_the_newest_releases_and_whatever_takes_traffic():
    revs = [_rev(f"crm-r{n}", n) for n in range(1, 9)]
    assert deploy.prune(revs, {"crm-r2"}, keep=5) == ["crm-r3", "crm-r1"]


def test_the_watch_rolls_back_on_two_failed_probes_in_a_row_or_more_errors_than_before():
    assert deploy.watch_verdict([True, False, True, False], 0, 0)[0] is True
    assert deploy.watch_verdict([True, False, False], 0, 0)[0] is False
    assert deploy.watch_verdict([True] * 5, 5, 3)[0] is True   # within a margin of two of the release before
    assert deploy.watch_verdict([True] * 5, 6, 3)[0] is False


def test_a_deploy_that_did_not_go_out_becomes_a_fix_request():
    assert deploy.fix_request({"verdict": "DEPLOYED", "why": "x"}) == ""
    text = deploy.fix_request({"verdict": "NOT_DEPLOYED", "why": "r1 is not healthy before taking traffic: /health answered 500"}, "abcdef123")
    assert text.startswith(deploy.FIX_REQUEST) and "abcdef12" in text and "/health answered 500" in text


def test_gcloud_errors_are_classified_into_waits_questions_and_retries():
    assert cloud_run.classify("ERROR: (gcloud.run.deploy) Reauthentication required.") == "auth"
    assert cloud_run.classify("SERVICE_DISABLED: Cloud Run Admin API has not been used in project 1") == "api"
    assert cloud_run.classify("PERMISSION_DENIED: Permission 'run.services.create' denied") == "denied"
    assert cloud_run.classify("Billing must be enabled for activation of service") == "billing"
    assert cloud_run.classify("violates constraint constraints/iam.allowedPolicyMemberDomains") == "org-policy"
    assert cloud_run.classify("Resource 'x' already exists") == "exists"
    assert cloud_run.classify("connection reset by peer") == "error"
    # Deploy run 31664f39: Cloud Build a minute after the run turned it on, for the project's owner.
    assert cloud_run.classify("PERMISSION_DENIED: Caller does not have required permission to use project p. Grant the "
                              "caller the roles/serviceusage.serviceUsageConsumer role, or a custom role with the "
                              "serviceusage.services.use permission") == "propagating"


def test_only_the_apis_that_are_off_are_turned_on_and_the_step_knows_which():
    fake = FakeGcloud({"services list": (0, "run.googleapis.com\niam.googleapis.com\n", "")})
    assert cloud_run.Cloud(N, runner=fake).enable_apis(["run.googleapis.com", "cloudbuild.googleapis.com"]) == ["cloudbuild.googleapis.com"]
    assert fake.calls[-1][1:4] == ["services", "enable", "cloudbuild.googleapis.com"]
    fake = FakeGcloud({"services list": (0, "run.googleapis.com\n", "")})
    assert cloud_run.Cloud(N, runner=fake).enable_apis(["run.googleapis.com"]) == []
    assert all("enable" not in c for c in fake.calls)


class FakeGcloud:
    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    def __call__(self, argv):
        self.calls.append(argv)
        for words, answer in self.answers.items():
            if words in " ".join(argv):
                return answer
        return 0, "{}", ""


def test_every_command_names_its_project_and_never_reads_gcloud_s_current_one():
    fake = FakeGcloud({"services describe crm": (1, "", "NOT_FOUND: crm")})
    cloud = cloud_run.Cloud(N, runner=fake)
    cloud.deploy("crm", "img@sha256:1", release=1, commit="abc1234def567", run="run12345", env={"A": "x,y"},
                 secrets={"S": "crm-production-s"}, sql=True, public=False, no_traffic=True, destructive=False)
    deploy_call = next(c for c in fake.calls if c[1:3] == ["run", "deploy"])
    assert "--project=proj-1" in deploy_call and "--region=us-central1" in deploy_call
    assert "--no-allow-unauthenticated" in deploy_call and "--set-env-vars=^@@^A=x,y" in deploy_call
    assert "--add-cloudsql-instances=proj-1:us-central1:crm-db" in deploy_call
    # A new service cannot be created without traffic: its first revision takes it.
    assert "--no-traffic" not in deploy_call
    assert any(a.startswith("--labels=") and "release=r1" in a and "norollback=false" in a for a in deploy_call)
    # Cloud Run refuses a traffic tag shorter than three characters (deploy run 31664f39).
    assert "--tag=rel1" in deploy_call and len(deploy.tag(1)) >= 3
    assert all("--project=proj-1" in c for c in fake.calls)


def test_a_job_runs_its_command_without_a_shell():
    fake = FakeGcloud()
    cloud = cloud_run.Cloud(N, runner=fake)
    cloud.run_job("crm-migrate", "img@sha256:1", "npm run migrate -- --to latest", env={}, secrets={}, sql=False)
    job = fake.calls[-1]
    assert "--command=npm" in job and "--args=^@@^run@@migrate@@--@@--to@@latest" in job


def test_a_secret_never_passes_through_a_command_line(monkeypatch):
    seen = []

    def runner(argv):
        seen.append(argv)
        path = next(a.split("=", 1)[1] for a in argv if a.startswith("--data-file="))
        assert open(path).read() == "s3cret"
        return 0, "", ""
    cloud_run.Cloud(N, runner=runner).secret_put("crm-production-x", "s3cret")
    assert not any("s3cret" in a for a in seen[0])
    assert not os.path.exists(next(a.split("=", 1)[1] for a in seen[0] if a.startswith("--data-file=")))


def test_a_failed_image_build_is_a_build_failure_but_a_refusal_is_the_cloud_s(monkeypatch):
    fail = FakeGcloud({"builds submit": (1, "", "Step 4/9 : RUN npm ci\nnpm ERR! missing lockfile")})
    assert cloud_run.Cloud(N, runner=fail).build("/tmp/x", "abc")[0] is False
    denied = FakeGcloud({"builds submit": (1, "", "PERMISSION_DENIED: caller does not have permission")})
    with pytest.raises(cloud_run.CloudError) as e:
        cloud_run.Cloud(N, runner=denied).build("/tmp/x", "abc")
    assert e.value.kind == "denied"


def test_one_deploy_of_a_service_at_a_time_and_an_ended_run_holds_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path))
    status = {"run-a": "RUNNING"}
    monkeypatch.setattr(cloud_run, "_run_status", lambda run: status.get(run, "COMPLETED"))
    assert cloud_run.take_lease(N, "run-a") == ""
    assert cloud_run.take_lease(N, "run-b") == "run-a"
    status["run-a"] = "TERMINATED"
    assert cloud_run.take_lease(N, "run-b") == ""
    cloud_run.drop_lease(N, "run-a")  # not the holder: nothing changes
    assert cloud_run.take_lease(N, "run-c") == ""  # run-b has ended (unknown run: COMPLETED)


def test_the_deploy_workflow_never_waits_for_a_person_and_never_pins_a_version():
    wf = json.load(open(os.path.join(os.path.dirname(__file__), "..", "workflows", "deploy.json")))
    text = json.dumps(wf)
    assert wf["version"] == 1 and '"WAIT"' not in text and "JSON_JQ_TRANSFORM" not in text
    assert '"version"' not in json.dumps([t for t in wf["tasks"] if t.get("type") == "SUB_WORKFLOW"])
    assert wf["failureWorkflow"] == "run_retrospective" and wf["timeoutSeconds"] == 0
    # Deploy is independent of QA: no QA run, no test replay; no agent but the packaging fallback.
    assert '"SUB_WORKFLOW"' not in text and text.count('"coding_agent"') == 1 and '"qa"' not in text
    assert [t["taskReferenceName"] for t in wf["tasks"]][4:9] == ["prepare", "seed_package", "attempts", "release", "settle"]
    for name in ("deploy_prepare", "deploy_build", "deploy_release", "deploy_settle"):
        td = json.load(open(os.path.join(os.path.dirname(__file__), "..", "workflows", "taskdefs", f"{name}.json")))
        assert td["timeoutSeconds"] == 0 and td["retryCount"] >= 40


def test_a_deploy_keeps_the_access_a_person_gave_the_service():
    """Public is a person's choice (the console's Make public): a later deploy neither makes it private again nor
    public on its own; a new service starts private unless the deploy asked for public."""
    existing = FakeGcloud()
    cloud_run.Cloud(N, runner=existing).deploy("crm", "img@sha256:1", release=2, commit="abc1234def567", run="r",
                                                env={}, secrets={}, sql=False, public=False, no_traffic=True, destructive=False)
    call = next(c for c in existing.calls if c[1:3] == ["run", "deploy"])
    assert "--no-allow-unauthenticated" not in call and "--allow-unauthenticated" not in call and "--no-traffic" in call
    asked = FakeGcloud()
    cloud_run.Cloud(N, runner=asked).deploy("crm", "img@sha256:1", release=2, commit="abc1234def567", run="r",
                                            env={}, secrets={}, sql=False, public=True, no_traffic=True, destructive=False)
    assert "--allow-unauthenticated" in next(c for c in asked.calls if c[1:3] == ["run", "deploy"])


def test_a_service_is_public_when_anyone_may_invoke_it():
    policy = {"bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]}
    assert cloud_run.Cloud(N, runner=FakeGcloud({"get-iam-policy": (0, json.dumps(policy), "")})).is_public("crm") is True
    assert cloud_run.Cloud(N, runner=FakeGcloud({"get-iam-policy": (0, "{}", "")})).is_public("crm") is False
    fake = FakeGcloud()
    cloud_run.Cloud(N, runner=fake).set_public("crm", True)
    assert fake.calls[-1][1:4] == ["run", "services", "add-iam-policy-binding"] and "--member=allUsers" in fake.calls[-1]


def test_a_first_release_settles_at_once_and_a_later_one_is_watched(monkeypatch, tmp_path):
    """A watch can only roll back to the release before: deploy runs 70e0ccff and c3044bb1 watched a first release for
    ten minutes with nothing to go back to."""
    import time as _time
    from conductor.client.http.models.task import Task
    from swarm import deploy as steps
    watched = []

    class Cloud:
        def __init__(self, n):
            self.n = n

        def describe(self, s):
            return {"status": {"url": "https://x.run.app", "traffic": [{"revisionName": "crm-r1", "percent": 100}]}}

        def switch(self, s, r):
            pass

        def revisions(self, s):
            return []

        def images(self):
            return []

        def stop_proxy(self, *a):
            pass
    monkeypatch.setattr(steps.cloud_run, "Cloud", Cloud)
    monkeypatch.setattr(steps, "_watch", lambda *a, **k: (watched.append(a[5]) or (True, "watched")))
    monkeypatch.setattr(steps.cloud_run, "drop_lease", lambda *a: None)
    monkeypatch.setattr(steps, "_step", lambda *a, **k: None)

    def settle(previous, created):
        t = Task(task_id="t", workflow_instance_id="w", task_def_name="deploy_settle", input_data={
            "runId": "", "workdir": "", "names": N, "promote": {"promoted": True, "revision": "crm-r2", "previous": previous,
                                                                  "created": created, "release": 2}, "watchMinutes": 3})
        return steps.deploy_settle(t).output_data
    started = _time.time()
    first = settle("", True)
    assert first["verdict"] == "DEPLOYED" and "no watch" in first["watch"] and watched == [] and _time.time() - started < 5
    later = settle("crm-r1", False)
    assert later["verdict"] == "DEPLOYED" and watched == [3.0]


def test_a_proxy_kept_for_the_console_is_not_a_child_of_the_worker_that_started_it(tmp_path):
    """Two proxies started as children of pollers (09:15, 10:15) kept two worker generations draining all day
    (2026-11-22): a long-lived helper must belong to no generation."""
    import signal
    import subprocess
    import time

    log = tmp_path / "proxy.log"
    from common import check_execution
    pid = check_execution.start_detached(["sleep", "30"], str(log))
    try:
        assert cloud_run._alive(pid)
        parent = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        assert parent and int(parent) != os.getpid()
        assert os.getpgid(pid) != os.getpgid(0)  # its own session: stopping it never reaches the worker
    finally:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    for _ in range(50):
        if not cloud_run._alive(pid):
            break
        time.sleep(0.1)
    assert not cloud_run._alive(pid)
