# Working In This Repository

The Software Factory is a set of Conductor workflows, the Python workers that run their tasks, and a
web console. This section says where things are and how to change them; the policies below say what a
change must and must not do.

## Layout

- `workers/workflows/*.json`: the workflow definitions (`swarm`, `swarm_item`, `qa`, `product`,
  `deploy`, `ship_run`, `pr_review`, `run_retrospective`, `supervisor`, `console_op`, `qa_check`). `workers/workflows/taskdefs/<task>.json`: one task definition per worker task.
- `workers/swarm`, `workers/coding_agent`, `workers/gitops`, `workers/model_policy`: the worker modules
  (`WORKER_MODULES`). Each task is a `@worker_task` function, imported in its module's `__init__.py`.
- `workers/common`: logic the tasks share, kept free of Conductor where it can be: the blackboard
  (`blackboard.py`), the team board, learnings (`retrospective.py`), permissions, git, the command runtime
  (`exec.py`, `check_execution.py`), results (`results.py`: `ok`, `fail`), and QA (`qa.py` the rules,
  `qa_run.py` the test runner, `qa_kit.mjs` what tests import; its tasks are in `workers/swarm/qa.py`).
- `workers/defaults/prompts/*.md`: the prompts agents are given. `workers/defaults/*.json`: model and
  policy defaults.
- `console/`: the web console. `app.py` is the server and API, `console.html` the one page, `whatsapp.py`
  the WhatsApp channel. It imports the workers' `common` package; it holds no second copy of that logic.
- `docs/`: one document per subject, linked from `README.md`. `scripts/`: environment loading and audits.
- `workers/state/` is runtime state (the blackboard, run files). It is gitignored; never commit it.

## Making a change

- **A worker task:** write the logic as a plain function in `workers/common` or the module, add a thin
  `@worker_task` wrapper that returns `ok(...)` or `fail(...)`, import it in the module's `__init__.py`,
  add `workers/workflows/taskdefs/<name>.json`, then wire it into the workflow JSON.
- **A workflow or task definition:** edit version 1 in place, then `make register`.
- **A prompt:** edit the file under `workers/defaults/prompts`; workers read it at run time.
- **The console:** a new action is a function in `console/app.py` plus its route; the page calls the API.
- **A setting:** read it from the environment, document it in `.env.example`, and say in the relevant
  document what it does. The workers and the console both load `.env`.
- Comments say why, and name the run and the mechanism that led to a rule (see any module in
  `workers/common`). Test names are sentences that state the behaviour.
- **A step's input is a contract like its output.** A value a step reads is given by every workflow that runs it, or
  the step says why not (`workers/tests/test_input_contracts.py`). Judge work by what it declares (`fixes`, `flow`,
  `level`, `kind`), never by words in its id. A change to a step that several workflows run is proven on each of them.
  When a fix removes the cause of a learning, retract the learning in the same change. A build filter read a `flow`
  no workflow passed and dropped a product run's item for the word "screens".
- **A rule fixed in one workflow is fixed in all of them.** Build, QA, product and deploy do the same
  jobs with separate code and prompts: QA runs tests through `qa_live`/`qa_run` and reads `qa_*.md`, not the build's
  check runner or `swarm_*.md`. After any change to how tests run, how output is kept, or what agents are told, sweep
  every workflow for the same rule. Then check every link from producer to consumer: the step's output, the workflow's
  `outputParameters`, the reader. A field a step returns but its workflow does not output reaches nobody: the
  intermittent checks of a build never reached QA (QA learnings RCA, 2026-11-30).

## Definition of done for every change

- **Do not run or cite unit tests as proof of anything.** Every change requires a live evaluation, an
  end-to-end run, or both. Demonstrate the intended behavior and check for regressions in related paths
  that previously worked. Exercise shared consumers and downstream results, including delivery where affected.
  Compare the same scenarios before and after the change. Record execution IDs, board evidence, outcomes
  and any regressions. Mark every unexercised path **unverified**. A replay of one step can help diagnose
  a failure but cannot substitute for this evidence.

- **Audit every stage; fix the cause everywhere it occurs.** Start with the failing execution, then trace the same
  behavior through intake, design, planning, implementation, review, verification, measurement, QA, delivery and
  follow-up runs. Check the actual workflows, prompts, worker backends and console paths, including separate
  implementations. Fix the shared mechanism where possible. A stage is not exempt because its code has a different name.
- **Show the coverage in the change report.** For each affected path, give the live evaluation or end-to-end execution ID,
  what failed before, and what happened after. Group paths only when the evidence exercises them together. For paths
  ruled out, identify the code or contract that makes the cause inapplicable. An untested path is **unverified**, not fixed.
- **A stage result is not a system result.** For speed claims, compare the same workload, tree, model and resources;
  report wall time and check that the required work, checks and verdict were preserved. Claim an end-to-end improvement
  only after measuring from request to delivery. The Minecraft planning replay (`ae5abeaf`) proved faster planning;
  it proved nothing about the final verifiers in `6a42e838`. Do not close a factory-wide fix on evidence like that alone.

## Running it

- `make workers` runs the supervised fleet; `make console` serves the console on port 8750;
  `make register` registers definitions on the Conductor server (`CONDUCTOR_SERVER_URL`).
- Workers reload themselves when `workers/**` or `console/*.py` changes (the console's code runs on workers for
  `console_op`, docs/workers.md), handing over to a new generation while in-flight work finishes. They read
  `.env` when the fleet starts and again at each reload (the Conductor server and credentials stay the ones the
  fleet started with). Editing `.env` alone does not reload the fleet: stop and start `make workers` for it.
- The console reads `console.html` and `.env` once at start: restart `make console` after changing either.
- Do not stop, restart or terminate anything a run in flight depends on unless the person asked.

## Checking a change

- `make test` runs the local diagnostic suite in `console/tests` and `workers/tests`, with no server, no
  database and no network. Fixtures give every test its own board and actors file and remove any Postgres
  setting, so a test never touches the operator's state. A test that needs a store passes one in.
- `make test-pg` runs the same suite with the Postgres tests on, against a scratch database it creates
  on the local Postgres and drops afterwards (see the Postgres Policy below).
- `make validate lint` checks the JSON, compiles the Python and checks the shell scripts.
  `python scripts/audit_no_hidden_timeouts.py` must report no violations.
- For changes to how the factory writes, selects or promotes learnings, run the paired production-model
  evals with `make prove-learnings`. Keep both arms and the failing artifacts. A citation shows that an
  agent reported using the rule. Measure benefit by grading the delivered artifact on the same assignment
  with and without the rule. A global prompt proposal needs an eval for that rule and role. See
  [the release evidence](docs/LEARNING_EFFECTIVENESS.md).
- A change to what a run does is proven by a run: start one, and show the result from the execution and
  the board, not from the code.
- **Unit tests cannot establish system behavior.** It is a non-deterministic system of agents, a workflow server,
  a machine and time; a green `make test` with fakes checks only the pure logic it covers. Never report a fix
  as done or proven because the suite passes. The bugs that hurt runs (a reload loading a half-edited module,
  leaked shared memory starving every database check, a dependency waiting forever on an earlier round's item,
  a run ending INCOMPLETE with every check green) all passed an 800-test suite (2026-11-20). Use the live evaluation
  and end-to-end evidence described in the definition of done.

# Gap-Closure Policy

- Never write "honestly", "to be honest" or "honest caveats", and never use that framing as a lead-in to
  deliver less than asked. State the fact plainly and continue with the fix. Applies to agent output,
  reviews, commit messages, docs and task reports.

- **Never silently drop part of an ask.** Before reporting a task done, list every part of the request and check each against what was built. A part not built is said in the first lines of the report, by name ("hill-climbing loop: not built"), never implied by a hedge such as "partly" or buried as a closing remark, and then built unless the asker says otherwise. Each part reported done comes with its live evaluation or end-to-end evidence. An effort ladder was reported as the adaptive loop that was asked for, and the hill-climbing half surfaced only when asked again (2026-11-11).
- A known gap, limitation, or "caveat" is **work to finish, not a note to hand off**. When you find one, drive it to a fix or a concrete, verified resolution in the same effort — do not deliver the gap as a standing caveat and move on. That is the job.
- Do not end a deliverable with a list of unresolved "honest caveats". If something is not proven, prove it; if a path is untested, test it; if a mechanism only works in theory, exercise it end to end until it demonstrably works.
- This does **not** relax the honesty policies below. Outcomes are still reported truthfully and failures are still named by their precise mechanism. The rule is about *resolution*, not concealment: never hide a problem, and never leave one open that you could have closed. A truthful "it works, here is the proof" is the goal; a truthful "it might not work, caveat" is an unfinished task.
- When a limit is genuinely external and cannot be removed in-repo (for example a physical-host or third-party-service ceiling), do not frame it as a vague caveat: name the exact limit, the concrete step that would remove it, and prove the largest increment that *is* reachable now. An external limit is a scoped next action, not a hedge.
- Applies everywhere a caveat might otherwise appear: agent responses, PR/commit descriptions, result docs, task output, and review summaries.

# Simplicity Policy

- Default to the simplest design that meets the actual requirement. Only add complexity — a new task, branch, gate, flag, sub-workflow, or file — when the existing structure genuinely cannot express the requirement, not because it is convenient, symmetrical, or "might be needed later."
- Before adding a `SWITCH` branch, task, or workflow input, first check whether an existing task, flag, or code path can be extended or reused instead of adding a new one.
- A workflow whose task/branch count keeps growing is a signal to stop and simplify the design, not a signal to add the next branch. Re-read the whole workflow before extending it again; if it is hard to hold in your head, that is the defect to fix, not a reason to add more state to track.
- Prefer one task that does slightly more over two tasks wired together, when the second task has no independent retry, tracking, or reuse value of its own.
- When a change is reviewed, justify new complexity by name: state the concrete requirement that could not be met without the new task/branch/flag. "It seemed safer" or "for consistency" is not sufficient justification on its own.
- Simplifying an existing workflow (removing a task, branch, or flag that no longer earns its complexity) is a welcome change in its own right, independent of any feature it enables.

# Measurement Policy

The `measure` workflow proves a round: it commits the shared tree and runs the checks on it, each check a Conductor
task of its own (`measure_prepare`, `measure_build`, `check_run` per check in a dynamic fork, `measure_settle`, the held
checks, `measure_finish`; workers/swarm/measure.py). It replaced `swarm_measure`, one task that did all of it out of
sight, SCHEDULED in Conductor for ten minutes at a time (2026-12-02). Measurement has been the slowest and least reliable
part of a run from the start, and each fix to it was lost again by a later change that did not know the rule. These
rules are the contract. docs/MEASUREMENT.md gives the mechanism and the run behind each one.

- **A measurement is visible and retryable check by check.** Every check that runs is its own task: its status,
  duration, output and retry are Conductor's. No measurement step runs checks in a hidden pool of its own. A retried
  step answers as it did (its plan and results are kept in the run's folder for a day) and runs nothing again.

- **A build measures the build's own checks only.** Unit, component integration, one smoke per platform. Journeys,
  load and performance tests and screen comparisons are QA's (`swarm/spec.py` `QA_NAMED`), whatever level a lead gives
  them: never run in a build, never handed out as repair items (run 100c919e, 2026-12-03).
- **One planner decides.** Which checks a measurement runs, keeps or carries is decided only by
  `workers/common/measure_plan.py`, for EVERY check it reports: the architect's, and the harness's own checks that run
  a program (`spec-proof`, `spec-conformance`). No check is run outside the planner. Results the harness computes
  in-process in under a second (merge markers, design tokens, the app template, OpenSpec
  coverage) are recomputed.
  `spec-conformance` once ran outside the planner and replayed 15,331 traces for 55 minutes at every measurement
  (ee27aa05).
- **Only what failed, is new, or changed runs.** A pass on this exact tree with the same command is kept, from any
  clone. So is a failure this clone saw on this exact tree with the same command (not a stopped one, and
  not after a permission was granted on the run): the same code fails again (fix run fc452278 re-ran 106 failures on an unchanged tree). A round's measurement also carries a check whose last run, with the same command, passed. A check is named
  by what it proves: a spec check's command carries the spec's hash, so a changed spec runs it again.
- **Build, test everything once, then targeted fixes (the person's rule, 2026-11-30).** The baseline runs no check.
  After a round that built something (an item that is not a fix), the measurement tests everything once: every
  check without a pass on this exact tree runs, what is in doubt first. An item is a fix when it names what it turns
  green (`fixes`) or its kind is `fix`, `repair` or `defect` (the gate's): a lead writes any word as a kind. The lead's
  review is a fix too: the measurement after it carries what the round's measurement ran to a pass. Run 818d5085's
  rounds 2 and 3 were fixes with other kinds, and with their reviews ran 174 checks in four measurements where 47 had
  failed, were new or had changed (2026-12-03). After a round of fix items only, it is
  incremental: a check runs when it failed, is new, or its own files or command changed; a pass is kept. A run is
  delivered when its last measurement is all green, carried passes included: delivery re-runs nothing. Run 506ffa5f re-ran all 177 checks at each delivery attempt (541 s, 622 s) after rounds
  that changed a few files. A check that passed last time and fails now runs once more, alone: a second failure is red;
  a pass is INTERMITTENT, counted as a pass and handed to the next QA run. No agent runs the acceptance checks, and
  nothing is run as an item lands but the checks a fix names (next rule).
- **A repair run's local verification is targeted only.** A repair run is a CI failure or a pull request to fix (`repair`, `ciFailed` or `ciRound`: `.cc-cache/targeted-repair`); there a check can be a whole CI job. Run `12b244ea` spent over 33 minutes running two full Gradle builds for a CI failure that named one test method. In a build, a check a fix names runs by its `fixCommand` when it has one and otherwise as itself, as in every other round: it is never refused, and no red is made up for it. Builds refused their own checks 309 times in 9 runs, each a red nothing had run and no implementer could turn green (run 71bc8a9e: 9 checks in 4 rounds, 8 items, $41; 2026-12-21). In a repair run, declare each repair's check IDs in `fixes` and a direct runner command with a concrete test selector in each check's `fixCommand`. A check that is the lead's own script under `.cc/checks/` may instead name that script, with no arguments, as its `fixCommand`; a bare script `command` is never a target (run 52283ea1 handed out the same repair each round because its report check's script could never run). Use that selector for item acceptance, round measurement and post-review verification. Record the selector with its result so a targeted pass cannot certify a broader suite. An unresolved target must surface as **Test target unresolved** before executing a suite or accepting the fix. Published-head CI remains responsible for the repository's full checks. Changes to this contract require a real-run replay or small Conductor execution with a failing unrelated sentinel test proving what actually ran.
- **Whoever checks owns the correction.** Treat a failure as a defect in code, including test setup,
  fixtures, commands, adapters and models. Fix it in review. Correct or retire an invalid check with a reason
  and preserve the requirement. A rejection needs a concrete correction. Never repeat a diagnosis as a repair
  or dispose of a failure as a permission notice. Run 71bc8a9e repeated nine checks against an absent API.
- **A fix is accepted on proof.** The checks an item names in `fixes` run when its agent finishes, before its review,
  each a `check_run` task of the item (`swarm_item` `own_checks`, `swarm/measure.py` `own_check_tasks`). One still red
  sends the fix back with what the check printed, and no review is spent on it. A pass is recorded for the tree it ran
  on (`measure_plan.checkpoint`): the round's measurement keeps it on that same tree and carries it in a round of
  fixes, so the check runs once, not twice (the person's decision, 2026-12-03). Run 9ba7a2cf handed out repairs for the
  same three checks for nine rounds and $276, each accepted by a review that could not run the check and found red a
  round later.
- **The rules are model-checked, and the code is replayed against the model.** The model is
  `formal/measurement/.cc/spec/MeasurePlan.tla`. It must prove `DeliveredOnPasses`, `NoStalePass`,
  `NoRunTwiceOnATree`, `RoundRunsOnlyWhatFailedOrChanged` and `ReviewRunsOnlyWhatFailedOrChanged` in every state, with
  a caught mutant for each
  (`NoRunTwiceOnATree` and `NoStalePass` have two each). Its traces
  are replayed against the real `measure_plan.plan` (`formal/measurement/adapter.py`). A change to a rule changes the
  model and the planner together, and is proven with `make prove-measurement` (TLC, the mutants and the full replay)
  before it lands.
- **A check runs until it finishes, or until it is plainly stuck.** Only two rules stop one. The progress rule: no
  output and next to no CPU for 300 s. The overrun rule (the person's, 2026-11-15): far past the check's own passing
  history. A check stopped for overrunning runs unbudgeted the next time: it recorded no pass, so its budget never grew,
  and run f492707f's iOS check was stopped at 70 s in seven measurements in a row, then ended INCOMPLETE, while its lead
  ran it to a pass in 78 s.
- **The spec's bounds are sizes.** A model's state graph is stopped while TLC writes it, once it passes
  `formal.MAX_TRANSITIONS`. Before that rule, a model too large to replay ran TLC to a 40 GB graph, and the OS killed
  the worker four times (ee27aa05). A replay stops after `conformance.MAX_DIVERGING` diverging traces. The trace
  suite is a set of covering walks (`formal.traces`), not one trace per transition; each divergence is explained by
  the model's shortest path to it.
- **A measurement stops when its step is over.** `task_watch.Watch` asks the server for the step's status. An attempt
  that was failed, cancelled or timed out stops its checks and its replay, and records nothing. Before this rule, a
  failed attempt and its retry replayed the same tree side by side (ee27aa05).
- **What a measurement learns, it keeps.** A reused measurement becomes the clone's last measurement (ddb07daa
  re-ran 54 checks that had passed on its tree). A check that failed beside others and passed alone runs alone from
  then on (273 double runs in 669 measurements).
- **A round never starts sessions it cannot pay for.** Each build session gets at least its floor (twice its rung's
  average session, and twice the cap an item last ran out of), and each review session a review's (twice the run's
  median review, at least $1: run 7661327d reserved implementers' floors for its reviewers, $47 for 15 items that spent
  $18.66, and left two items out of a round with $28 unspent). Every item is in its round's graph; an attempt starts
  only when the money left pays for it at that floor, decided and reserved under one lock at its first step, and
  otherwise waits there, in its round (`swarm/tasks.py` `_budget_gate`, `swarm_item_prep`). An item whose agent
  ended in an error before reporting is not accepted. Fix run fc452278 started 55 items at $0.50 a session: every
  session in both rounds ran out with no file changed, so each round measured the same unchanged tree again.
- **Proof of a change to measurement is a run, not a unit test.** Show a live run's measurements from its execution:
  which checks ran, were kept or carried, and how long each took. Then replay this host's recorded measurements
  through the planner (docs/MEASUREMENT.md, "Replaying real measurements").
- **Nothing finished is lost.** Each check's pass is recorded the moment it finishes (`measure_plan.checkpoint`), and
  a replay records which walks have passed. A measurement cut short (a worker the OS killed, a step failed from the
  UI) is retried running only what had not finished. Run ee27aa05's retry re-ran 35 finished checks and its whole
  25-minute replay.
- Enforcement: `make prove-measurement` (TLC, every mutant caught, every trace replayed against the real planner and
  checkpoint), `python scripts/replay_measurements.py` (this host's recorded measurements through the planner), and
  in `make test`: `workers/tests/test_measurement_formal.py`.

A verifier's new repair probe selects its own submitted test file or case. Only that file travels to the clean tree.
Validate the selection before scheduling it and again at execution. Give invalid submissions back to their verifier
within its budget, collect sibling results, and identify any unresolved probes before delivery. Findings sharing a
requirement can demonstrate different defects. A lead's declared repair target applies to an existing check used for a
mutation. JVM run dd0a20ec lost four JVM option findings behind one quote, and failed before any probe ran.

**A tool this host lacks is asked for and waited on, never worked around (the person's rule, 2026-12-13).** A probe
whose runner is not installed is a `tool` permission request (docs/PERMISSIONS.md): the reproduction waits while someone
installs it, or installs it itself on a grant, and runs the probe then (`swarm_gate_reproduce`, `_await_runners`). A probe
the harness still cannot run (the tool was denied, the probe does not import, it stalls) never ends the run and never
blocks delivery: only a reproduction blocks. The finding is reported as a follow-up with the reason, in the run's
verification report (`unresolved`), and is not kept as ruled. Run 93022edc's probe was a pytest selector on a host with
no pytest: nobody was asked, it exited 127, `swarm_gate` failed the run, and eight resumptions folded the same recorded
result into the same failure, with every check green; pytest installed the next morning could not be used, because the
reproduction had already answered (2026-12-12).

# App Launch Policy

- Runnable app templates ship the launch defaults in docs/APP_LAUNCH.md. Verify the fresh scaffold by starting and stopping a generated project.
- Projects may change or delete the launch scripts, Dockerfiles and Compose files. Their presence and the scaffold launch smoke are never automatic build acceptance criteria. Prove the behavior the project requested.

# Graph Policy

- **Work is a Conductor graph.** What does not depend on each other runs side by side in a fork; what depends runs after
  exactly what it depends on, never after unrelated work. A round's items are compiled into nested fork/join
  (`swarm/tasks.py` `stages`, `round_workflow`) and run as the sub-workflow `graph_r<n>`; an item others wait on runs
  its first build as a task of its own, and they start while it is reviewed (when that build's session did not finish,
  after the item's own loop). Waves made an item wait for unrelated items of the wave before it; holds and in-item
  starts left run 9ba7a2cf's round 5 running 2 items in a width of 10 (2026-12-03).
- **No hidden pools, no hand-ordered loops.** A step never runs checks, tests or sessions in a thread pool or a serial
  loop of its own: each run is a task, and what must run one at a time is a chain of tasks (an inline sub-workflow), not
  a loop inside one task. The build's measurement (`measure`: its alone chains and build-tool lanes), QA's
  (`qa_measure_plan`, `qa_test_run`, `qa_check`), the verification gate's reproductions (`swarm_gate_plan`,
  `swarm_gate_reproduce`) and a fix's own checks (`own_checks` in `swarm_item`) follow it; `swarm_measure`, `qa_measure`'s thread pools and `swarm_gate`'s loop were the
  defects. Known and left: the two-run probe in `qa_prepare` (`probe_app`, seconds) and the TLA+ mutants inside one
  proof (`formal.prove`; the step took 0.0 minutes in 38 runs).
- **A graph carries what its items share once, and nothing large in workflow variables.** The round's shared context is
  one `ctx` in the graph's input (23 charters each with a copy made 238 KB; 300 would pass the server's 3 MB task
  limit). An item's attempt is read from a task's output: this server fails a workflow whose variables pass 256 KB.
- **Structure earns its place by a measurement.** A fork is added where the steps it parallelises take time in real
  runs: forks of `host_check` beside the check authors and `memory_write` beside `finish` were added and taken out the
  same day, those steps taking 0.0 minutes in 38 runs (2026-12-03).
- **Nothing is held.** No state blocks an item behind another's review: an unaccepted item is reworked in its own loop
  and the round's review judges it. A fork is as wide as its items; the budget and the fleets' sessions
  (`common/polling.py` `host_sessions`) are the only bounds.
- Proof of a change to a graph is a run: show the generated definition and the execution's start and end times.

# Round Rules Policy

- **One module decides a round.** What a build round decides after its work is measured and reviewed (delivered, the
  next round's items, or a question to an approver) is `workers/common/round_rules.py`, a pure function. `swarm_round`
  gathers its inputs and applies its decision; nothing else decides.
- **Every red is answered:** a lead item that names it (`fixes`, or its id in the item), a check the lead settles
  itself in its review (one it retires, or one whose own script it changed: the next measurement runs it), or an
  item the harness hands out. A lead item is not built only when a check it names was red at the review and all it
  names are green after it; an item whose checks were green all along is work the lead found beside the checks, and is
  kept: run 818d5085 dropped the item for two failing unit tests no check ran, and was delivered with them failing
  until its gate found them (2026-12-03). A check the lead had fixed was handed out as `red-conductor` in rounds 12 and 13 of run
  9ba7a2cf, to an agent that may not edit a check (2026-12-03). Reds are grouped (screens by route, checks by area), the least handed out first; a group
  handed out again goes one rung up. Screen items blocked journey reds in 9e3d4d7d, and the same 8 screens went out six
  rounds running.
- **Nobody is ever stuck because of funding (the person's rule, 2026-12-04).** Work the money left does not pay for
  waits in its round, and a person is asked for what it lacks the moment it waits; money that comes (a grant, or what
  an item that finished under its reservation gives back) starts it at once, in the same round, while the rest of the
  run carries on. A round waits for the answer only when none of the work left can be paid for; a no ends the run with
  what it has. A budget request no work waits on any more is withdrawn. Run 0dbf51c8 left 13 items waiting until
  its round ended, with $75 its person had added during the round unused. The same holds in QA and product rounds.
- **A person is asked about rounds only when the run is stuck.** Planned items still open (never started) are in the
  next round's graph: the run carries on with them and asks nobody. A check the lead retires
  is no longer a check: with the rest green and no more work named, the run is delivered in that round. Run 5a80e3ac
  asked for budget at $2.84 of $60 and for "rounds" at round 1 of 8 and round 3 of 14, with 117 of 118 checks green and
  the 118th retired by its lead (2026-12-03).
- **A run never ends INCOMPLETE with work left.** Out of rounds or money with work left, it asks an approver for more
  (a `rounds` or `budget` request) and waits; it ends without delivering only on the approver's no. No round runs with
  nothing to do, and no round's work starts past what was approved.
- **The same holds for every workflow's rounds, not only the build's.** A product run out of rounds or money with work
  left (screens that are not yet the build's contract, work a person reopened) asks an approver and carries on
  (`swarm/product.py` `product_round`); each workflow's round passes its real `delivered` to its finish and output, and
  a run whose verdict is INCOMPLETE can be continued from the console. A round's kind is read from its items when its
  step is not told (`swarm/tasks.py` `round_flow`). Product run bf20759d handed out its screen fix in rounds 2 and 3,
  whose dispatch took the round for a build's and dropped the item as QA's work for the word "screens", and it ended
  INCOMPLETE with $78 unspent (2026-12-04).
- **The rules are model-checked, and the module is replayed against the model.** `formal/rounds/.cc/spec/Rounds.tla`
  proves `DeliveredIsAllGreen`, `NeverIncompleteWithWork`, `NoEmptyRound`, `SpendWithinApproved`,
  `EveryRedAnswered` and `AsksOnlyWhenStuck` in every state, with a caught mutant for each, and every trace is replayed against the real
  module (`formal/rounds/adapter.py`). A change to a rule changes the model and the module together and passes
  `make prove-rounds` before it lands.

# Swarm Human-Role Policy

- Humans are passive actors in the agent swarm (`swarm`, `swarm_item` and anything they start): they monitor, give feedback, and can stop an agent or terminate a run. They approve nothing but permission requests (below).
- No swarm workflow may contain a `WAIT` task, a human-approval gate, or a `humanAvailable`-style input that makes progress depend on a human answer. Every decision the swarm faces is made by the swarm itself: the lead decides the plan and the checks, a reviewer accepts each item, the architect breaks ties (`board decide`), and the round review decides what is delivered.
- A decision an agent asks for about one of the lead architect's own files (a check, the spec, the seams:
  `common/permissions.py` `LEAD_FILES`) is the lead's, never an approver's: the policy answers it and nothing waits.
- The one exception: a **permission request** (docs/PERMISSIONS.md). When an agent is refused something the work needs — a sandbox write, a network host, a decision outside its authority — and the run's history, the repository's standing grants and the policy cannot settle it, the run waits for an approver instead of retrying. The approver is a person or another agent, deciding through the console API (`POST /api/permissions/decide`) or, for a person, by a WhatsApp reply that reaches the same function (docs/WHATSAPP.md). The same request is never asked twice.
- Escalations are notices for awareness, not requests for decisions. Human feedback (a plain-language message, a nudge, a stop, a reopen, a constraint lift/replace) is advisory input the team takes at its next tool boundary or dispatch; it never unblocks anything because nothing is ever blocked on a human.
- Enforcement: `workers/tests/test_swarm_human_role.py::test_swarm_workflows_never_wait_for_a_human` fails if a swarm workflow gains a `WAIT` or a `humanAvailable` input.

# Conductor Workflow Version Policy

This repository does not use workflow versioning. There is exactly one version of every
workflow -- version 1 -- on disk and on the server.

- Every workflow definition in this repository must use `"version": 1`.
- Update workflow version 1 in place. Do not create, register, or recommend a new workflow version. "Bump the version" is never the answer to a definition change, a breaking change, or a migration.
- Never pass a version when starting a workflow: no `?version=` on `POST /workflow/{name}`, no `version` in a `startWorkflowRequest`, `START_WORKFLOW` task, or `subWorkflowParam` (static or dynamically generated). The server starts the version it has registered.
- Keep exactly one registered definition per workflow name: version 1. A registered v2 or higher is a defect to delete, not a definition to maintain.

Why one registered version is strict rather than stylistic: an unversioned start runs the
**highest** registered version, so a single obsolete definition left on the server silently
replaces the local one for every launch, and the run's input is merged with the obsolete
`inputTemplate`. A stale v2 of an earlier workflow that never wired `repoUrl` shadowed the
current v1 for weeks and failed every clone-from-GitHub run with "requires repoPath or repoUrl",
while the definition on disk was correct the whole time.

How it is kept that way:

- `workers/register.sh` does not gate registration on task types, versions, or task
  definitions. After registering it deletes every registered version other than the local one,
  keeping any version that still has a `RUNNING`/`PAUSED` execution.
- Pinning a version at start time is not a substitute: a pinned start 404s whenever the
  registered version differs, while the cleanup above already guarantees the unversioned
  start resolves to v1.

See `docs/workflow-versioning.md` for the deployment procedure.

# Conductor Timeout Policy

- Do not add or recommend workflow-level or task-definition timeouts.
- A zero or unset timeout is intentional in this repository and must not be reported as a review finding.
- Handle missing or unavailable workers separately through worker registration, queue monitoring, and operational diagnostics; do not use timeouts as the remedy.
- Do not add hidden execution deadlines in Python, shell, HTTP clients, subprocess helpers, workers, or the console. Commands and requests run until they complete or the user explicitly cancels them.
- Do not add `timeout`, `timeout_s`, `timeout_seconds`, `asyncio.wait_for`, shell `timeout`, curl `--max-time`/`--connect-timeout`, or equivalent deadline mechanisms to execution paths.
- Queue polling intervals, retry backoff, token-expiration timestamps, and UI notification display durations are not execution deadlines. They may control when to poll again or how long presentation remains visible, but must never abort running work.
- A batch-poll request's wait for its response is a polling interval, not a deadline: the server answers within its own long-poll timeout, so `common/polling.py` bounds the wait to that timeout plus a grace period and the SDK simply polls again. Without it a lost response parks the task type's only poller in `recv` forever while its queue fills (coding_agent poller, 2026-11-07). The bound covers the poll call only; task execution, lease renewal and result updates carry none.
- Every active worker task must hold the platform's idle-sleep inhibition assertion for its full execution. Lease renewal cannot protect a task while its worker process is suspended; prevent idle sleep instead of adding a longer deadline.

# JQ Usage Policy

- JQ is considered harmful in this repository. A `JSON_JQ_TRANSFORM` is brittle, fails on edge cases that are hard to reproduce and hard to fix, and a throwing expression ends the whole workflow `FAILED`. This is measured, not theoretical: an unprotected throwing JQ task fails its workflow, while the same task marked `optional: true` completes.
- Treat JQ as an extreme exception, not the norm. Do not reach for a `JSON_JQ_TRANSFORM` because it is convenient.
- Prefer, in this order: compute the value in a worker task and return it as structured output; use `SET_VARIABLE` to carry state; use a `SWITCH` to route. A `SWITCH` routes rather than executes and cannot fail, which makes it strictly safer than a JQ expression that computes the same decision.
- When a JQ task is genuinely unavoidable, it must be `optional: true`, and every input it reads must be type-guarded (`(.x | type) == "string"`) and blank-guarded (`gsub("[[:space:]]"; "")`) so a null or missing upstream value cannot throw.
- Every JQ expression carries a mandatory cost: three fixture cases, one in each of `workers/tests/fixtures/jq_conductor_{cases,adversarial_cases,third_pass_cases}.json`. That cost is a deliberate deterrent. Adding a JQ task is a decision to be justified, and removing one is an improvement.
- New workflows should aim for zero JQ tasks. Reducing the JQ count in an existing workflow is a welcome change on its own.
- This repository holds itself to zero registered `JSON_JQ_TRANSFORM` tasks across every workflow. Do not reintroduce one; extend an existing pure-logic module (such as `common/gate_decision.py` or `common/pr_review.py`) and add a thin `@worker_task` wrapper instead.

# Postgres Policy

- PostgreSQL is the factory default (`FACTORY_PG_DSN`, otherwise the existing `SWARM_BLACKBOARD_PG_DSN`, otherwise `postgresql://localhost/software_factory`). Offline tests explicitly select `FACTORY_STORAGE=files`; they must never reach the operator's database or usage ledger. This does not change generated app defaults.
- A store that can live in Postgres keeps both paths working and behaving the same: the same keys, the
  same bytes, the same reads. Today that is the blackboard (`SWARM_BLACKBOARD_PG_DSN`) and the learnings
  board (`SWARM_LEARNINGS_PG_DSN`).
- Each store has a copy tool from files to Postgres, exact and re-runnable (keys already there are left alone):
  `make board-postgres DSN=…` (`blackboard.to_postgres`) and `make learnings-postgres DSN=…`. Workers on several
  machines, or a console on another machine, need both stores in one shared Postgres (docs/workers.md).
- Both paths are tested, and a change to a store runs both: `make test` (the file paths; fixtures remove
  the Postgres settings) and `make test-pg` (the same suite with the Postgres tests on).
- A test that needs a real Postgres reads `SWARM_TEST_PG_DSN` and is skipped only when it is unset. A new
  Postgres code path comes with such a test and with a test of the same behaviour on files.
- A Postgres outage is reported by its mechanism, never papered over by quietly reading files instead:
  the two stores would then disagree.
- Enforcement: `workers/tests/test_swarm_retrospective.py::test_the_learnings_work_with_no_postgres_at_all`
  (files, with the driver unimportable), `::test_the_learnings_view_shows_what_runs_read` and
  `workers/tests/test_blackboard.py::test_postgres_backend_contract` (Postgres).

# Repository Command Runtime Policy

- Every production child process must use `workers/common/exec.py`, `workers/common/check_execution.py`, or explicitly pass `check_execution.inherited_environment()`.
- Do not add a raw `subprocess.run`, `subprocess.Popen`, `os.system`, or equivalent command-launch path that bypasses the shared runtime environment.
- The shared worker contract covers Java; Go; Python (`python` and `python3`); Ruby (`ruby`, `bundle`, and `rake`); and TypeScript through Node, npm, and npx in both inherited and isolated verification environments.
- Use the repository-pinned TypeScript compiler through npm/npx. Do not depend on or install an unpinned global `tsc`.

# Pull Request Description Policy

- Every harness-created or reused pull request body must contain exactly one section: `## Summary` followed by one concise paragraph of at most 500 characters.
- Do not add verification reports, subtask lists, warnings, issue-closing directives, automation markers, cost data, or other sections to a pull request body.
- All PR-producing workflows must route through `pr_create`; do not call GitHub PR creation directly.
- For issue-backed workflows, when `.github/ISSUE_TEMPLATE` exists, use the first substantive primary description field from the filled issue as the summary and discard all remaining template fields.
- Never use `gh pr create --fill`; it can reintroduce repository template sections outside the canonical summary.

# Pull Request Review Policy

- A clean `pr_review` result is exactly `LGTM`, contains no inline comments, and is submitted as a GitHub `APPROVE` review.
- Review comments must request a concrete change. Do not publish praise, diff narration, restatements, optional polish, nits, or conversational filler.
- At `pr_review`'s review gate, Approve posts `LGTM` plus only the selected inline comments and approves the PR; Request changes posts the approver's feedback as `REQUEST_CHANGES` without approval; leaving the WAIT task open publishes nothing.
- Human Request changes feedback is final publication content for that decision. Do not ask an agent to rewrite the review and do not open another review-approval loop.

# Failure Terminology Policy

- Never use vague labels for workflow defects. Name the concrete failure mechanism.
- Name the concrete failure instead: invalid task wiring, mismatched input/output shape, incorrect repair scope, incorrect control flow, lost output, or another precise mechanism supported by execution evidence.
- Reports must identify the producer, consumer, actual value or state, expected value or state, and resulting workflow behavior. Do not hide the mechanism behind generic terminology.
- This applies everywhere: agent responses, workflow output, task output, console text, logs, code comments, documentation, and review summaries.

# Local diagnostics

- `make test` is available for local diagnosis. Follow the definition of done above for verification.
- `make test-pg` is the same suite with the Postgres tests on; a change to a store runs both (Postgres Policy).
- `pyproject.toml`'s `testpaths` names both test roots, so a bare `pytest` also collects
  `workers/tests` (whose conftest puts `workers/` on `sys.path`) and runs the same suite.
