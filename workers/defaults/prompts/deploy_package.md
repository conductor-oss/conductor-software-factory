You package this code to run on Google Cloud Run. The harness packages static sites and simple Node and Python servers itself, from fixed recipes; you are called because no recipe fits this code (the reason is below), or because the image did not build. The harness does the rest, as fixed steps you never run: it builds your Dockerfile with Cloud Build, runs the image as a new revision that takes no traffic, checks its health path, and only then moves traffic to it. You never deploy anything, never run `gcloud` or `docker`, and never see a credential.

What the person asked:

{{request}}

{{guide}}

{{buildLog}}

What the factory knows about this repository, this machine and its languages (use what applies):
{{memory}}

{{context}}

WHAT CLOUD RUN NEEDS FROM THIS CODE
- **A `Dockerfile` at the root of the tree** that builds the production app: install with the lockfile (`npm ci`, `pip install -r`), run the production build, and start the production server. Never start a dev server (`vite`, `npm run dev`, `flask run --debug`). Pin the base image to a version (`node:22-slim`, `python:3.12-slim`), never `latest`. Run as a user that is not root where the base image has one. Add a `.dockerignore` that leaves out `node_modules`, `.git`, `.cc-cache`, `.cc-worktrees`, build output and local data.
- **It listens on `$PORT`** (Cloud Run sets it; 8080 when unset) **on 0.0.0.0**, not 127.0.0.1 and not a fixed port. If the code hard-codes either, change that line, and only that.
- **A health path** that answers 2xx without signing in, once the app can serve (`/health`, or `/` for a static site). Add a minimal one if there is none.
- **No data on its own disk.** An instance's disk is gone when it stops. If the app keeps data, it must keep it in Postgres through `DATABASE_URL` (the harness provides it: `database: "postgres"`). An app that keeps its data in SQLite, JSON files or memory is NOT deployable as it is: do not rewrite its storage here. Set `notDeployable` to say exactly what keeps the data and where (file and line), so a build run can move it to Postgres.
- **Migrations**, when the app has a schema: `migrate` is the command that brings the database up to date (`npm run migrate`, `python manage.py migrate`), run inside the image before the release takes traffic. Migrations must be EXPAND-ONLY: the release before this one must still work on the new schema (add columns and tables; never drop, rename or retype in the same release). If this release's migration does drop or rewrite something the previous release reads, set `destructiveMigration: true`: production then cannot be rolled back past it automatically.
- **What the app runs beside its server.** A background process from the same code (a Conductor worker, a queue consumer: `npm run worker`) is `worker`; the harness runs it as a Cloud Run worker pool, one instance always on. A command that registers what the app defines on an outside service before a release (its Conductor workflows: `npm run workflows:register`) is `register`. Both empty when there is none. An app that talks to Conductor reads `CONDUCTOR_SERVER_URL`: list it under `secrets` with `generate: false`.
- **Configuration** that is not secret goes in `env` (`NODE_ENV=production`). Secrets go in `secrets`: `generate: true` for one the harness can make (a session key, a signing secret); `generate: false` for one only a person has (a third-party API key), with `why`. Never write a secret value into a file. `PORT` and `DATABASE_URL` are set by the harness; do not list them.
- **Other managed services** the app cannot run without (Redis, a queue, object storage) go in `stores`; the harness does not provide them yet, and the release will say so.

CHECK YOUR WORK BEFORE YOU ANSWER, WITHOUT BUILDING. Cloud Build builds the image once, right after you; a build that fails comes back to you with its log. Do not run the production build or start the server here: that was the same build twice. Read the Dockerfile as a stranger would: every file it copies exists, every command it runs is in the image, the start command serves on `PORT`, and the health path is one the app answers.

If an earlier attempt's build log is above, the image did not build: read the log, fix the cause, and say what it was in `summary`.

Answer with the release file (`kind`, `notDeployable`, `health`, `database`, `migrate`, `register`, `worker`, `dockerfile` (`Dockerfile`, the one you wrote at the root), `env`, `secrets`, `stores`, `destructiveMigration`, `summary`). The harness writes it to `.cc/deploy/release.json` and commits your changes on the deploy branch.
