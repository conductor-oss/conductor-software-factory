# Measurement

A swarm round is proven by measuring it. The `measure` workflow (workers/workflows/measure.json, workers/swarm/measure.py)
commits the shared tree and reports a result for every check: the architect's checks in `.cc/checks.json`, the spec's
checks, and what the harness computes itself. Each check that runs is a Conductor task of its own:

| Task | What it does |
|---|---|
| `measure_prepare` | commits the shared tree, runs the harness's in-process checks, has the planner decide every check, and groups the checks that run. A measurement that runs nothing (a skipped review, a tree measured before, the baseline) is finished here |
| `measure_build` | Runs the unscoped legacy app build. Declared graph builds run inside the fork. |
| `measure_graph` | Runs the declared inputs, scoped app build, checks and proof as Conductor branches. Each branch joins its own prerequisites. |
| `check_run` (dynamic fork) | one task per check run side by side, the slowest first; a build tool's checks (they share a build directory) are a chain of `check_run` tasks, one after another, each a task of its own (they were one task looping over them); the TLA+ proof precedes a parallel replay |
| `measure_alone` (`alone_first`) | which checks must run alone now: a check known to need it, one that failed beside others unless it failed with the same last line as last time, one that passed last time and fails now. They run as ONE chain of `check_run` tasks, one after another, each a task of its own with its second run in it; they ran inside `measure_settle`, out of Conductor's sight |
| `measure_settle` | rule 6: the checks held back run only if everything in doubt passed; it runs no check |
| `check_run` (second fork) | the held checks, when they run. If the proof is carried and replay is still required, this task runs replay even when another check failed. |
| `measure_alone` (`alone_later`) | the held checks' alone chain, as above |
| `measure_finish` | every result in the planner's order with the harness's checks and the screens; the clone's last measurement |

### Declaring immutable dependencies

The architect declares shared preparation in `.cc/build.json`. A check that works on its own
should still work outside a measurement, including during local item acceptance. When an input is
supplied, read it directly. Keep mutable outputs, signing keys, test data and independent rebuilds
private. Never replace an operation under test with its cached result.

```json
{
  "dependencies": [
    {
      "id": "sources",
      "command": "sh .cc/checks/prepare-sources.sh",
      "inputs": ["sources.lock", "tools/fetch"],
      "required": ["manifest", "packages"],
      "consumers": ["package-list", "spec-conformance"]
    },
    {
      "id": "index",
      "command": "sh .cc/checks/index.sh",
      "needs": ["sources"],
      "required": ["index.db"],
      "consumers": ["lookup"]
    }
  ]
}
```

The example lets the spec proof, source preparation and unrelated checks start together.
Package listing and indexing can both begin when sources finish. Lookup waits for the index.
Replay waits for proof and sources. The final join collects the results. The planner still decides
which checks are due and whether held checks should run. Baselines and reused checks need no
preparation. A shared producer used in both forks runs once.

A producer gets a clean checkout of the measured commit. Write its output to the absolute
directory in `CSF_DEP_OUTPUT`. Verify every pin before exiting successfully. List extra files and
directories that invalidate this input under `inputs`. Declare expected output paths in
`required`. A missing path, an empty required directory, an external link or a failed command
blocks dependent checks and prevents delivery. A retried task reads the recorded outcome.
The factory removes write permissions and publishes the completed tree by atomic rename.
Consumers are trusted local processes under the same account. File modes prevent accidental
writes and do not provide a security boundary against a process that changes permissions.

Each consumer gets its direct dependencies as `CSF_DEP_<UPPERCASE_ID>`. For example, the
indexer reads `CSF_DEP_SOURCES`, and lookup reads `CSF_DEP_INDEX`. IDs start with a lowercase
letter and contain lowercase letters, digits or underscores. The names `app` and `output` are
reserved. Cycles and unknown references are invalid. Checks using immutable inputs and no
shared app run in private Git checkouts. They need to declare every generated input they use.
Replay also receives the proof's trace file. Existing adapters that unconditionally download
dependencies need to use the supplied paths in reset, build and reproducibility code.

For an app build, add top-level `command`, optional `env`, `needs` and `consumers`.
Its consumers run with `APP_BUILT=1` in the shared build tree. Checks that write to the
same JVM build directory stay ordered. A command with no graph fields retains the legacy
build behavior. Item acceptance, QA, delivery and previously dispatched graphs keep their own
execution contracts. Run `make prove-replay` to exercise the graph and replay isolation.

### Parallel conformance

A due spec gets a `measure_spec` workflow. The proof runs once or uses the planner's
existing verdict. Independent traces fan out into `check_run` tasks, each with a
private checkout. The steps of one trace stay together and run in order. A local SQLite
checkpoint records passes against the measured tree, spec and trace data. Divergences
belong to the current measurement. A single verdict checks every lane and the complete
trace count. A missing lane or an interrupted adapter cannot certify the program.

The worker converts an older queued `check_spec` to the same graph on redelivery,
using its existing worker domain. The original task reports the replay workflow ID.
Run `make prove-replay` to compare sequential and parallel adapters on identical traces.

In a conformance replay, the adapter spent much of its time sleeping in simulated connectors.
Disable artificial latency for functional replay when time is outside the property being checked.
The task reports trace and step counts. Cancellation and the 300-second idle rule apply even
while the adapter is waiting for a response. A retry resumes completed traces on the same tree and spec.

It replaced `swarm_measure`, one task that did all of this in a thread pool of its own: Conductor showed it SCHEDULED for
ten minutes while it worked (a long task keeps its lease that way), and nobody could see which check ran, retry one, or
tell how long the rest would take. A measurement's plan, build variables and results so far
are kept in the run's folder (`.cc-cache/measurement/<measurement>.json`, a day), not in Conductor's payload; a retried
step reads them and answers as it did.

A build measures only the build's own checks: unit, component integration and one smoke per platform. A check that is
end-to-end by its level, or named for a journey, a load or performance test or a screen comparison (`swarm/spec.py`
`QA_NAMED`), is the QA team's whatever level its lead gave it: the build does not run it, never hands it out as a
repair item, and its summary names it for QA. Screens are no longer compared against their mocks in a build. One
lead labelled eight journeys and a 10k load test "integration"; five rounds and 36 repair items went to
making them pass, 34 of 46 checks red, most for the environment.

Three measurements run in a build run, each the `measure` workflow as a sub-workflow:

| Step | When | Incremental |
|---|---|---|
| `baseline` | before the first round | runs nothing: it reports what is already known of this exact tree |
| `measure` | after each round's work, before the round review | after a round of fix items only; whole after a round that built something |
| `remeasure` | only when the review leaves a different tree or the tree cannot be confirmed | as `measure` was, and it carries what `measure` ran to a pass (rule 2b): after a review that changed nothing, it runs nothing |

Measure new work before narrowing the checks for repairs.
After a round that built something (any item that is not a fix), the measurement runs every check without a pass on
this exact tree, what is in doubt first (rule 6): one run's sixth round built three web pages, and a measurement that
carried every pass ran no check on them. An item is a fix when it names what it turns green (`fixes`), or when its kind
is `fix` (the lead's), `repair` (the harness's own fix for a red) or `defect` (the verification gate's)
(`swarm/measure.py` `round_built`). The lead is told so: it gives `fixes` only to an item whose whole job is turning
those reds green, and an item that also adds something untested names the reds in its brief instead, so its round is
tested whole. A lead writes any word as an item's kind: one round of two repair items
re-ran all 15 checks, and another build's round 2 (five items naming the reds they fixed, their kinds `stdlib`,
`tooling`, `compiler`) and round 3 (the gate's two `defect` items) were measured whole, twice each with the lead's
reviews: 174 check runs in four measurements where 47 had failed, were new or had changed. After a round of fix items only, a check runs only when it failed, is new, or its
own files or command changed. A check whose own files changed is always in doubt: it runs first, never kept or carried. A run is delivered when its last measurement is all green, carried passes
included: delivery re-runs nothing. Every registered check is in every measurement: a round of fixes runs a check an
item names by its targeted command (`fixCommand`) or, in a build, as itself when it has none, and the planner decides every other check by the same rule, carried
when it passed with the same command, run when it failed or changed. In a repair run (a CI failure or a pull request
to fix), such a check runs by its own
single-test command, and one with none is red as "Test target unresolved" rather than run as a suite (published-head
CI runs the full suite). Given its targets alone, the planner never saw the other checks: they left the measurement,
neither carried nor red, and one repair and four builds were delivered with
checks no measurement ran on the delivered tree. One run re-ran all 177 checks at each delivery attempt (541 s, 622 s) after
rounds that each changed a few files.

A check that passed last time and fails now runs once more, alone, and that run is its answer. A pass on that second
run is INTERMITTENT: it counts as a pass, the run's output lists it with its failing output (`intermittent`), and the
next run (a QA run) gets it in its starting pack. One run's platform-server failed 2 runs in 6 from a real race.

### When a round needs the architect

Before accepting the round, the harness matches each item's review to the checks in `checks`
and `fixes`. Each citation identifies an assertion in the actual script and explains a counterexample.
The harness fingerprints the file and definition at item release. The reviewer judges whether the
assertion distinguishes the wrong result. A citation alone proves neither execution nor correctness.

After measurement, `measure_finish` checks those fingerprints again and compares the working tree
with the measured tree. It uses the same required check IDs and command matching as delivery.
Open work, unresolved feedback, restored files, missing coverage, required skills and visual
acceptance still go to the architect. The workflow exposes the reason in `measure.output.reviewReason`
and a `round_review` board fact. Only an explicit `review: none` skips the session.

The first measurement stands when review is skipped or the architect leaves the tree unchanged.
When the architect makes edits, the existing planner decides what to rerun. See
[the verifier settings](workflow-inputs.md#independent-verification) for independent probes.

For a live routing evaluation, register the workflows on a disposable local Conductor server
on a separate port. Set `CONDUCTOR_SERVER_URL` to that server and run
`workers/.venv/bin/python scripts/prove_verification.py`. It supplies known item reports, executes
real checks and stops cases requiring a model once the requested agent is scheduled.

### Earlier measurement observations

In one run nine API clients shared one Maven queue. Publish one read-only jar from `.cc/build.json`, give
each client its own port and data directory, and keep packaging in the build script. The nine clients then ran
concurrently in 11.4 seconds, versus 26.6 seconds in sequence, first start to last end.
Verification findings run in parallel in private copies. A rejected probe waits for its verifier's correction.
The four findings reproduced in 19.6 seconds versus 38.9 seconds
with the same one blocking finding, two follow-ups and one dismissal.

These examples show how the review path affects measurement.

| Work exercised | Result |
|---|---|
| Replay of the verification-only round without operator directives | No model session or second measurement. The decision received the original brief. |
| Direct build without a review | Went to the decision with the first measurement. |
| Changed-tree route with a recorded architect verdict | Ran the measurement sub-workflow and used its green verdict and brief. |
| Delivered tree with the original 30 results available | Scheduled zero check tasks. The two spec passes used to require one worker to return them. |

One run delivered at round 8 on its existing workflow. The ten historical carries the replay script
cannot infer from the immediately preceding measurement were item checks completed between measurements.
Two replays supplied nine API passes and one cutoff regression pass.
Replaying with those results reproduced all ten carry decisions.

## The rules

Every check the measurement reports goes through one planner, `workers/common/measure_plan.py`:

1. **The same tree, measured whole, is the answer.** If the previous measurement was of this tree and carried
   nothing, it is returned as it is, and it becomes the clone's last measurement.
2. **A review that changed only documents keeps the passes.** If every path that changed since the previous
   measurement is under `.cc/`, `design/` or `.conductor-code/`, or is a `.md` file, a check that passed there, was not
   carried, has the same command and whose own files did not change, still passes.
   **2b. The lead's review is a fix.** In `remeasure`, whatever the review changed, a check that passed in the
   measurement before it and was not carried there, with the same command and whose own files did not change, is
   carried, not run. A check that measurement carried without running it (rule 6) is not covered: it has not run since
   the round built, and runs once what is in doubt has passed. One run's round 2 ran 41 of its 43 checks; its lead
   changed two check scripts and four product files, and 100 seconds later all 43 ran. Replayed, that measurement runs
   4 and carries 39.
3. **A pass on this tree is kept.** A check that passed on exactly this tree with the same command is kept, whether in
   this clone or, for a check this clone has no result for, in any other. A pass elsewhere never overrules a failure
   this clone saw.
   **A failure on this tree is kept too.** A check this clone saw fail on exactly this tree with the same command, as
   its own answer, fails again: it is kept, failed, and not run. A failure that was stopped (stalled, overran, stopped
   by its step), that the harness could not run (no exit code), or that comes after a permission was granted on the run
   (a network host, a write root: what the check depends on outside the tree may have changed) runs again. One run re-ran 106 failing checks on
   an unchanged tree (335 s) after a round that changed nothing.
4. **An incremental measurement carries what passed.** In an incremental measurement, a check whose last run passed
   with the same command is carried, not run. Only failed, new and changed checks run. Both steps of a round of fixes
   measure this way (see the table).
   A pass is not carried for a check whose own files changed since it ran (its script, named in its command or by its
   id): that check runs.
5. **Everything else runs.** (Rules 5 and 6 apply to a measurement that is not incremental: the two of a round that
   built something.) There every check without a pass on this tree runs, but for what rule 2b carries.
6. **What is in doubt runs first.** After a round that built something, a check that passed on an earlier tree with
   the same command runs only once every other check to run (red, new or changed) has passed. If one of those fails, the attempt cannot
   deliver, and the earlier passes stay carried, unrun. Each loop then runs only what is in doubt, and the whole set
   runs once, on the tree that delivers. Before this rule, the 8 delivery attempts since 2026-11-24 that could not
   deliver re-ran 287 checks that had passed before.
7. **What delivery finds red goes back to a round.** Rule 4 means the round review can judge carried passes. A check
   the round broke shows red only in `remeasure`, after the review. The run never ends on such a red while it has
   rounds and money left (`swarm_round`). If the review handed out nothing, fixed nothing and retired nothing
   (`retireChecks`, for a check it rules invalid), the harness hands out the delivery measurement's red checks itself,
   grouped by area, with their commands and output. One build's review saw 174 carried passes and handed out
   nothing. Its delivery measurement found 18 checks broken by that round's interface change, and the run ended
   INCOMPLETE with six rounds and $64 left.

A check is named by its id and its command. The spec's checks carry the spec's hash in their command
(`TLC model check of .cc/spec (spec 1a2b3c4d5e6f)`), so a changed spec runs them again.

## A fix's own checks, before its review

An item that names checks in `fixes` is a fix, and it is accepted on proof. When its agent finishes, the item's loop
forks one `check_run` task per check it names that a build runs (`swarm_item` `own_checks`; a verification finding
`v1` names the check adopted for it, `verify-v1-…`; a build tool's checks are one chain, as in a measurement). The
checks run on the shared tree as it is then, with the harness's environment and no shared build.

One run added server startup to nine checks in round 6. The item fork still ran all nine old commands.
The fork now fixes the check IDs at preparation and resolves each command from the current manifest at execution.
A missing target cannot count as a pass. A repair authorized to edit the manifest can add the new launcher it
invokes. Existing check scripts stay protected unless explicitly assigned.

The reviewer corrects defects in the review session. When the reviewer still rejects the item, its existing
rework attempt resumes that reviewer on the same tree if a session ID is available. The usual checks and a
fresh review follow. The lead fixes outstanding failures, including the checks themselves, or retires invalid
checks with a reason. A red measurement cannot reuse a cached review.

- **An assertion failed.** The worker skips review and gives the implementer the command,
  exit code and output. After the first retry, continuing requires a new file revision or a
  newly passing check. Returning to a previous revision or repeating the same report leaves
  the decision with the architect. Each attempt checks the shared balance before starting.
- **Verification was blocked.** A missing prerequisite, invalid selector or missing permission
  cannot justify changing product behavior. The board identifies the blocker. Checks with
  the same diagnostic can share a repair, even across components. The harness keeps each
  check ID and requires passing evidence for all of them.
- **All green:** the reviewer is told which checks the harness ran, and each pass is recorded for the tree it ran on
  (`measure_plan.checkpoint`, the tree named by `git.working_tree` without a commit). The round's measurement then
  keeps the pass when it commits that same tree (rule 3), carries it in a round of fixes (rule 4), and runs the check
  again only after a round that built something. A fix's check runs once, not once at the item and once more at the
  round's end.

Before this, nothing ran as an item landed: one run handed out repairs for the same three checks for nine rounds
and $276; each repair was accepted by a review that could not run the check, and each was found red a round later
(the person's decision, 2026-12-03). No agent runs these checks: the harness does.

## One build for every check

`measure_prepare` validates the optional `.cc/build.json` before dispatch. Its `command` names one
executable with arguments. For multiple steps, use `{"command":"bash .cc/build.sh","env":{}}` and
put the commands on separate lines after `set -euo pipefail` in the script. The worker never
interprets the command as shell input.

In an earlier measurement, the lead joined two commands
with `&&` during review. Parsing failed on 22 attempts before a process could start. The build task now
reports a rejected command or launch failure in `sharedBuild` with `ok=false` and a null `exitCode`.
The checks run without the shared environment or a success marker. Their results determine the verdict.

When `.cc/build.json` says how the app is built (`{"command": ..., "env": {...}}`, the lead writes it when more than one
check starts the built app), the measurement builds it once before the checks and runs every check with `APP_BUILT=1`
and that file's variables; a check uses the build when `APP_BUILT` is set and builds only when it is not. A tree the
last shared build succeeded on is not built again (`.cc-cache/shared-build.json`). A failed build is reported at the top
of the measurement's summary and the checks run as before, each building for itself, so a wrong build command never
turns a check red by itself. One run's checks each built the same Next.js tree into a folder of their own: eight
builds per measurement, fighting for the CPU (about 200 s each against 130 s alone), and eight to ten minutes for a
full measurement.

Whether a measurement tests everything or only what failed or changed is decided by the items that WORKED in the
round (each posts its report), not by the round's plan. One run's ninth round planned eleven items, none ran (no
money left for a session), and its measurement re-ran all 122 checks on a tree no item had touched.

## The rules are model-checked

`formal/measurement/.cc/spec/MeasurePlan.tla` models the planner and the world it works in:
- edits of the product, which may change whether any check passes;
- edits of documents and harness files, which change only the checks whose files they touch;
- another clone measuring the same tree;
- a check passing outside a whole measurement, its pass recorded for the tree it ran on: a measurement cut short, or a
  fix's own check before its review, which may run on the tree already measured;
- a permission granted on the run;
- delivery.

These properties must hold in every state of the bounded model:

| Property | Says |
|---|---|
| `DeliveredOnPasses` | A delivered run's every check passed when it last ran. |
| `NoStalePass` | A pass is never kept or carried for a check whose own files changed since it ran. |
| `NoRunTwiceOnATree` | Nothing that already ran on this very tree, with the same command, runs again: a pass is kept, and so is a failure that was the check's own answer. |
| `RoundRunsOnlyWhatFailedOrChanged` | A round's measurement never runs a check whose last run, same command, passed. |
| `ReviewRunsOnlyWhatFailedOrChanged` | A measurement after the lead's review never runs a check the measurement before it ran to a pass, same command, own files untouched. |

Each has a mutant, a fault in the rules that TLC must catch. If none is caught, the property cannot fail:
- `NextCarryTouched`: a round carries the pass of a check whose own files changed.
- `NextDocsTouched`: rule 2 keeps a check whose own files changed.
- `NextNoSameKeep`: a pass on this tree runs again.
- `NextRerunAll`: a round runs everything.
- `NextRerunFailures`: a check that failed on this very tree runs again.
- `NextNoReviewCarry`: a measurement after the review runs what the round's measurement had passed.
- `NextDeliverRed`: a run is delivered on a measurement that is not all green.

As of 2026-12-04 the model has 12,887 states and 95,081 transitions, covered by 53,604 walks, all of which the real
planner replays.

`formal.prove` turns the model's state graph into covering walks. `formal/measurement/adapter.py` replays each of them
against the real `measure_plan.plan`, which receives the inputs `measure_prepare` gives it. The planner's decision for
every check, and the results it leaves, must equal the model's at every step.

`make prove-measurement` runs both: TLC with the mutants, then the replay. Run it after any change to the planner or the
model, and change them together.

## What stops a check

A cache collision can look like a slow test. In a storefront build, three parallel component checks started Vite against the same tree. `ux-admin-auth-components` logged `ENOTEMPTY` in `web/node_modules/.vite/deps` and took 314 seconds to exit; its queue wait was under 0.1 s. The fix is to isolate writes, not shorten the progress window or serialize the checks.

The build check runner and the QA runner set `FACTORY_VITE_CACHE_ROOT` inside each command's disposable scratch directory. Vite and Vitest scaffold configs use a process-specific directory under that root, leaving their usual development cache alone outside the harness. Previously generated projects do not acquire config changes automatically. To opt in, add this option in their Vite/Vitest configs:

```ts
cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
```

Replay on the original measured tree, with only the Vite cache config changed: four unmodified UX checks in parallel finished in 1.22, 1.29 and 0.89 s. The admin check passed every time; the shell check still failed on its Tab/Shift+Tab assertion. On the historical reviewed version of that assertion, the same four passed together in 1.74 s. These are check replays, not whole-build timings.

A check runs until it finishes. Two rules stop one:
- **The progress rule:** no output and next to no CPU for 300 s, so it is blocked.
- **The overrun rule:** it runs far past its own passing history, three times its longest recent pass plus 60 s.

A check stopped by the overrun rule runs with no budget the next time, so a check that has become slower is let finish
once and its real time becomes its history. Before that, one run's iOS check was stopped at 70 s in seven
measurements in a row (its history was 3.1 s), and the run ended INCOMPLETE.

## The spec's bounds are sizes

- `formal.MAX_TRANSITIONS` (20,000) bounds a TLA+ model. TLC is stopped as soon as the graph it writes passes the bound
  (`check_execution.execute(stop_if=...)`), and the architect is asked to shrink the constants. One run's model ran
  TLC to a 40 GB graph, read whole before the bound was checked, and the OS killed the release step four times.
- The trace suite is a set of walks. Each walk takes an untaken transition where it stands, or the shortest way to the
  nearest state that has one, for up to `formal.MAX_WALK_STEPS` steps. For that model it is 1,963 resets and
  36,811 steps, against 15,331 and 169,123 for one trace per transition, with every transition still taken. A walk
  that diverges is explained by the model's shortest path to the transition it diverged on (`conformance.explain`),
  and the shortest explanations are reported first.
- A replay stops after `conformance.MAX_DIVERGING` diverging traces.

## A measurement stops when its step is over

`common/task_watch.py` asks the server for the step's status every 15 seconds; this is a status poll, not a limit. Once
the step has ended, whether it was failed from the UI, cancelled with its run, or timed out, the measurement stops:
- the running checks and the replay are stopped;
- the checks not yet started are not started;
- it records nothing as the clone's last measurement.

In one run, a failed attempt and its retry replayed the same 15,331 traces side by side.

## Nothing finished is lost

A measurement is one step, and whatever ends it early once threw every finished check away: a worker the OS killed, a
step failed from the UI, a response the server stopped waiting for. Now:
- each check's pass is written into the clone's last measurement the moment it finishes (`measure_plan.checkpoint`), so
  the retry keeps it (rule 3) and runs only the rest;
- a replay records the walks that passed (`.cc-cache/conformance-progress.json`, for this tree and spec), and the
  retry replays only the others.

The model has the checkpoint as an action (`Checkpoint`), and every property holds with it.

## What a measurement learns, it keeps

- **Checks that only pass alone.** Each check is first run beside the others, several at a time. A check that fails
  beside others and passes alone is recorded in `.cc-cache/checks-run-alone.json` and runs alone from then on: in 669
  measurements, 273 checks failed beside others and passed alone, each costing a second, sequential run.
- **Check times.** How long each check took when it passed (`.cc-cache/check-pass-times.json`) is its expected
  duration, and a check far past it is stopped as hung.

## Replaying real measurements

A change to measurement is proven by runs. After `make prove-measurement`:
1. Show a live run's measurements from its execution: which checks ran, were kept or carried, and how long each took.
2. Replay this host's recorded measurements through the planner: `scripts/replay_measurements.py` reads every
   measurement step from Conductor and rebuilds each one's inputs from its execution. It reports where the
   planner's decisions differ from what the step did, and by how much each kind of check would have changed.

## Reviewing the user experience

In one build, a passing browser smoke and a CSS check left dialogue text crossing its
outline. The solo architect and the lead integrating a design team now describe the user task,
references and quality criteria in `experience.outcome`. They list affected states in
`experience.views`. Authoring stores this in `.cc-cache/experience.json` for the implementers,
check author and reviewer. A resumed build can carry it with its other warm files. A new plan
replaces it. Leave views empty for a nonvisual change, even in a repository that has a UI.

Use the supplied product requirements as written. For work without a specification,
record the assumptions and a real example that exposes an incomplete implementation.
The existing review uses that example and checks the result against the original request.

For a visual change the existing smoke gets a private `FACTORY_RENDER_DIR` for this attempt.
The shared Playwright scenario captures the populated state at 1366×768 and 390×844 before
closing the page. For a smoke already showing multiple states, destructure `capture` from the
callback and use `await capture('state-name')` once per state. Explicit capture replaces the
automatic final capture. Use stable, distinct labels. The helper resizes the same live page
to preserve in-memory state. It restores the original viewport after capture.

The check result carries relative JPEG paths under `.cc-cache/renders/`, the measured tree
and layout observations. The architect receives current paths available in this checkout.
The image includes content below the fold. Pages taller than five viewports get top and end
images. A detected text collision also gets a close-up on scrollable pages. During live
inspection `await inspect()` in the scenario callback returns the same layout observations.
They use DOM text fragments and CSS border radii. They cannot establish that a rendered glyph
is clipped or that scrolling is wrong. Inspect the image and verify the correction in the app.
Images stay local. The decision and observations belong in the round assessment.

The architect opens missing states and checks edits directly using the shared browser.
Visual review needs an interactive session, including for a direct build whose author did
the work in planning. Nonvisual work keeps the direct path. Judge the real consumer's output
and error recovery there. The measurement planner, QA screen comparisons and delivery policy
are unchanged. No new Conductor task or approval step is required.

