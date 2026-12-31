# Build v2 with `swarm_coder`

## Workflow contract

The version 1 build workflow plans the work, breaks it into tasks and runs them. Execution is a loop with a dependency graph inside it.

1. The architect breaks the accepted plan into small, detailed tasks, such as one schema, one store, one endpoint or one page. One session per workstream does this, all at the same time. These tasks are what the board and the dependency graph track.
2. All the tasks form one dependency graph.
3. Conductor walks the graph. Tasks that do not depend on each other run at the same time, and a task starts when the tasks it depends on are delivered.
4. The architect says what to build and how to test it. One coding agent builds the task, runs its tests and fixes it until they pass.
5. The coding agent reports the task delivered or not delivered. A task that is not delivered leaves a note for the architect on the board. The tasks that depend on it are skipped with a note.
6. The architect replans what is not delivered from the notes, and the loop runs again until every task is delivered.

The factory does not test, measure or review a task itself. The one thing it requires of the tasks is that they form a graph.

- **Product scope.** Reuse a product team's spec when available. For a new project, create a short product spec only when the requirements warrant one. For an existing project, update the spec only where the request changes the product contract. Respect the separate formal engineering spec setting.
- **Planning, up to three passes including the first.** The architect defines workstreams, owners, interfaces and their dependencies, and independent parts are described in parallel. One review reads the plan for correctness and coverage. A rejection revises the affected parts. After the third pass the plan runs with its open findings recorded. Planning ends the run only when there is no graph of tasks to run.
- **Execution, up to five iterations including the first.** `breakdown`, `task_parts` and `task_graph` produce the tasks and their graph. Each iteration then compiles every task that is not delivered into one Conductor subworkflow, `graph`. A task is three steps there: `_start` runs it or skips it, the coding agent session builds and tests it, and `_done` records the result.
- **Replanning.** From the second iteration on, the architect reads the notes and changes the plan before the graph is compiled: a brief, a test, a dependency, a file's owner, a split or an added task. It can reopen a delivered task or retire one, with a reason. A task it leaves alone runs again with its note. A replan that is not a graph is not applied, and the architect sees why in the next iteration.
- **Completion.** The run is delivered when every task is delivered. After the fifth iteration it ends incomplete and lists the outstanding tasks with their notes.

### Human and supervisor messages

Both loops read the run's durable messages and directives before dispatching each pass and again before committing its decision to continue, complete or end incomplete. Include messages received while parallel tasks were running. Apply existing sender authority, target, urgency and constraint lifecycle rules. A question or informational message can be acknowledged without changing the graph. A change to a requirement revises the affected tasks and evidence. Independent branches can retain their results.

Persist which messages each decision considered, the disposition of each, and the resulting plan or execution revision. A retry after a worker restart must recover that decision. Replaying a message must neither spend a pass nor dispatch the same work twice. Record the last message included at the decision boundary so messages racing with closure have an observable disposition. Messages, retries and worker restarts do not reset the three- and five-pass counters.

### When a pass limit is reached

Evaluate the final allowed pass, including applicable steering. If its acceptance criteria are satisfied, advance or deliver normally. Otherwise end the build with the verdict `INCOMPLETE` and return a summary and evidence link to the initiating caller or conversation, and expose the full report in the run view and workflow output. Report the phase and pass count, what changed on each pass, delivered work and its revision, outstanding tasks and their notes, relevant messages and their effect, and the concrete action and owner needed to continue. Link each finding to its task and evidence. Preserve the partial work for an explicit follow-up.

## Execution order

```mermaid
flowchart TD
    A[Assess and plan] --> B[Architect breaks every workstream into tasks, in parallel]
    B --> G[One dependency graph of tasks]
    G --> C[Each task: one coding agent builds, tests and fixes it]
    C -->|Delivered| D[Its dependents start]
    C -->|Not delivered| N[Note for the architect, dependents skipped]
    D --> O{Every task delivered?}
    N --> O
    O -->|No| R[Architect replans from the notes]
    R --> G
    O -->|Yes| F[Git handoff and configured delivery]
    O -->|No, after five iterations| U[INCOMPLETE with the notes]
```

A graph whose dependencies nested forks cannot express runs its tasks as branches of one fork, and each branch waits for its own prerequisites.

The intake, repository setup, permission, budget, publication, CI and retrospective steps surround these loops. CI follow-up builds inherit the number of execution passes already used.

## Live evaluations

Run `PYTHONPATH=workers workers/.venv/bin/python scripts/prove_coder_passes.py` with the
existing fleet's environment. It takes the two loops from the registered workflow definition,
gives each an unresolved decision, and checks the terminal verdict and durable history for
all three planning passes and all five execution iterations, including the notes for a failed item and its skipped dependent. It also replays a failed chain `a → x → y, z`: an incomplete replan is returned once with its problem, the corrected replan is accepted, and the next iteration's graph re-adds the whole chain with an attempt loop on each item. Run `scripts/prove_build_contract.py` in the same environment to exercise integration admission and a passing and a failing assembled check, whose owner returns to the architect. For a full build, start a small project
through Build, follow its work graph, and exercise the program at the commit reported by delivery.
To check a graph correction against a previous execution, use the same script with
`--replay-planning RUN_ID --pass-number N`. On the fleet that holds the saved plan, it schedules
the planning dispatcher with sample human and supervisor messages and reports which independent
component assignments it emits alongside the correction.

Use the domain of your existing local fleet. The scripts run real Conductor tasks. The registration evaluation also requires a local Conductor API and temporary access to its metadata. It registers uniquely named task and workflow definitions, reads them back and removes them.

The storefront scheduling evaluation uses ten controllable tasks to check all nineteen declared
dependencies against the server. It holds catalog open while cart, orders and the frontend
progress. The database evaluation needs npm and uses the bundled web templates. The receipt
evaluator checks the worker domain, real overlap, integration dependencies and the delivered CLI
from a completed Receipt Rollup run. Supply your own local domain and receipt execution ID.

```sh
export WORKER_DOMAIN=your-worker-domain
export PYTHONPATH=workers
workers/.venv/bin/python docs/proposals/swarm_coder/prove_graph.py
workers/.venv/bin/python scripts/prove_coder_discovery.py
workers/.venv/bin/python scripts/prove_template_registration.py
workers/.venv/bin/python docs/proposals/swarm_coder/verify_receipt_run.py "$RECEIPT_RUN_ID"
```
