# QA: a test team for code that already exists

`qa` is its own workflow, beside `swarm_coder`. Point it at code and it tests it and reports. It never changes the
code under test and starts no fix run; a build run never starts it, and it never starts a build run.

It runs six suites: functional tests against the stated behaviour, browser, visual, accessibility, failure
scenarios (chaos) and performance.

## Starting a run


Browser tests should assert inside `qa.withPage`. When an assertion fails, the kit captures the viewport before closing the browser. Open **Report → Evidence** in the console or **Activity → Failed browser tests** on a completed public QA run (in a hosted project, its journal). Public screenshots can be seen by anyone: use test accounts and synthetic data. A browser that never opened or has already crashed cannot supply a screenshot.

- **Console:** the QA area (the Build | QA switch at the top of the rail), "New QA run". A finished build
  run's result card has "Run QA", which opens the same form with that run picked.
- **Command line with shared workers:** `make qa REPO=/path/to/code`, or `make qa LINK=owner/name#34`.
- **API:** start the `qa` workflow; the inputs are in [workflow-inputs.md](workflow-inputs.md#qa).

What you choose:

| Choice | Input | Meaning |
|---|---|---|
| What to test | `repoPath` or `link` | a folder, or a GitHub repository, branch or pull request |
| Where | `targetUrl` | empty: QA starts the app from the code. A URL: QA tests that deployed environment |
| What to run | `suites` | `auto` (the QA lead decides, without chaos), `auto,chaos` (with it), or a list of `functional, browser, visual, a11y, chaos, performance` |
| How deep | `maxRounds` | `1` is a quick pass; the default is 3 |
| Focus | `description` | what worries you |
| Baselines | `baselines` | `compare`, or `update` to accept the current look and speed |
| Spend | `ceilingUsd` | the ceiling for the whole run (75 unless you say otherwise) |

## How it works

The [QA evidence contract](QA_EVIDENCE.md) defines the execution and reporting
rules, with executable TLA+ models and a read-only audit of past passes.

A QA run is a swarm run with different jobs. It uses the swarm's intake, clone, board, item workflow, model
ladder, spend caps, steering and permission requests unchanged.

1. **The lead maps the risks.** With the code in front of it, the QA lead writes down how to prepare and
   start the app, what the code is required to do and where that is stated, and the **risk map**: where bugs
   hide in this code (state shared by requests, operations that are only right in one order, error paths,
   two writes with a failure between them, sizes at a limit, things remembered that go stale, resources not
   released).
2. **Charters name their checks.** Each planned charter lists the local IDs of its required tests in
   `requiredChecks`. The harness assigns uncovered suites and high risks. The prepared application,
   executable paths and test runner are available before work starts. When the Claude client rejects
   a QA plan or evaluation with fields encoded inside another field, the worker decodes that submission
   and checks it against the full task schema. Missing or invalid data still requires a correction.
3. **Testers work in parallel.** Each submits an executable check of a real behavior. The worker
   records the outcome, script version and artifacts with an attempt ID. A second caller requesting
   that same attempt gets the first result. An interrupted attempt with uncertain execution stays
   unresolved. Performance samples and confirmations have separate identities.
4. **The harness collects results.** It schedules missing tests through Conductor. Listing a test in
   `tests.json` cannot trigger a competing check. The registry supplies previous tests. A restored
   manifest cannot silently add its old entries to a new charter.
5. **The lead reviews the evidence together.** One decision covers the round's measurements, including
   missing results. Required specialist reviews still run separately. Each confirmed defect requires
   independent supporting text and a ruling on the exact measured ID. Suspected defects without that
   support remain disputed. A settled finding creates no new investigation. If the lead is still
   investigating, tests grouped under one confirmed defect can generate at most one related charter.
   Missing required checks go back to their owner when a round remains.
6. **The report records both findings and gaps.** The lead can plan follow-up work within the run
   policy. Each round commits its report. Only complete, consistent reports can supply learning candidates.

## What is tested: a commit

QA tests the commit it starts from: the repository's current commit, or the branch or pull request a link
names. Uncommitted changes in the folder are not tested, and the report says how many files that is. A
folder that was never committed is tested as it is: its files become the first commit of the QA branch.

## Spend

All charters, testers and challengers draw on the same run total. Every planned charter
enters the graph. When the total is spent, the factory asks for funds before continuing
paid work. An increase applies immediately to every session.

The report lists the run's total spend. Compare the same workload, model and resources when
checking speed or cost. The [acceptance criteria](QA_EVIDENCE.md#performance-release-gate)
describe the evidence required for a release comparison.

## Time

- The harness now runs tests several at a time (half the cores, at most six), each in its own copy; load
  and soak tests still run alone, one after another, so that they measure the code and not each other.
- **Every harness run of a test is a Conductor task of its own** (`qa_test_run`, `workers/swarm/qa_runs.py`), as
  every check of a build's measurement is (docs/MEASUREMENT.md): its status, time, output and retry are
  Conductor's. A planning step returns the runs as a dynamic fork: the runs that may go side by side (a shared test,
  or any test of an app that runs many instances) are branches of their own; the runs that must go one at a time
  (an app that runs one instance, a deployed target) are ONE branch, an inline `qa_test_chain` sub-workflow whose
  tasks run in order. A round is `measure_plan`, the fork of its runs, a second fork of the load runs (one chain,
  after every other run), and `measure`, which folds the results into what the lead reviews. The kept tests are
  the same before round one: `prepare` plans them, their fork runs, `kept_again` runs once more alone, as one
  chain, each kept test that passed before and fails now, and `kept` folds them. A run's result is kept in
  the worker’s QA state directory as soon as it finishes. A retried task returns the recorded answer. A
  run whose task never finished is reported not run. These runs used to happen in thread pools inside
  `qa_measure` and `qa_prepare`, where nobody could see which test ran or retry one.
- An app that can only run one instance at a time is tested one test at a time, by everyone. Containers and
  databases are not a reason for that: they are the run's shared services (below).
- **Recorded attempts survive retries.** The worker keeps receipts and measurement plans in
  the factory state directory under `qa-evidence/`. The script, its shared helpers, arguments,
  mode and snapshot identify the observation. A local reproduction and the trial ledger inside
  the checkout never certify coverage. Use `qa.main` and `qa.assert` in Node scripts. The worker
  loads the kit before the script and checks its result against the process outcome. A missing
  receipt, empty test or generic exception leaves a gap. Report the test file as `file` and
  its invocation as `command`. The worker can derive the Node invocation from a validated
  script in the assigned charter when the submission contains only the application command.
  Conflicting test selectors remain unresolved.
- **One shared instance of the app for tests that only read.** The run keeps one instance up; a test run with
  `qa-run --shared` (its entry says `"shared": true`) reads it with no start-up and no turn to wait for, and
  such tests run several at a time, whatever the app. A test that kills,
  restarts, faults, measures load or needs a clean state gets an instance of its own.
- **The harness probes both launch modes before dispatch.** It records which modes work. A setup
  failure contributes no assertion result. When neither mode works, QA reports the startup problem
  and can still exercise code in-process.
- **Chaos is optional.** It runs only when asked for (`auto,chaos`, or ticked in the form): it kills and
  restarts the app and breaks what it depends on, which is the slowest work per test. In that run chaos was
  two of the fourteen charters and 11 of the 46 measuring minutes; performance was 22.

## How a test runs, and why a result can be trusted

Testers share one working tree, a shell can write anywhere in it, and nothing is reverted. So no test ever
runs against that tree.

- Before any tester starts, the harness builds a **snapshot**: the code at the commit under test, with the
  lead's prepare commands (install, build) run once. It holds no `.git` folder (an agent's sandbox refuses
  to write one), and it is checked before every harness run: if a session changed it, it is built again.
  For a Rust workspace whose Python package uses Maturin, a recipe that separately runs
  `maturin develop` leaves the declared extension out of a plain `cargo build --workspace`
  or `cargo build --all`. Maturin links it. The saved recipe records the actual commands.
- If shared preparation fails, QA discards the partial install. When functional testing applies,
  testers get a clean copy of the commit to exercise independent consumers. The report retains the
  original failure, marks preparation and dependent suites blocked, and cannot declare a pass.
  QA skips cached tests that depend on the prepared environment and discards the failed plan.
  A missing or empty source tree still blocks testing.
- A test is one script under `.cc/qa/tests/<charter>/` and one command. It exits 0 when the requirement
  holds.
- The worker uses its installed runner. The checkout includes `.cc-cache/bin/qa-run` for reproduction. Each makes
  a fresh copy of the snapshot, puts `.cc/qa` in it and runs the command there. The app starts from that copy
  with its own state and ports; a restart inside a test keeps the copy, which is what a durability test needs.
- Before each commit the harness puts back any product file a tester changed, undoes a commit a tester
  made, and commits `.cc/qa/` and nothing else. The commit is refused if anything else is staged.
- A test's `command` is what runs inside the copy (`node .cc/qa/tests/<charter>/x.mjs`). A tester that
  reports the runner in front of it is read as meaning the same.
- A charter's tests are a file in its folder, `.cc/qa/tests/<charter>/tests.json`, which its tester keeps as
  it works: an entry when a test's script exists, its result each time it runs. The harness reads that
  list, with whatever the tester's final report adds. A session cut off before its report, or one whose last
  message was something else, loses nothing.
- A charter that is reworked keeps its tests: the newest version of every test any of its attempts listed or
  reported is the one decided.

### An app that starts services (a compose file, a database)

List the foreground app once in `app.start`. For example, set `ports` to `["PORT"]`, use
`python3 server.py ./test.db --port {PORT}` and check `http://127.0.0.1:{PORT}/health`.
Leave `services.start` empty unless the app needs a separate process. A duplicate of the
foreground command in a saved plan is folded into a single launch. A readiness URL that identifies
a different dependency cannot establish app health.

A dependency may stay in the foreground or launch a background server. Supply the strongest
available check in `services.health`. The harness checks it at startup and before every reuse.

| Check | When the runner proceeds |
| --- | --- |
| `http://127.0.0.1:{API_PORT}/health` | A direct GET on the owned service port returns 2xx. Redirects do not count. |
| `tcp` or omitted with named ports | Every declared port accepts a connection and belongs to the launch or its container. Docker health checks must also pass. |
| `log:ready to accept work` | The current foreground process printed the literal marker and remains alive. |
| `pid` | The same foreground process is still alive across observations. Use only when liveness suffices. |

All declared service ports are checked even with an additional probe. A portless process requires
a log or PID probe. Put finite installation and build commands in `prepare`. A successful command
exit, an old log and a recent cache entry cannot establish readiness.

The runner uses the same allocator as `csf-port` for each copy. For an additional test fixture,
run `csf-port` to get one port or `csf-port WEB_PORT API_PORT` to get a JSON object with both.
Use the returned addresses for both listeners and clients. Keep writable data in the test
directory. The runner stops the processes it started.

- **Services start once for the run and every test shares them.** The plan names them (`services.start`,
  `services.stop` in `.cc/qa/app.json`), and the app's own `start` then starts only the app's processes
  against them. The runner checks health before each test and restarts a dead dependency from its own
  copy of the code under the Compose project `qa-svc-<run>`. They
  stop, and their volumes go, when the run ends, however it ends. Starting a database and a workflow
  server for every test cost 80 seconds a test, one test at a time; shared, four tests against one
  database ran side by side in six seconds. Tests share the services' data: a test names what it creates
  uniquely and asserts on its own records.

- Each copy is a compose project of its own (`COMPOSE_PROJECT_NAME=qa-<copy>`, which outranks the `name:`
  in the compose file): its containers, networks and volumes belong to that one test, and the developer's
  own stack and its data are never touched.
- The lead says in the plan whether only one instance can run at a time on the machine (`exclusive`: fixed
  host ports or container names). The runner then gives every test, of every tester and of the harness, its
  turn; a test waits and says that it is waiting.
- When a test ends, however it ends, the runner ends the process groups the kit started and removes the
  copy's compose project with its volumes. A test cut off before that (a killed worker) leaves a stack
  behind; the next test of an exclusive app, and the harness at the end of every round, remove whatever
  was started from this run's copies.
- A test whose app never came up has tested nothing. It prints `NOT RUN` and exits 69, and the report lists
  it as unrunnable with the line that says why. It is never a finding.

## When a test's result is a finding

| Status | Meaning |
|---|---|
| confirmed | A typed assertion failed and the lead upheld the requirement against an independent contract. |
| intermittent | it failed at least once and passed at least once. Never treated as noise: a requirement that must always hold and sometimes does not is usually a race. It is chartered to be made reliable and explained |
| disputed | The check failed but its expectation or interpretation remains unsettled. |
| partial | A supported assertion failed and another required observation is missing. |
| not reproduced | its tester says it fails and it passed every time |
| unrunnable | it never ran: its script stalled, its command cannot be run, or its app did not start |

Every finding names the requirement it breaks and where that is stated (the request, a spec, the design, a
standard such as WCAG, a baseline, or `inferred` when the lead inferred it because the code states nothing),
the smallest case that still fails, and the cause in the code by file and line.

`QA_PASSED` requires a pass for every required test. `QA_FINDINGS` identifies failing checks,
including disputed observations. Read `complete` separately to see whether coverage is settled.
Gaps without findings give `QA_INCOMPLETE`. A verified empty change range gives `NO_CHANGES`.
The console shows the required IDs and decision for each. Disputed and partial observations
remain visible in exports and are excluded from automatic repair requests.

## The kit

Tests import one kit (`QA_KIT`, [workers/common/qa_kit.mjs](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/qa_kit.mjs)), the same on
every backend. It owns what goes wrong when every script writes its own.

| For | The kit gives |
|---|---|
| The app | `withApp`: start it as `.cc/qa/app.json` says, on free ports; wait until it answers; stop it |
| Breaking it | `app.kill()`, `app.restart()`, `app.stop()` / `app.cont()`, and `app.proxy()` (delay, drop, reset, go silent) |
| What was written | `ledger()`: record each write the app acknowledged, then read every one back |
| Concurrency | `race(n, fn)`: n clients released at the same instant, repeated |
| Generated inputs | `property` and `stateful` (fast-check): shrunk to the smallest failing case |
| Sizes | `boundaries.sizes()` and `sweep`: every size around every limit |
| Waiting | `eventually`: a counted wait that prints each attempt |
| Pages | `withPage`, `a11y` (axe), `snapshot` (baseline compare), and what a hurried person does: rapid clicks, back and forward, reload mid-request, offline, slow network, two tabs, keyboard only |
| Load | `load` (k6, else autocannon) and `soak` (memory and open files over time) |

It also records what a test's assertions do not look at: errors in the app's log and the page's console,
growth in memory and open files, processes and ports left behind. On a test that passed, these go to the
lead as candidates for a charter.

A fault can only hit what the test itself started: the fault functions exist only on the app the kit
started, and the proxy refuses any upstream that is not on this machine.

## Suites and tools

| Suite | Tooling |
|---|---|
| Functional | plain scripts; property and sequence tests |
| Browser | the harness's shared Playwright (Chromium) |
| Visual | screenshots against a committed baseline. The first run records it; a later difference is reported as a change; `baselines: update` accepts the current look |
| Accessibility | axe (WCAG A and AA) and a keyboard journey |
| Chaos | the kit's process control and fault proxy; local only |
| Performance | k6, else autocannon; wrk when a plan names it and it is installed |

The harness installs what is missing into its own cache (`~/.csf/cache/`), never system-wide:
axe-core, pixelmatch, pngjs, fast-check and autocannon next to its Playwright, and, on a host with no k6,
the k6 release binary for the platform (a pinned version, unpacked only when the archive's checksum is the
one the release publishes). wrk needs a system build: when a plan names it and the host has none, an
approver is asked through a permission request and the run waits; a deny falls back to k6. A suite whose
tool cannot be had is reported as not run, with the reason.

**Performance.** Testers only write the load script. The harness measures it after the testers are done,
alone on the machine: three runs, the median, with the machine's load recorded. A result is a finding only
when every run breaches a limit the request or a spec states, or the median is more than 25% worse than the
baseline measured on this same machine. Anything else is a measurement.

## Testing a deployed environment

With `targetUrl`, QA tests that environment instead of starting the app.

- Chaos never runs there. The report says so.
- Performance runs there only when `suites` names it.
- Only the routine suite charters run. Nothing that writes, breaks or loads is aimed at a deployed target:
  no races, no generated inputs, no sequences, no soak.
- A target behind a sign-in is reported as not run.

## What a run leaves

On branch `qa/<name>-<run>`, handed back to your repository, with `.cc/qa/` and nothing else changed:

| Path | What |
|---|---|
| `.cc/qa/report.md`, `report.json` | the report |
| `.cc/qa/tests/<charter>/` | the tests |
| `.cc/qa/suites.json` | every test worth running again |
| `.cc/qa/app.json`, `risk-map.json`, `expectations.md` | how the app runs, the risk map, what the code must do |
| `.cc/qa/baselines/` | visual and performance baselines |
| `.cc/qa/evidence/` | screenshots and files the report shows |

The next QA run on the repository finds the kept tests, on the tree or on the newest `qa/` branch, runs them
first, and adds only what is missing. Merge or ship the branch like a build run's.

In the console the report shows, for each suite, how many tests the harness ran, how many passed and
failed, and how many defects they show. The defects (one row a defect) and the failing tests (one row a
test, with its defect, its cause and the command that reproduces it) can each be exported as CSV from the
report, or read from `GET /api/qa/export?run=<id>&what=defects|findings`.

**Fixing what QA found.** QA changes no code and starts no fix by itself. On a finished QA run's report,
"Fix N defects" opens the build form with the report as the request: each defect with its cause, the
requirement it breaks and the tests that show it. The build run works on the QA branch (the tested code
and QA's tests) and proves each fix with QA's own test, run against its working tree as it is now
(`.cc-cache/bin/qa-run --tree -- <command>`). Its fixes land on a branch of their own; "Run QA" on that
run runs every kept test again. From the API: `GET /api/qa/fix-request?run=<id>` gives the request, and
`POST /api/launch` with workflow `swarm_coder` and `continueFrom: <QA run>` starts the fix.

A fix run designs nothing unless asked: it has no spec, no design documents and no design team (the
build form's Spec, Design documents and Architects fields override that), and its acceptance checks are
QA's failing tests. A QA run on code an earlier QA run planned starts from that plan (how the app starts,
the risk map, the kept tests) and plans only for what changed and what was left open.

Every QA run ends with a retrospective, as a build run does, and a stopped or failed one gets it too. It
records what was learned about testing this repository, and one building rule per class of defect found,
filed under the language or the process list so that later build runs read it.

## Learnings

A complete QA report can contribute two kinds of learning. The retrospective skips incomplete or inconsistent reports.

- **About testing** this repository and stack: how to start it, what was flaky, which technique found bugs
  here. The next QA run reads them.
- **About building:** one rule per class of defect found. These are filed under the language or the process
  list, so later build runs read what QA learned.

Prior lessons can help choose a testing technique within the requested scope. They cannot add
inputs or requirements beyond an explicit assignment. Each tester receives the IDs and folder
for its charter. The runner validates the submitted script against that folder.

## Limits

- QA reports. It does not fix, and it does not post to a pull request.
- Browser tests run in Chromium only.
- Races are found by concurrency and repetition from outside the process. A race that needs one rare
  interleaving inside it can be missed.
- A leak slower than the soak (180 seconds unless the plan says otherwise) is not seen.
- An app that needs a database or another service is tested when the repository itself can start and stop
  it. Otherwise the suites that need it are reported as not run.
- Phone apps get functional tests through the device driver; their browser, visual and accessibility suites
  are reported as not run. Electron apps get all of them.
- The map of code no test has run exists for Node servers only: not for Python, Go, JVM or front-end code.
- A security suite, other browsers and sign-in for deployed targets are not built.

## What a QA run reuses (no repeated work)

- **The plan.** A QA run reuses the plan an earlier run on this host made for exactly its inputs: the code tree without
  `.cc`, the request, the suites, the target, the width, the planning template and the recorded scope and registry (`common/memo.py`, kind `qa-plan`). No planning session, the
  same `app.json`, risk map and charters. A new focus, other suites or changed code plans again. The plan was once a
  file in the tree keyed by the code alone: a run on a branch without the earlier run's plan never found it, and a new
  focus would have been handed the old plan.
- **Kept tests.** Reuse requires matching typed evidence for the same prepared inputs, test,
  helpers, mode and command. A previously passing test that now fails can receive a separate
  confirmation. The first failure remains visible. A deployed target gets a fresh generation per run.
- **Screens.** When the build left screen contracts (`.cc/screens.json`, `product/ux/screens/*.contract.json`), QA runs
  the build's `screens-render` check once and compares each page with its product screen by code
  (`common/screen_match.py`). Each page that differs becomes a high-risk visual charter carrying the exact differences.
- **Journeys.** Charters name the journeys of `product/journeys.json` they attack.


### Choosing QA scope

The console defaults to **Changes only**. Choose **Full project** for a repository-wide pass. Suite selection applies inside either scope.

Public QA tests the published snapshot with its functional and browser suites. The snapshot has no Git history to compare.

- For a finished build, Changes only uses the commits recorded at the start and end of that build. A pull request uses its merge base and head.
- Continuing unfinished QA keeps the original change range and includes later product edits. QA reports and tests alone cannot clear the outstanding work. If the selection is lost, QA covers the full project. A restored build script comes from the same commit during planning and test preparation.
- For a folder or standalone branch, QA compares the tested commit with an earlier completed QA baseline on its history. Without a baseline it uses the latest commit, including deletions. An initial commit includes all its files.
- The Risk map and report identify the comparison. An empty diff finishes with **No changes to test**. A missing commit range for a selected build is reported during setup.
- API callers can set `qaScope` to `changes` or `full`. The worker saves the complete path list and revisions in `.cc-cache/qa-scope.json` in the QA checkout. In changes-only mode, kept tests need a recorded link to a changed file. Full QA includes the existing suite inventory.
