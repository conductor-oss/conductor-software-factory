# Deploy: a finished build, on Google Cloud Run

`deploy` puts a finished build on Google Cloud Run, in your own Google Cloud project, as a container image. It is
its own action, independent of QA: any finished build can be deployed, tested or not.

A deploy is a well-defined sequence, and it runs as one:
1. package the code by recipe;
2. build the image;
3. run it as a new revision that takes no traffic;
4. check its health;
5. switch all traffic to it;
6. watch it, and roll back if it does not hold.

The same code gets the same Dockerfile and the same checks every time. An agent runs only when no packaging recipe
fits the code.

Only web apps and APIs are deployed. A command-line tool, a library or a phone app has no deploy, and the run
says so.

## Starting a deploy

- **Console:** on any finished build (or QA run), **Deploy** opens the deploy form with that run's branch. The
  deploy then shows in the run's chain.
- **API:** `POST /api/launch` with
  `{"workflow": "deploy", "continueFrom": "<run>", "values": {"repoPath": "<its repository>"}}`,
  or start the `deploy` workflow with a `repoPath`. The inputs are in
  [workflow-inputs.md](workflow-inputs.md#deploy).

**Settings** (in `.env`, read by the console when it starts):

| Setting | Meaning |
|---|---|
| `DEPLOY_GCP_PROJECT` | The Google Cloud project. Every command names it; gcloud's own current project is never used. |
| `DEPLOY_GCP_REGION` | The region, for example `us-west1`. |
| `DEPLOY_AR_REPO` | The Artifact Registry repository for images (default `software-factory`). |
| `DEPLOY_WATCH_MINUTES` | How long a release is watched after the switch (default 3). A first release is not watched. |

The run carries the project and region it was started with. The workers need no restart for these settings; the
console does.

**This machine needs:**
- `gcloud`, logged in as an account that may create these things in the project;
- gcloud's `cloud-run-proxy` component. The first deploy asks an approver to install it with
  `gcloud components install cloud-run-proxy`.

No local Docker is needed: images are built by Cloud Build.

## What a deploy does

1. **Package, by recipe.** The harness picks a recipe from the tree, and from how the app runs when a QA run has
   described that (`.cc/qa/app.json`):

   | Recipe | When | Image |
   |---|---|---|
   | `own` | The repository has a `Dockerfile` | Built as it is. |
   | `static` | A Vite site: a `build` script, Vite, no server framework | `npm ci` and `npm run build` on `node:22-slim`. The output is served by `nginxinc/nginx-unprivileged:1.27-alpine`, with a `/health` path, unknown paths sent to the app (a single-page app), and long-lived caching for `/assets/`. |
   | `node` | A Node server (Express, Fastify, Koa, Hono, …) started by one command on one port | `npm ci`, then `npm run build` if there is one. The start command (or `npm start`) is the image's command, the port variable is set to 8080, and it runs as `node`. |
   | `python` | A `requirements.txt` and one start command on one port | `pip install -r requirements.txt` on `python:3.12-slim`, then the start command, run as `nobody`. |

   - The recipe writes `.cc/deploy/Dockerfile` (and `nginx.conf`) and `.cc/deploy/release.json`. It never touches the
     app's own files.
   - Code no recipe fits goes to the packaging agent (prompt `deploy_package`, at most `ceilingUsd`): a server started
     by a shell script, more than one process, or an app that keeps data (the agent decides Postgres, migrations and
     secrets).
   - An app that keeps its data on its own disk (SQLite, JSON files) is not deployed. The release says where the
     data is kept, and the console offers a build run that moves it to Postgres.
2. **Approve once.** Before anything is created, an approver is asked (a permission request of kind `deploy`).
   - The request names:
     - the project, region and service;
     - private or public;
     - the image repository and the service account;
     - the Cloud SQL instance, if any;
     - the APIs to enable;
     - the secrets a person must provide;
     - a monthly cost estimate.
   - A grant "for this repository" covers later releases. A release that needs something new (a database, public
     access, another secret) asks again.
3. **Build.**
   - The harness sets up what the grant covers, once, and turns on only the APIs that are off.
   - It builds the image with Cloud Build, tagged with the commit. An image already built for that commit is reused.
   - A build that fails goes to the packaging agent with the build log, up to three times.
4. **Release, without traffic.**
   - When the app keeps data, the database is backed up and the migration runs first.
   - The image becomes a revision tagged `rel<n>` that takes no traffic. It must answer its health path, and its
     front page must not be a server error.
   - A new service cannot be created without traffic, so its first revision takes traffic at once.
5. **Switch and watch.**
   - All traffic moves to the new revision.
   - When there is a release before it to go back to, the harness watches the new one for `watchMinutes` (default 3):
     it probes the health path every 15 seconds and counts server errors, compared with what the release before had
     over the same time. The release is rolled back when two probes in a row fail, or when it has more server errors
     than the release before plus two.
   - A first release is not watched. It passed its check before taking traffic, and there is nothing to roll back to,
     so the run settles at once.
6. **Settle.**
   - The last 5 revisions and images are kept, plus whatever takes traffic; older ones are deleted.
   - The harness writes `.cc/deploy/report.md` and hands back the branch `deploy/<name>-<run>`.
   - The run ends with a retrospective.

**How it ends:**

| Verdict | Meaning |
|---|---|
| `DEPLOYED` | The release is live. |
| `ROLLED_BACK` | The watch failed; the release before is back. |
| `DEPLOYED_UNHEALTHY` | A first release that failed its check: a new service takes its first revision's traffic at once, so there is nothing earlier to go back to. |
| `NOT_DEPLOYED` | It did not go out; the reason is given. |

A deploy that did not go out offers **Fix what stopped it**: a build run whose request is that reason.

## Rules it keeps

- **Deterministic.** Recipes, fixed `gcloud` commands, and fixed rules for the health check, the watch and rollback.
  The one judgment call, packaging code no recipe fits, is the agent's, and only then.
- **Independent of QA.** A deploy runs no test team and replays no tests. Whether a build is ready is decided before
  Deploy is pressed.
- **The harness deploys.** Only the harness's own steps run `gcloud`, as the operator's account.
  - No agent ever sees a credential.
  - Secrets live in Secret Manager: generated ones are made by the harness, the rest are put there by a person.
  - A secret never goes on a command line or into a file in the tree. The exception is the Cloud SQL user's
    password, which `gcloud sql users` takes only as a flag.
- **Never down.**
  - The live release keeps serving until the new one has answered its check as a tagged revision and taken the
    switch.
  - A rollback is a traffic switch, so it is immediate.
- **Never lost.**
  - The app's data lives in Cloud SQL, never on an instance's disk.
  - A backup is taken before every migration.
  - Migrations must be expand-only. A release that declares a destructive one cannot be rolled back past,
    automatically or from the console; the backup is the way back.
- **Private by default; public by choice.**
  - A new service is deployed `--no-allow-unauthenticated`: its address answers 403 to a request without a Google
    identity. The harness's checks and the console's **Open** reach it through `gcloud run services proxy` on this
    machine, which adds the operator's identity.
  - **Make public** on a deploy's page (or `public: true` on a deploy, asked for separately) lets anyone with the
    address open it; **Open** then goes straight to the `run.app` address. **Make private** takes that back. A later
    deploy keeps the access the service has.
- **A small bill.**
  - 0 to 2 instances, 1 CPU, 512 MiB.
  - A Cloud SQL instance (`db-f1-micro`, about $10 a month) is the only cost while idle, when there is one.
  - The estimate is list price; the harness does not read your bill.
- **Never FAILED** (rule #1).
  - An expired gcloud login waits for the operator to sign in again (`gcloud auth login`), looking every 5 minutes.
  - An API this run just turned on refuses calls for a few minutes. That is waited out (every 60 seconds, for up to
    15 minutes), not asked.
  - Any other refusal from Google Cloud goes to an approver in gcloud's own words: a disabled API, billing, a missing
    permission, a quota, an organisation policy. The step runs again once it is granted.
  - Anything else is retried by Conductor.
- **One deploy of a service at a time.** A second deploy of the same service waits its turn. A run that was stopped
  holds nothing.

## The console

Deploy is its own area of the console, beside Build, QA and Product (`#/deploy`):
- **The home** lists every service the factory has deployed: where it is, what is live on it (release and revision),
  whether a deploy is running, whether it was torn down, and its last deploy. **Open** opens a live service;
  **Manage** goes to the deploy that put it live.
- **The rail** lists the deploys, each with how it ended ("live, r1", "rolled back", "not deployed").
- **New deploy** starts one from a folder. A finished build's page has **Deploy** too.

A deploy run's page (`#/deploy/run/<id>`) opens on its **Deploy** tab (each step it took, its image and its report)
and shows:
- the service and where it is;
- the recipe that packaged it;
- each step the deploy took;
- how it ended and why.

| Button | What it does |
|---|---|
| **Open** | Opens the service in your browser: its own address when it is public, the local proxy when it is private. |
| **Make public** / **Make private** | Two clicks. Changes who may call the service; nothing is redeployed. Shown with Releases. |
| **Releases** | Reads Cloud Run now: every kept revision, its release and commit, and which one takes the traffic. |
| **Roll back to …** | Two clicks. Moves all traffic to the release before. It is refused while a deploy of the service runs. |
| **Tear down** | Deletes the service and its migration job. Type the service's name to confirm. The database is deleted only if you also type its instance's name. Images, secrets and the service account are kept. |

API:
- `GET /api/deploy/releases?run=<id>`
- `POST /api/deploy/open {run}`
- `POST /api/deploy/rollback {run, to}`
- `POST /api/deploy/access {run, public}`
- `POST /api/deploy/teardown {run, confirm, deleteDatabase, confirmDatabase}`

## Not built yet

- Targets other than Cloud Run.
- Custom domains.
- Managed services other than Postgres (Redis, queues, object storage). A release that needs one stops with that
  reason.
- Gradual traffic splits: a private service has no traffic to split.
- Reading the actual bill.

## Where it lives

| File | What it holds |
|---|---|
| `workers/workflows/deploy.json` | the workflow |
| `workers/common/deploy_recipes.py` | the packaging recipes |
| `workers/common/deploy.py` | the rules: names, the release file, the permission request, rollback, pruning, the watch |
| `workers/common/cloud_run.py` | the fixed `gcloud` commands, error classification, the proxy, the per-service lease |
| `workers/swarm/deploy.py` | the harness steps: prepare, build, release, settle |
| `workers/defaults/prompts/deploy_package.md` | the packaging agent's prompt, for code no recipe fits |

## Built once per code tree, run the way the template says

- **The image is keyed by the code tree** without `.cc` (`common/git.py` `code_tree`). A deploy's packaging and report
  commits, and QA's, do not change it, so an unchanged tree is never built or pushed again. Keyed by commit, every
  deploy run rebuilt.
- **The template says how the app runs.** A template's `deploy` section (`health`, `database`, `migrate`, `register`,
  `worker`, `secrets`) is what the `own` recipe releases with: `webapp-nextjs` gets Postgres, `npm run migrate`,
  `/healthz`, its workflows registered and its worker running. A repository with its own Dockerfile that keeps data and
  has no such section goes to the packaging agent, never out without its database.
- **The app's Conductor side.** An app built on Conductor reads `CONDUCTOR_SERVER_URL`, a secret you provide in Secret
  Manager (the release waits for it and the approval request names it). `register` (`npm run workflows:register`) runs
  as a Cloud Run job from the release image after the migration, before the release takes traffic. `worker`
  (`npm run worker`) runs as a Cloud Run worker pool (`<service>-worker`, one instance always on, about $49 a month at
  list price for 1 vCPU and 512 MiB), moved to a release only once production keeps it, so a rolled-back release leaves
  the worker on the code production still runs. Teardown deletes the pool and the job. The recipe once read the
  template's health, database and migration but not its worker, and copied its secrets as bare names no step read.
- **Asked once per service.** A deploy grant stands for the repository, so later deploys of the same service do not ask
  again.
- **One build.** The packaging agent no longer builds locally before Cloud Build; a failed build comes back to it with
  its log.
- **Not built yet:** deploying the template's `worker` (the Conductor workers its workflows need). The release records
  it, and Cloud Run deploys only the web service.

