# Worker machines

One Conductor server runs every workflow. The workers that do the tasks can run on any number of machines, and the
console can run on a machine of its own. This page says how runs find their machine, what each setting does, and how
to set up the boards so every machine reads the same ones.

## Why a run is pinned to one machine

A run's tasks share a disk. Setup clones the repository into a folder on the machine that ran it; every later task
(the agents' sessions, the measurements, the merges) works in that folder and its worktrees. If the next task went to
another machine, that machine would not have the folder.

So each run is pinned to one worker machine. Its machine is a Conductor **task domain**: the run is started with
`taskToDomain {"*": "<domain>"}`, its tasks wait in that domain's queues, and only the workers polling that domain take
them. The server carries the domain into everything the run starts: sub-workflows (each `swarm_item`), retries and
the failure workflow. A run started from another run (a follow-up, a start over, a pull request, a continuation after
a payload limit, a retrospective) stays on the earlier run's machine.

"Domain" here means a Conductor task domain. It has nothing to do with the product domains of `common/product.py`.

## Settings

Set these in `~/.csf/.env` on each machine (`.env.example` lists them):

| Setting | Default | What it does |
| --- | --- | --- |
| `WORKER_DOMAIN` | the machine's name | The name of this machine's worker, chosen by its owner (lower-case letters, digits and `-`; other characters become `-`). Unset, it is the machine's own name (`LocalHostName` on macOS, else the host name). |
| `WORKER_DOMAINS` | `on` | Controls this process only. |
| `WORKER_DRAIN_SHARED` | `off` | Legacy opt-in for a mixed fleet via `make workers`. |
| `FACTORY_STORAGE` | `sqlite` unless a PostgreSQL DSN is configured | Use `postgres` across machines or `files` for offline evaluation. |
| `CSF_HOME` | `~/.csf` | Absolute path shared by local workers and console. Holds `factory.sqlite3`. |
| `FACTORY_PG_DSN` | unset | Shared factory database, including boards. `SWARM_BLACKBOARD_PG_DSN` is a legacy alias. |
| `SWARM_LEARNINGS_PG_DSN` | the run board's store | Optional separate database for learnings. |

Run `./start_workers.sh` in the foreground on the developer's machine. Set `CONDUCTOR_SERVER_URL` to the API base; for an authenticated server supply both `CONDUCTOR_AUTH_KEY` and `CONDUCTOR_AUTH_SECRET` in the environment or `.env`. The launcher installs missing worker dependencies using `uv` on first setup. It does not start a server or register workflows. A hostname domain should identify only one machine.

### Draining the shared queue, only while it has work

The fleet runs one poller process, with one long-poll connection to the server, per task type and queue. Polling the
shared queue as well doubles that: 107 pollers instead of 54 on this repository's fleet. Four fleets on one host held
286 connections, and the server's `/health` took 1.5 s. So a fleet in its domain polls the shared queue
only while it has work: a run of this repository's workflows with no domain is running or paused, or a task of one
of the fleet's task types waits there. It asks Conductor when it starts. If Conductor does not answer, it polls the
shared queue anyway, so a run is never left waiting on the question. The fleet asks again every minute, beside its
check for changed source. When the answer changes, it hands over to a new generation that polls what is needed, the
same way a change of source is picked up.

### When a command starts but produces no output

In one checkout, the worker and a check put the same `.cc-cache/bin` on `PATH` through
`/var` and `/private/var`. The `pnpm` launcher kept executing itself before the application started.
Even `pnpm --version` reproduced the loop. To diagnose this in a checkout, use the check's working
directory and `PATH`, inspect `type -a pnpm`, and compare the listed executables with `ls -Li`.

The test runners and Docker now share executable lookup in `workers/common/tool_shims.py`.
They skip aliases of the running file and copies of the factory launchers from other trees, then use
the first remaining executable. A missing tool exits with code 127. The worker replaces each generated
launcher atomically so parallel sessions always see a complete file.

### Private dependency repositories

A build uses the profile of the OS account running the selected worker. On a personal worker such as `workstation`, configure Gradle and Maven as you would when building from that account's terminal.

- **Gradle** reads `gradle.properties` and initialization scripts from `$GRADLE_USER_HOME` (default `~/.gradle`). For a GitHub Packages build using `project.findProperty("gpr.user")` and `project.findProperty("gpr.key")`, those exact property names belong in that file. The factory links this configuration into a private Gradle home under `~/.csf/cache/gradle-homes/`. Downloaded dependencies and build caches stay in the run's `.cc-cache/gradle/`.
  Sandboxed Gradle test tasks load the Byte Buddy agent already on their test classpath at JVM startup when its manifest supports it. This avoids a denied dynamic attach on macOS. An explicit Mockito or Byte Buddy agent takes precedence. The hook lives in a separate Gradle home and leaves the project and native measurement profile unchanged.
- **Maven** reads the account's `~/.m2/settings.xml`, including server credentials and mirrors. Match the server ID to the repository ID in the POM. If the settings reference environment variables, such as `${env.GITHUB_TOKEN}`, set them in the worker's launch environment. The per-run local repository is `.cc-cache/m2/`.
- Workers using shared queues use per-run JVM tool homes.


## Choosing the machine for a new run

Each person sets **My worker** once, in **Settings → User settings**. A new run goes:

1. to the machine of the run it continues, for a follow-up, a fix, the next step of a roadmap, a start over or a pull request;
2. else to the worker picked on the launch form;
3. else to the person's own worker, while it is online;
4. else to the only worker online.

The launch form preselects the local machine when its worker is online. Save **My worker** to choose another machine or use the `?worker=` link from its launcher.

A custom worker policy can be installed by setting `FACTORY_WORKER_POLICY` to a trusted, importable Python module exposing a `policy` object implementing `common.worker_policy.WorkerPolicy`. Use the same policy on console and worker hosts. In files mode, `FACTORY_PROFILE_SUFFIX` names the local identity database suffix beside the actors file. It defaults to `.people.db`.

With several workers online and none of these, the form asks the person to pick one. With none online it says so,
and nothing is started.

A worker is **online** when it polled in the last 30 seconds. The console reads this from Conductor's poll data for
the `console_op` task (`GET /tasks/queue/polldata?taskType=console_op`), which every worker polls. This is a display
window, not a deadline: a run whose machine is offline is not stopped. Its tasks wait in that machine's queue, the
console shows "waiting for <worker> to come online", and the run carries on when the machine polls again.

### Sizing the central server

Each poller can hold one request thread while its queue is empty. For a loopback server it polls for up to 200 ms and backs off to a one-second pause between empty polls. For a remote server the defaults are a five-second poll and a 500 ms pause. Set `CONDUCTOR_POLL_TIMEOUT_MS` and `CONDUCTOR_POLL_INTERVAL_MS` to override these polling settings. The server
keeps a request thread for each while it waits. A fleet of this repository holds 54 of them, 107 while it drains the
shared queue. The OSS server runs on Tomcat with Spring Boot's default of 200 request threads
(`server.tomcat.threads.max`). Past that, requests queue behind the long-polls. With 286 connections from four fleets
on this host, `/health` took 1.5 s and every console read through a worker took about 4 s. With one fleet (107
connections), `/health` took 0.4 ms. Set `server.tomcat.threads.max` above 54 for each worker machine plus
the drains in progress, with room for the console and the UI. Alternatively, split a machine's modules across fewer
pollers with `WORKER_MODULES`.

## Recovery and retrospectives

Every fleet runs the same recovery loop: it resumes runs that failed for a reason that is not the code's (a payload
limit, a worker that was killed). Each fleet acts only on its own domain's runs, and on runs with no domain only while
it drains the shared queue. Retrospectives catch-up works the same way. A pinned run is only ever recovered by its own
machine. A run with no domain is seen by every draining fleet: Conductor accepts only the first retry of a failed run
(the second finds it running), and a continuation needs the run's repository, which only the machine that ran it has.

## Resuming an interrupted task

Conductor keeps the workflow and its completed steps. A running coding session also
records its provider session ID in task heartbeats. On redelivery the worker checks the
task, worktree, role, provider, model and endpoint before asking the provider to resume.
The transcript must still be available. A new assignment starts with its own context.
Stateless API requests have no conversation to resume.

On the board, a queued retry waits for its next assignment. A budget or permission
request has its own waiting label. If a retry adds no evidence, the architect reviews
the outstanding work at the end of the round. Queued time does not count as agent time.

Each managed command, replay adapter and coding session holds a local lock under
`$CSF_HOME/cache/launches`. If the worker dies, a separate process waiting on that
lock removes descendants that still carry the launch ID. It has no task queue or
Conductor connection. Startup and periodic sweeps collect abandoned records if
both processes died. A draining worker keeps its lock while it finishes.

The Docker wrapper labels disposable `docker run --rm` containers so cleanup can
identify them even after the CLI exits. It checks the label and auto-removal setting
before deleting a container. Shared QA services have their own shutdown path.
Tools that clear the launch ID or bypass the Docker wrapper fall outside this
cleanup mechanism.

## The console on its own machine

The console's run list, boards and spend come from Conductor and the boards. The Files tab, diffs, branches, merges,
pull requests, follow-up checkouts and the launch form's folder checks need the run's repository, which is on the run's
worker.

The console sends each of those to the run's worker as a `console_op` run in that worker's domain
(`workers/swarm/console_ops.py`). The worker runs the console's own function for it, from `console/app.py` (`OPS`),
and returns the answer. There is one implementation, used on both sides. Only the operations in that table are
accepted, and each takes a run id or a folder, never a command. While the console waits it asks Conductor every 100 ms.
Reads are kept for 5 seconds, so a run page that refreshes every few seconds does not start a stream of runs. A change
(a merge, a pull request) clears what was kept for that worker.

When the run's worker is offline, the console answers at once ("The worker beta is offline…") and starts nothing.
When the console is on the run's own machine (its `WORKER_DOMAIN` is the run's domain), it calls the functions
directly, as it always has. **Open** (open a file in a local app) is shown only there.

## Factory home

The console and workers on one machine should use the same home. The default is `~/.csf`.
Export `CSF_HOME` in the calling shell or service before launching. An exported
`CONDUCTOR_HARNESS_HOME` remains a legacy alias when `CSF_HOME` is unset.
Use an absolute path owned by the service account with mode `0700`.

| Path under the home | Contents |
| --- | --- |
| `.env` | Optional trusted shell settings. Use mode `0600` and keep secrets out of Git. |
| `factory.sqlite3` | SQLite database, including the run boards and model policy |
| `logs/` | Rolling worker logs |
| `state/` | File-backed state, including the offline board |
| `skills/`, `memo/`, `deploy/` | Installed skills, local memory and deployment data |
| `cache/` | Rebuildable tools, browsers, device services and QA files |

**Upgrade while workers and consoles are stopped.** On the first default launch from your
existing checkout, the launcher copies missing files from the checkout's `.env` and
`workers/state/`, the former `~/.conductor-harness/` data directories and local actor registry.
It takes a SQLite backup including committed WAL data. It skips symlinks, leaves source files
intact and records completion in `.migrated-v1`. Review the new `.env` for old absolute paths.
Future launches read the home copy. A separate custom home starts independently.
Rebuildable caches are created on demand. Provider credentials, the Conductor CLI and
project-specific files stay in their own locations.

## Shared Postgres

On one machine, SQLite keeps boards, artifacts, learnings, identities, API key digests, model settings,
usage and A2A turns in `$CSF_HOME/factory.sqlite3`. Keep that directory on local disk.

For multiple machines, set `FACTORY_PG_DSN` to the same PostgreSQL database everywhere.
An explicit `FACTORY_STORAGE` takes precedence. With `FACTORY_STORAGE=postgres` and no DSN,
`./run.sh` uses `postgresql://localhost/software_factory`. Start PostgreSQL and install
`psql` and `createdb` first. The launcher creates the database if missing, which requires
`CREATEDB` on that first start. Connection errors stop startup.

To copy existing SQLite boards, stop writes and run these commands before switching.
For old file boards, prefix each command with `FACTORY_STORAGE=files`. The commands copy
board data only. They leave accounts, API keys, usage, settings and turn history in the source store.

```sh
make board-postgres DSN=postgresql://db.example/software_factory      # every run's board, including artifacts and budgets
make learnings-postgres DSN=postgresql://db.example/software_factory  # the learnings, and their `learnings` view
```

Both copies are exact and re-runnable: a key already in the database is left as it is. Then set
`FACTORY_STORAGE=postgres` and `FACTORY_PG_DSN` on every machine and restart the fleets and the console (they
read `.env` when they start). Do this when no run is in flight.

The boards also hold what used to be files on the console's machine: standing permission grants (kind `grant`, under
the run `_standing_grants`) and each person's own worker (kind `preference`, under `_console_people`). A grant made on
the console reaches the workers on every machine. Grants still kept in the old files are read as a fallback.

## Running two machines on one host

Each fleet takes a lock so that one host runs one fleet. The lock is per domain, so two fleets with different
`WORKER_DOMAIN`s can run side by side on one host, which is how the setup above is tested:

```sh
WORKER_DOMAIN=alpha make workers
WORKER_DOMAIN=beta  make workers
```
