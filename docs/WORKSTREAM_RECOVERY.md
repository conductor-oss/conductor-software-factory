# Workstream handoff in `swarm_coder`

## Current execution contract

The parent `swarm_coder` owns correction decisions. Each execution pass calls one
`swarm_coder_work_graph`. Each owner submits its implementation and test evidence
to a low-effort reviewer. The child returns the combined results to the parent.
The [build workflow contract](proposals/swarm_coder/README.md) specifies the
three planning passes, five execution passes, steering and terminal reports.

| Stage | Responsibility |
|---|---|
| Plan and distribute | The architect assigns files, checks and dependencies. Shared setup supplies interfaces and workspace files. Its consumers own the checks. |
| Implement | Each eligible workstream edits its assigned files once. A previously accepted workstream can reuse its implementation when only evidence needs refreshing. |
| Test | The owner writes and runs its unit tests. A Conductor check can accept a matching receipt or run the check on the required inputs. A check marked serial runs separately. |
| Report | The worker validates results against the current inputs and records the outcome. A failed prerequisite defers consumers, including integration, without starting their agents or commands. |
| Integrate | When the plan requires wiring, the integration owner works once. Only named integration checks run. |
| Return evidence | The child returns the candidate tree, work reports, check results, missing evidence and deferred owners. |
| Review | A low-effort reviewer accepts or rejects each attempt. After three rejected attempts the item is not delivered and leaves a note for the architect. The architect replans the outstanding items in the next iteration. Delivery requires every item delivered and the planned integration checks passing. |

A completed child can report a failed check. Completion means the parent can
review the results. A deferred check cannot authorize delivery. Repeated transport
deliveries still use the dispatch receipts. A worker restart preserves the definition
bound to an execution.

An unfinished implementation starts its next attempt from its own work with the failing
output. After the last attempt it returns to the architect through its note, even when a
dependency also failed. A check-only task already scheduled by
an older graph runs its checks and returns the original completion status.
Passing tests alone cannot turn unfinished work into an accepted implementation.

In one execution, the original preparation
task completed after the worker reload. Both `cart-total` and `api-smoke` passed.
The child reported the unfinished submission and the parent assigned a correction.
Run `workers/.venv/bin/python scripts/prove_build_repositories.py` with
`WORKER_DOMAIN` set to the existing fleet to exercise registry downloads and
the isolated permission decisions.

Run `PYTHONPATH=workers workers/.venv/bin/python scripts/prove_coder_passes.py` with
the existing local worker domain to exercise both caps, the notes for a failed item and
its skipped dependents, and a replan that is corrected once and re-adds the chain.

## Historical executions with local retry loops

The remainder documents the earlier graph and its safeguards for executions
that Conductor already started. These rules describe the compatibility path.

The [recovery worker](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/coder_recovery.py) routes classified results at
preparation, session dispatch and release. The [outcome registry](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/check_outcomes.py)
defines the routing predicates. The model assumes correct classification and input identity.
[Runner evidence](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/runner_evidence.py) distinguishes a case comparison
from setup, discovery and skip reports before output is shortened. The
[check and repair contract](proposals/swarm_coder/CHECK_LOOP.md) describes the evidence
an adapter has to supply. Unrecognized failed commands remain unresolved.

A workstream can earn a pass, demonstrate a defect, or lack the evidence needed to decide.
Only a demonstrated defect with explicit retry authorization may send the same work back to
the implementer. A blocked check belongs to the actor who can unblock it. Consumers need
positive evidence that their inputs passed.

## The failing transition

The [release worker](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/tasks.py) returns `accepted`, `again` and `next`.
For `verification_blocked` it declines both acceptance and a repeat attempt. The original
[graph compiler](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/coder.py) repeated the entire body while
`release.accepted !== true`. That body starts with preparation and a coding agent. Both
preparation and release receive the original workflow item on every iteration. The final
architect review is downstream of the loop.

A single observed transition disproves the existing rule. The work report was complete,
both checks were `UNRESOLVED`, and the release returned `accepted=false, again=false`.
The next scheduled task after preparation was another coding attempt. The existing
[verification model](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/measurement/Verification.tla) checks classification and
ownership. The counterexample occurs when the **consumer** of that decision schedules work.

| Release evidence | Original loop | Required next action |
|---|---|---|
| Complete, two unresolved checks, both flags false | Start another coding attempt | Architect resolves the missing evidence |
| Dependency blocked, both flags false | Start another coding attempt | Harness restores the prerequisite |
| One pass and one unresolved check, both flags false | Start another coding attempt | Keep the pass and resolve the missing evidence |
| Assertion failed, `again=true`, `accepted=false` | Retry with the original item | Retry once for this input using `next` |
| All passed, `accepted=true`, `again=false` | Exit | Record acceptance and enable eligible consumers |

Changing the guard to `again` alone also admits a counterexample. When both flags are
false the loop exits and a normally sequenced consumer could start with zero proof.
The dependency predicate must be independent of loop completion.

## Decision contract

The boundary is a completed attempt of one check-bearing implementation or integration
workstream. Initial implementation, explicitly planned new scope, task transport retries,
final architect review, publication and QA have separate admission rules.

1. Bind every required check ID to its selector, relevant input version, prerequisites
   and attempt. Collect siblings before deciding. Keep diagnostic evidence and all IDs.
   Missing, stale, contradictory, duplicate or unbound evidence contributes `UNRESOLVED`.
   The model takes the resulting **set of outcome kinds**. It assumes the binding is sound.
2. Let `D` mean a successful work report with `done=true`, `A` mean `accepted=true`,
   `R` mean `again=true` and `S` be that outcome set. Read the booleans strictly.
   An invalid envelope goes to the architect without granting authority.
3. Apply the following predicates to fresh decisions. Separate the authority to make a
   correction from the authority to consume a result.

```text
blockers(S) = S − {PASS, ASSERTION_FAILED}
repair      = D ∧ ¬A ∧ R ∧ ASSERTION_FAILED ∈ S ∧ blockers(S) = ∅
release     = D ∧ A ∧ ¬R ∧ S = {PASS}
ready(v)    = every direct predecessor of v has accepted evidence for v's current inputs
```

| Condition, in order | Destination | Effect |
|---|---|---|
| Action already claimed | Existing action or stored result | Join or report its state without another spend |
| Blockers present | Every applicable owner below | Preserve results and hold consumers |
| `repair` | Implementer | Admit the authorized `next` item with the failure and incremented attempt |
| `release` | Accepted | Enable only consumers satisfying `ready` |
| Anything else | Architect | Resolve the incomplete or inconsistent decision |

The [outcome registry](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/check_outcomes.py) supplies the owners.
`INVALID_CHECK` goes to the check author, `DEPENDENCY_BLOCKED` and `INFRA_FAILURE` to
the harness, `PERMISSION_BLOCKED` to the normal permission path and `UNRESOLVED` to
the architect. A mixture of a blocker and an assertion retains both findings. Resolve
the blocker first, then reconsider the combined current evidence. Grouping work by
owner must preserve separate obligations.

## Progress and durable state

- Use the existing Conductor graph. Route recovery at the workstream boundary so it
  can run before the final review. Keep each check visible. Independent branches
  remain eligible while descendants of a blocked producer wait. Integration has the
  same admission rule. Final review and delivery keep their existing gates.
- Identify an action by run, stable logical obligation, action kind, responsible actor
  and effective inputs. Include the relevant source inputs, requirement, check or
  selector, prerequisite state and applicable grant or recovery evidence. For a shared
  prerequisite the obligation is the prerequisite itself. Round, task ID, worker ID,
  time, retry number, rewritten feedback and unrelated edits cannot create fresh work.
- Claim an eligible action atomically against its current version and retain its ID
  durably. Redelivery resumes that same action or returns its recorded result. Persist
  the issued item, attempt, causes, owner and evidence across restart and replan.
  A later, stale completion cannot accept newer inputs. The attempt advances once per
  newly admitted code repair. Preparation and release consume the same issued item.
- A repair or owner response must establish a relevant change before the affected
  check runs again. Reuse still-valid sibling evidence. A grant, restored dependency,
  corrected selector or changed code may enable a new check. A repeated old version
  reuses its record. Without progress, expose the hold and its owner. A later material
  change can resume the obligation. Never manufacture a pass, rerun the implementer
  on a timer or consume budget by polling a model.
- Existing permissions and the total run budget still apply. A hold is visible and
  nonterminal. This contract adds no turn cap, human review gate or new planning round.

## Dispatch in historical work graphs with local loops

Preparation issues a ticket containing the exact item, attempt, action, write scope and
input version. In these historical graphs, Conductor selects one leaf using the ticket. A check-only resume uses
`swarm_coder_resume` to attach the saved implementation result without a provider request.
Implementation and verification sessions use separate templates and permissions. This
dynamic leaf keeps the existing fork and loop depth. Current graphs assign each named
worker at compile time. Both forms check the ticket before starting a session.

Release validates the claim, selector, projected tree and set of check IDs. It returns
`again` for authorized code repairs and `recover` for other issued recovery actions. A
hold returns an in-progress task with a callback and owner information. No poller thread
or model session waits between callbacks. This also keeps already compiled loops from
advancing on a blocker. A completed release without a repeat is the acceptance boundary.

The same rule applies when the architect requests another revision. If the handoff
finds an input changed after a pass, it records the missing checks under the completed
revision. The compiler selects their owners and affected descendants. Each accepted
implementation can supply its previous report through the resume task. A dependent
whose inputs still match keeps its recorded result. A new assertion failure follows
the ordinary repair rule. New assignments and explicit changes in scope still require
implementation. A request for fresh evidence never grants permission to write code.

For example, a consumer can update a shared lockfile after the package owner passed.
Let the owner have tested version A, and the consumer version B, including the new
lockfile. The handoff on B lacks the owner's proof. The owner rechecks B. If that
passes and B is unchanged, the consumer's B receipt still applies. The two branches
require one check execution and zero new coding sessions. If the owner instead changes
code during an authorized repair, the consumer's projected inputs are evaluated again.

Check receipts preserve the tested tree and selector. During a documentation
correction, a passing sibling can be kept only for changes confined to the assigned
Markdown files under the existing measurement planner's reuse rule. The receipt keeps
the original tree in `ranOn` and records where it was revalidated in `validOn`.
Release and handoff verify that decision separately.

Targeted repairs retain the assigned IDs in `fixes`. When the only missing decision
is the executable selector, the planner requests that selector by check ID. The
original suite, QA targets and coverage stay in the plan. For Cargo, a selector must
identify a package, a single test binary and one exact case. An empty or ignored
selection cannot produce a pass.

The npm runner must come from the projected manifests. A first build can lack
a lockfile, and a later workspace may appear after the initial lock. In either
case, resolve the projected manifests in an isolated directory, disable install
scripts and preserve existing integrity values. Keep the provisional resolution
outside the checkout, keyed by run and the exact manifest and lock contents.
Prefer cached packages. A cold cache uses the existing network permission path for the
registry. Only a grant or another observed recovery permits a blocked check
to run again. Never let npx download a substitute runner after preparation fails.

A provisional pass carries the affected manifests in `unlockedWorkspaces`.
Handoff withholds `allGreen` until the project supplies the synchronized lock
and the checks prove it. The architect may name the same owned file again
without expanding the owner's permissions. The live workspace scenarios in
`scripts/prove_workstream_recovery.py` cover both absent and partial locks.

Claims and execution receipts live under the assigned domain's factory state directory
in `coder-recovery/`. Keep this directory with the domain's worktrees during a move.
A crash after starting a session but before recording its result requires reconciliation.
Automatically repeating a session without evidence of its outcome can charge twice.

## What permits another action

A receipt belongs to a particular attempt, selector and candidate. The worker records
its observation separately from the graph output. Changing a status in transit, reusing a
released ticket or scheduling a coding task with no matching assignment cannot start a
session. Earlier serialized graphs that cannot forward a ticket use the recorded workflow,
workstream, iteration and checkout to find it. A missing binding keeps the assignment open.

A new candidate can earn a new check. The same outstanding cases retain their correction
history across changes of candidate. A demonstrated mismatch has one targeted correction.
If that fails, the architect gets one diagnosis. If it produces no new route, the worker
reports the owner and holds the affected work without another paid session. An independent
branch remains eligible. Explicitly observed prerequisite recovery can authorize a targeted
recheck even if the Git tree has stayed the same.

The worker can recognize selected setup and case reports in console output. Plain build
commands can still use exit status. An unrecognized framework or a project emitting a
fabricated runner transcript lies outside the proof of adapter correctness.

## Why these transitions exclude the failure

[RecoveryPolicy.tla](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/RecoveryPolicy.tla) defines the decision.
[Routing.tla](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/Routing.tla) checks it against independent positive and
negative obligations. For the first counterexample, `¬A` is true, so the existing guard
repeats. But `R` is false and `blockers(S)` contains `UNRESOLVED`. Hence `repair` and
`release` are both false. The first fresh decision must go to the architect. Any duplicate
joins that action. The same reasoning holds for every nonempty blocker set, regardless of
the number of checks or either flag. No path from that state reaches the implementer
without a new decision satisfying `repair`.

[Claims.tla](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/Claims.tla) projects a single arbitrary action key.
Initially its issue count is zero. Only a commit for a valid, unclaimed key increments
the count and it sets the durable claim in the same transition. An intervening commit
or invalidation defeats a cached read. Restarts preserve the claim. By induction the
count for that key never exceeds one. Other keys leave this projection unchanged.
This argument requires stable keys and an atomic durable commit. It does not establish
exactly-once execution by an external provider.

[Scheduler.tla](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/Scheduler.tla) starts after an initial implementation
and check. For each new authorized repair it inserts one previously unseen key and
increments `attempts`. Every other transition preserves both. Therefore
`attempts = 1 + |issued|`. The only consumer transition requires acceptance, and
acceptance requires a current complete pass. For a fixed acyclic graph the same
predicate on each edge extends to all ancestors by induction in topological order.
A new input version must invalidate affected acceptances before scheduling consumers.

For a finite set of effective versions, each new check strictly reduces the number
of untested versions. Revisiting a tested version cannot start another check.
Under fair scheduling and eventual owner responses, the branch eventually remains
accepted or held. With no response, safety still holds and an independent branch
can finish. Eventual delivery requires a successful recovery and passing evidence.

## Reproduce the checks

Run `make prove-recovery` with the repository's normal Python and TLC prerequisites.
The command makes no Conductor requests. It checks the three current models below
and, separately, the proposed [Build loop](proposals/swarm_coder/CHECK_LOOP.md)
and [factory execution rules](proposals/FACTORY_EXECUTION.md).

| Model | Exhaustive domain or bound |
|---|---|
| Routing | All 128 subsets of seven outcome kinds, all combinations of `accepted`, `again`, `done` and prior claim. 2,048 inputs and 4,096 states including outputs |
| Scheduler | One producer, its consumer and an independent branch, six evidence cases and three effective versions including revisits. 668 reachable states |
| Claims | One arbitrary key with a racing cached read, invalidation and restart. Eight reachable states |

The command compares all 2,048 cases with the Python worker decision, checks 1,024
fresh cases against the production owner table, rejects 18
deliberately broken variants by the intended invariant and checks the three failing
examples plus two positive cases above. The bounds size the models and impose no
runtime limits.

For a read-only comparison, supply a historical **child revision** execution ID using
the configured Conductor connection. Repeat `--execution` for more revisions.

```sh
.venv-ci/bin/python formal/recovery/prove.py --execution "$REVISION_ID"
```

The [replay](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/prove.py) verifies the stored loop guard and body,
check IDs and results, release outputs and actual successor task ordering. It checks
the retry attempt handed to preparation separately. A scheduled retry counts even if
later cancelled. An interrupted or still-open tail with no known successor is excluded.
[Observed.tla](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/Observed.tla) evaluates each settled decision
independently. Later observed iterations are separate inputs, never predictions of
what would have happened after the first change. Exit 0 means compatible observations,
1 means a demonstrated violation, and 2 means the audit could not complete.

## Live verification

Use the usual registered worker domain on the same host as the scratch checkout.

```sh
workers/.venv/bin/python scripts/prove_dispatch.py
workers/.venv/bin/python scripts/prove_workstream_recovery.py
.venv-ci/bin/python formal/recovery/prove.py --candidate "$REVISION_ID"
```

The dispatch evaluation checks authorization, setup errors, skipped tests, conflict and recovery.
The workstream evaluation starts disposable Conductor executions with prewritten code and work
reports. It holds a producer while its sibling finishes, changes an unrelated file,
then supplies a real missing dependency and checks the downstream evidence. It also
exercises a static dispatch from an older graph, a replan after a shared input changes,
two deliveries competing for one claim, and handoff before and after synchronizing
an npm workspace lock. The candidate audit checks actual releases, claims, next
attempts and consumer ordering in a settled revision. Use the child ID from Conductor.
These evaluations complement the model. They cannot establish provider behavior after
an ambiguous network failure or certify an unobserved future delivery.
