# Deterministic execution across the factory

**Execution contract.** This extends the [Build check and review loop](swarm_coder/CHECK_LOOP.md)
to Build, QA, Product, PR Review and Chores. It defines a decision rule inside the existing
Conductor graphs. The bounded models describe the target. The implementation uses the existing
tasks, budget and permission paths.

[Dispatch](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/execution.py) records a claim before worker-issued model
requests and protected publication actions. Ambiguous effects require reconciliation. Review
submission binds the inspected commit, verdict and marked request to one destination. A lost
reply can be reconciled against the author's matching remote review. [Build](../WORKSTREAM_RECOVERY.md)
uses workstream tickets and separately recorded check observations. [QA](../QA_EVIDENCE.md)
stores worker receipts outside the checkout. Product tracks unresolved assignments and
Chores distinguishes mandatory execution from optional verification.

These controls apply to the worker entry points. A file lock coordinates processes with the
same factory state directory. It provides no cross-host fencing across independent state
directories. The models do not establish isolation against arbitrary programs with the
worker's OS credentials, provider billing guarantees or a transaction spanning a remote
API and local state.

**The same recorded facts and policy must yield the same authorized next actions.** An agent
can propose an explanation, test, patch, finding or plan. The engine determines what happened,
what remains open, what can run, who can act and whether an action can be repeated. A model
response, task completion or elapsed time alone cannot authorize another paid attempt.

## Decisions to review

1. **What warrants another paid attempt?** Require a witnessed difference in the remaining
   work. An agent may identify a gap. A second pass at an identical assignment needs new
   evidence. Hold ambiguous cases with an owner instead of giving them another name.
2. **What if the engine cannot verify an outcome?** Preserve useful partial work. Hold only
   the affected operation or report a gap where the workflow permits it. Never guess success.
3. **What if a remote write may already have happened?** Reserve its exposure and reconcile.
   The trade-off is an explicit wait when a provider cannot tell us what it did.
4. **Which decisions stay subjective?** Keep product quality, prioritization and engineering
   judgment with the assigned roles. Enforce the scope, evidence and authority of those
   decisions mechanically.

## A concrete failure

A shared package has been written. Its required test cannot start because its runner is
absent from the verification workspace. The release says `accepted=false, again=false`.

| Event | Engine decision | Evidence needed next |
| --- | --- | --- |
| The runner never started | Preserve the implementation. Keep the test open. Authorize zero coding retries. | Identify the missing prerequisite in the actual execution environment. |
| A setup recipe is permitted | Claim it once for that environment. Share the prepared output with compatible consumers. | Verify the runner and inputs in the isolated copy that will execute the test. |
| Another worker retries the task or permission arrives | Join the existing action or inspect its result. A grant allows the operation. | Successful readiness observation. |
| Readiness changes from unavailable to available | Run the affected check even if Git is unchanged. | Receipt for the required case. |
| The case passes | Release eligible consumers. | Current evidence on their actual inputs. |
| The case instead demonstrates a mismatch | Authorize one targeted repair for the demonstrated failure. | Run the affected case on the repaired candidate. |
| The same mismatch persists | Use one focused diagnosis if still available. Then hold without spending if it yields no new route. | A verified correction, different cause, new counterexample or relevant external change. |

The absence of acceptance is never a retry command. A known prerequisite problem does not
need another model call to identify the owner. The original missed transition was a loop
on `!accepted`. The [current Build routing](../WORKSTREAM_RECOVERY.md) already separates
repair and recovery. This proposal also covers the evidence feeding that decision, repeated
review objections and actions outside Build.

## 1. Authority and execution boundary

| Actor | May decide | Cannot establish by assertion |
| --- | --- | --- |
| User and existing policy | Scope, permissions, budget, release target and any required publication decision | That a test ran, a dependency is healthy or a remote write succeeded |
| Architect or workflow lead | Required behavior, meaningful cases, ownership, dependencies and proposed corrections | Permission, runner outcome, eligibility for another round or proof of its own plan |
| Implementer, researcher, reviewer | Code, executable tests, analysis, product judgment and evidence-backed findings | A weaker acceptance condition, a hidden retry, an unrequested write or a spending grant |
| Engine and trusted adapters | Validate plans, bind observations, schedule eligible actions, enforce grants, reconcile results and project status | Product intent, subjective quality or unseen provider state |
| Conductor | Durable task history, dependencies, retries, callbacks and resumption | That a retried task deserves a new external operation |

Use the same decision at every entry point, including console, API, CLI, A2A, scheduled work,
continuations, child workflows and recovery after a restart. A backend advertises capabilities
for the actual worker, sandbox, checkout and network path. A successful probe elsewhere grants
nothing here. If a backend cannot isolate a required operation, return a capability gap through
the normal permission or recovery path. Never silently move to a more privileged execution mode.

**Enforcement prerequisite.** Prompts alone cannot enforce this contract. The engine must own
credentials and mediate protected effects, independent paid sessions, budget debits and authoritative
receipts. Agent tools may edit an assigned workspace and run permitted local experiments.
Those experiments cannot silently discharge an obligation. A project that can write its own
result file cannot authenticate itself by echoing a supplied attempt ID. The host must bind
observations to what it launched and validate the adapter's evidence outside project write access.
Opaque tools able to bypass these controls remain outside the guarantee. Mark such paths
unsupported for the affected operation until they can enforce it.

## 2. What must be durable

Store these logical records using existing run, task and evidence storage where possible.
They describe required information, not a new service or a table per row.

| Record | Stable fields and purpose |
| --- | --- |
| Contract | Tenant, repository identity, run lineage, workflow and mode, authorized scope, required and optional obligations, acceptance rules, allowed effects, policy and adapter versions. Freeze before dispatch. |
| Obligation | Stable requirement and case ID, owner, expected observation, selector or artifact, dependencies, input boundary and how a missing result is handled. Preserve replaced obligations and their disposition. |
| Action | Stable purpose, scope and semantic cause, claim, owner generation, state, reservation, provider request ID when available, and whether replay is safe. An attempt identifies one execution of this action. |
| Observation | Origin and trust level, attempt, candidate, effective input identity, service generation, phase, selected and executed targets, expected and observed results, terminal status and references to retained evidence. |
| Decision | Contract version, event sequence, relevant observation IDs, active blockers, previous claims, ordered explanation, allowed actions, owner and wake condition. Persist before dispatch. |
| Effect | Logical destination and payload, reviewed head or expected prior value, authority, durable send claim, remote receipt or unknown disposition, cost settlement and publication revision. |

Keep four identities distinct.

- **Intent** identifies the requested operation. Redelivery of the same launch key joins the same
  run. A user-requested new job gets a new intent. An internal retry cannot create one.
- **Execution inputs** include the consumed source and fixtures, selector, check definition,
  dependency and tool versions, relevant environment, target, authorization context and
  prerequisite outputs. A service generation, credential scope or restored dependency can
  change without an edit. An unrelated edit need not invalidate a compatible result.
- **Paid work** follows the original obligation and demonstrated cause across worktrees,
  attempts, models, agents, revisions and internal delegation. A narrowed remaining set of
  failures can justify targeted work under the [Build rules](swarm_coder/CHECK_LOOP.md).
  Rebundling, renaming or alternating A → B → A cannot erase the individual histories.
- **External effect** identifies one intended change to one destination. A new transport
  attempt, different formatting or worker restart cannot mint new authority for it.

Keep evidence scoped to its tenant, repository and visibility. Bind secrets by opaque version
and scope. Exclude secret values from identities, reports, prompts and logs. If the engine
cannot establish equivalence, require a fresh observation. If it cannot establish that
a paid action is distinct, reconcile the prior claim first.

## 3. Decision procedure

For a committed event prefix `E` and versioned policy `P`, compute state `S = fold(P, E)`.
Compute `decide(P, S)` without reading the wall clock, network, filesystem, live model or mutable
settings. A probe, timeout, grant, cancellation, cost update or review is a recorded input.
Persist a policy migration as an explicit event with old and new identities. A worker unable
to interpret an active contract must preserve the work and report the incompatibility.

1. **Validate and fold.** Verify attribution, scope, generation and schema. Identical deliveries
   count once. Conflicting payloads for the same attempt quarantine that obligation. Keep stale
   results for audit. An old worker may settle its actual cost but cannot update current evidence.
2. **Establish intent per obligation.** Use the table below. A new assignment starts once from
   an approved plan. These rules govern subsequent observations and corrections.
3. **Combine obligations.** Preserve every finding and blocker. Resolve common blockers once
   before paying to repair affected work. Only accepted predecessors release their actual
   consumers. Independent branches remain eligible. A task waiting for a condition names the
   producer that can satisfy it. Reject cycles, missing owners and dependencies on unreachable
   downstream reviews before dispatch.
4. **Apply authority at the action boundary.** For an uncertain previous effect, reconcile only.
   Then honor cancellation, access and budget in that order. Keep all blockers visible even when
   one determines the next action. A denied grant forbids that operation. A pending grant waits.
   No additional action on a cancelled run is permitted except safe cleanup and reconciliation.
5. **Claim atomically.** Revalidate the decision against current versions, predecessor evidence,
   grants, owner generation and the run's total budget. Commit the unique claim and reservation
   together. A losing claimant joins or recomputes. A stale observation never wins by arriving last.
6. **Dispatch the eligible set.** Conductor owns graph scheduling. If capacity or funds cannot
   cover the set, use recorded priority, then oldest eligibility sequence and stable obligation
   ID. Record the admitted subset. An unrelated slow branch never adds a dependency.

Concurrent independent receipts must fold to the same state in any order. Requests that compete
for funds or change authority require a recorded commit order. Replay uses that order. No claim
is made that different external event orders, model answers or runtimes give identical builds.

### Observation to next intent

| Current observation | Next intent | Restriction |
| --- | --- | --- |
| Required result proved | Satisfy this obligation | Whole-run acceptance still belongs to the workflow. |
| Demonstrated mismatch | Use the workflow rule in section 5 | A setup failure cannot count as a demonstrated application mismatch. |
| Known missing prerequisite | Recover with an authorized recipe or wait for the owner | One operation per effective condition. A failed recovery parks until evidence changes. |
| Missing, skipped, untyped or disputed evidence | Establish the missing fact, correct the check or request a focused diagnosis | No pass and no implementation retry. Preserve the original obligation. |
| Conflicting receipts for one attempt | Quarantine and reconcile the original execution | Never use majority vote or the last writer. |
| Changed inputs or stale proof | Refresh only affected evidence | A recheck does not buy another coding session. |
| Result of an external operation unknown | Reconcile using its original identity | Silence, lease expiry and missing output cannot authorize a resend. |

A fresh demonstrated defect earns one scoped repair. A recurring defect earns one focused
diagnosis when the engine has no deterministic route left. A diagnosis must provide a testable
distinction, a corrected prerequisite or an evidence-backed change of scope or ownership.
Without that, show **Blocked — no progress**. Report the case, responsible owner, attempted
remedies, cost, withheld action and exact observable event that can wake it. Notify the
supervisor. A timer may trigger a cheap probe. It cannot reset a spent action. A restored
prerequisite wakes verification before any repair. Apply the same rule to malformed plans,
repeated invalid structured output, circular reviewer objections and repeated diagnoses.

There is no new turn cap, retry count, session budget or human gate. A genuinely new obligation
or cause needs independent support. A sequence of genuinely new causes is still subject to
the one run budget. Detecting semantic equivalence remains an adapter and review obligation.

**Require progress even when the action costs nothing.** A budget cannot stop an endless
setup, test or replan cycle. Claim each substantive recheck once per obligation, effective
inputs and verified trigger. Join an in-flight attempt or reuse a valid receipt. Duplicate
callbacks, repeated log lines, fresh worktree names and a service alternating between the
same states cannot authorize another full setup. Monitor availability with bounded probes
and backoff. Report persistent instability to its owner. Resume the affected check when the
declared readiness condition holds for its required stability window. An intentional
reliability sample needs its own declared purpose and identity before it runs.

## 4. Lifecycle and recovery

These are logical states of an obligation. They do not require new Conductor task types,
an extra workflow level or a second scheduler.

| State | Event and guard | Durable next state |
| --- | --- | --- |
| Planned | Scope, owner, evidence rule and dependencies are valid | Eligible if inputs are available, otherwise waiting with reasons |
| Eligible | Atomic admission succeeds | Claimed with action ID, reserved amount and current worker generation |
| Claimed | Final authority check succeeds | Running with the dispatch record persisted before contacting the provider |
| Running | Receipt is complete and trusted | Observed. Settle actual spend, fold evidence and compute the next intent. |
| Running | Worker disappears or response is ambiguous | Reconciling. Preserve the claim, exposure and owned resources. |
| Reconciling | Existing receipt found, definitive nonexecution established, or outcome cannot be established | Record the result, return to admission if explicitly safe, or hold with uncertainty visible |
| Observed | All local requirements are satisfied | Accepted for these inputs. Release only matching consumers. |
| Observed | Specific recovery or correction is eligible | Schedule just that action and preserve unaffected evidence. |
| Waiting or held | One recorded condition changes | Recompute every guard. Stay held if any blocker remains. |
| Accepted | A consumed input changes before handoff | Invalidate affected consumers and approval. Keep reusable evidence. |
| Any open state | Cancellation or supersession | Fence obsolete writers. Stop new dispatch. Reconcile existing effects, settle cost and clean up owned resources. |

**Plan and prepare.** The architect describes the scenarios and graph. The engine resolves
compatible preparation once per input identity, including the execution image and dependency
lock. Producers publish immutable outputs. Consumers use private writable state. A source-only
QA charter does not need a browser, database or web server merely because the repository has
one. A required integration gets its own node after its actual producers. Do not insert a
global retest, speculative integration, mandatory red-test phase or extra review pass.
Use the existing three logical levels of run, revision graph and workstream.

**Start and stop.** Declare the readiness predicate before starting each required dependency.
Allocate dynamic test ports with the shared allocator. Bind probes to the actual execution
namespace and owned process or container generation. Verify service identity before and after
the probe. A dedicated HTTP health check requires the declared response, normally 2xx. A generic
application reachability URL follows its [launch contract](../APP_LAUNCH.md). TCP, container
health, a fresh log marker paired with the live process or a stable PID may suffice when explicitly
appropriate. A running PID cannot replace a required HTTP check. No usable probe means a gap.
A successful launcher exit, elapsed time and the age of a cache record prove no health.

Observe progress and startup deadlines using the [existing runtime rules](../RUNTIME_SAFETY.md).
Recover a bind collision on fresh ports and update every client, callback and proxy. A crashed
launcher gives failure evidence. A detached daemon can become ready after its launcher returns.
Recheck health on reuse. Invalidate the old generation on loss of readiness. Teardown verifies
ownership again, preserves unrelated listeners, and releases leases after the last consumer.
A cleanup failure has its own owner. It cannot erase a real failed assertion or certify a
contaminated subsequent check.

**Execute and observe.** Record setup, discovery, body, comparison and teardown separately.
Require the exact selector or declared inventory. An empty selection, skipped case, untyped
exception or misleading log line cannot authorize coding. A compiler, exact command, research
artifact and test have different success predicates. A finite command may require an exit
status. That status alone proves neither service readiness nor test coverage. If all the
caller requested was an exact command, record its actual outcome even when it fails.

**Recover.** A blocked developer tool follows the normal permission and installation path.
A grant changes authority. Verify availability before resuming. Subscribe to the concrete
resource, permission, cost or input change before yielding, then reread its version to avoid
losing a wake-up. Deduplicate callbacks and reconcile missed notifications against durable
state. A hold consumes no model session or poller slot. Keep the parent alive when its contract
requires resumption. If a report can close with gaps, project them explicitly. Do not turn a
waiting task into a successful one to clear a queue.

## 5. Each workflow keeps its own outcome

| Workflow | Evidence and authorized correction | Completion and external effects |
| --- | --- | --- |
| [Build](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/workflows/swarm_coder.json) | Owner implements and tests. A witnessed defect may authorize a scoped repair. A corrected check must preserve the requirement. The architect reviews the combined evidence in bulk. | Require all current obligations and matching approval on the combined candidate. Separate local handoff, push, PR and required CI. Recheck identities at each boundary. |
| [QA](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/workflows/qa.json) | Testers can write and correct tests in their permitted area. Product code stays read-only. Preserve supported failures, intermittent results and gaps. A fix requires a separately authorized Build. | Apply [QA evidence and verdicts](../QA_EVIDENCE.md). An investigation can finish with findings or incomplete coverage. An empty suite is never an automatic pass. |
| [Product](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/workflows/product.json) | A product owner may revise the assigned research or design artifact. Bind evidence to the question, source version and artifact. Distinguish an observation from a hypothesis or subjective judgment. | Validate assignment coverage, required screens and evidence, and unresolved objections before handoff. Product review can recommend changes. It grants no implementation or publication authority. |
| [PR Review](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/workflows/pr_review.json) | Draft findings against the checked-out head. A claim can trigger scoped investigation. A review finding grants no coding authority. | Preserve the [existing decision policy](../REVIEW.md). Bind any approval to repository, PR, exact head, event and selected payload. An absent decision stays unpublished. A moved head invalidates the draft's publication authority. |
| [Chores](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/workflows/chore.json) | Exact commands run as authorized with no model call. Assisted work remains within its declared mode. Read-only investigations stay read-only. Only authorized edits can delegate to Build. | Keep [completion and verification](../CHORES.md) distinct. A delivered edit can have an optional check blocked. A missing explicitly requested execution remains unfinished. Verify child commit and parent branch before fast-forward. |

A child inherits the scope, remaining run budget and action history relevant to its assignment.
Moving an action to another worker, agent backend, workflow, fork or model does not renew it.
An investigator's report can be complete while the underlying problem remains open.

### What a consumer sees

Record these dimensions independently and publish them from one immutable result revision.

| Dimension | Examples |
| --- | --- |
| Conductor execution | Running, completed, cancelled |
| Requested outcome | Delivered, findings reported, work unfinished, no changes |
| Verification | Passed, failed, intermittent, disputed, blocked, optional check unavailable |
| Publication | Not requested, awaiting decision, sent with receipt, outcome unknown, suppressed |

The board, timeline, notification, API, A2A response, CLI and exported report must identify
the same result revision. Show which obligation is held, which dependency an action awaits,
why another attempt was allowed or refused and what will wake it. A new projection cannot
schedule new work. Preserve the prior revision when late contradictory evidence arrives.
Flag affected decisions and reconcile any published side effects. Never rewrite a past result
silently. Only complete, attributable evidence can feed a learning. A learning can suggest
a better plan but cannot waive a check, expand authority or become evidence that a tool is
permanently unavailable.

## 6. Protect external effects and cost

A provider can apply a request and lose the reply. A Git push, PR, review, paid model call,
write-capable chore or migration can therefore outlive the worker. Conductor redelivery alone
cannot prove the external operation is safe to execute again.

1. Record a unique action intent, expected prior version and authority before any effect.
   Reserve from the shared budget atomically with claiming paid work. Aggregate child and
   provider charges once. Keep uncertain spend reserved. A budget grant can unblock admission
   but cannot erase a previously consumed action.
2. Recheck the current owner generation, cancellation, permission, target and payload at the
   send boundary. A replaced worker must lose authority to send. Use a provider-enforced
   precondition or a single fenced sender. A local check followed by an unrestricted remote
   write still has a race. If the required guarantee is unavailable, stop before sending.
3. Reuse a provider's idempotency mechanism only within its documented scope and lifetime.
   Otherwise reconcile the original identity using authoritative remote state. A timeout,
   missing URL or eventually consistent empty search is insufficient evidence of nonexecution.
   Unknown outcomes remain visible. Require a definitive negative result and fresh admission
   before any safe repeat. For an opaque irreversible command, hold rather than replay.
4. Record a late success and its cost even if the caller cancelled. Never use it to approve a
   superseded candidate. A compensating operation requires its own authority. A task heartbeat
   renews a lease. It never authorizes a second charge.

A provider without a reliable cost bound can overshoot between usage reports. Distinguish
enforced admission against the total budget from a guaranteed final invoice. Require provider
support when an absolute ceiling is mandatory. Do not introduce per-session caps or turn limits.

**Example for review.** The current [submission helper](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/github.py)
attempts a summary-only review after a submission exception. The
[submission task](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/gitops/tasks.py) receives PR state but no expected head in the
[workflow](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/workflows/pr_review.json). A definite invalid-line rejection and a
lost response need different treatment. Only a proven rejection may consider a fallback, and
only if policy authorizes the changed payload for the same head. An ambiguous response calls for
reconciliation. The code exposes this risk. No duplicate post has been established.

## 7. Where to check enforcement

These are existing decision points to compare during implementation. The proposal does not
assume their current inputs are sufficient.

| Boundary | Existing code | First counterexample to rule out |
| --- | --- | --- |
| Build release and handoff | [Classification](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/check_outcomes.py), [recovery](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/coder_recovery.py), [graph](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/coder.py), [delivery](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/delivery.py) | A successful process with every case skipped authorizes handoff, or a dependency error sends the owner back to code. |
| QA preparation and receipts | [Preparation](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/qa.py), [runner](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/qa_run.py), [evidence](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/qa_live.py) | A slow or missing UI service blocks an unrelated in-process charter. An agent-written file alone certifies coverage. |
| Product synthesis | [Assignment resolution](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/product_v2.py), [round](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/product.py) | The synthesis says complete despite a missing required artifact, or the same gap buys another full research round. |
| PR Review | [Policy and submission](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/gitops/tasks.py), [remote write](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/github.py) | A lost response triggers another post, or the approval covers a different head. |
| Chores | [Intake, verification and collection](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/chores.py), [command inventory](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/chores.py) | An unobserved command counts as executed, or a child repeats an effect already attempted by its parent. |

## 8. What is formally checked

Run `make prove-recovery` and `make prove-qa`. The new TLA+ models use the existing
[TLC driver](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/prove.py). The driver requires the intended invariant
to reject each deliberately broken variant. A parse error or timeout cannot count as proof.

| Model | What TLC explores | What a failing variant would allow |
| --- | --- | --- |
| [FactoryDecision](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/FactoryDecision.tla) | 1,728 inputs. Six modes across five workflows × six normalized observations × three action histories × all 16 combinations of cancellation, uncertainty, access and budget. Each has exactly one disposition. | Overlapping decisions, code repairs for missing tools or read-only work, a repeated repair, a false pass, a resend or an unfunded action |
| [ReceiptFold](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/ReceiptFold.tla) | 256 event subsets. Two required cases, three outcomes per attempt, a stale pass and an untrusted pass. All arrival orders and duplicate deliveries must match the batch interpretation. | Taking the last write, trusting a forged or obsolete pass, accepting partial coverage or accepting contradictory evidence |
| [EffectProtocol](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/EffectProtocol.tla) | 108 reachable states. One effect, one remaining budget unit, a competing reservation, two worker generations, optional invalidation, lost reply and a late definitive receipt. | Double submission, obsolete worker or permission, overspending, releasing uncertain spend, invented success or stale publication |

The first model checks one disposition per observation. It does not serialize independent
obligations. `satisfied` means that a single requirement has evidence. `refreshEvidence`
does not authorize replaying a side-effecting command. `recover` permits only work already
allowed by policy. The finite model abstracts permanent denial, report closure and ownership
of waits. A grant never substitutes for evidence.

The second model uses a fixed candidate and one attempt per case. Distinct authorized
attempts can legitimately disagree. Apply the owning workflow's intermittent-result policy.
Contradictions within a single attempt demand reconciliation. The third model treats the send
claim as atomic, assumes a sender that enforces worker generations, and abstracts remote
results as applied or definitely absent. Real providers may charge for a failed operation.
Keep billing and effect reconciliation separate whenever those outcomes differ.

**Progress.** With weak fairness for enabled engine transitions, the effect protocol settles
at a recorded outcome or an explicit hold, including when capacity never returns. A definitive
late receipt remains admissible. [Build](swarm_coder/CHECK_LOOP.md) separately checks the
repair and reviewer loops. [QA](../QA_EVIDENCE.md) checks execution and reporting.
[Runtime safety](../RUNTIME_SAFETY.md) covers launch decisions and port ownership.
These are bounded checks of separate models. They do not prove their composition, the truth
of arbitrary reports, semantic identity across all rephrasings, provider guarantees, or the
correctness of deployed workers. Stable evidence and finite new causes are necessary for
settlement. No model guarantees an agent eventually writes a correct patch.

## 9. Proof required before rollout

First compare decisions without dispatching them. Replay recorded observations with the
policy version that produced them. Compare the proposed decision with the actual successor,
then inject duplicate, reordered, missing and stale receipts. Preserve unknown fields as unknown.
Do not reconstruct absent evidence from prose. A disagreement needs the original observation,
the actual action, the expected action and a reason. A production adapter must expose the same
typed inputs before claiming equivalence.

| Live evaluation | Required observation |
| --- | --- |
| Missing runner, then restoration without a Git change | Zero coding retries while unavailable. Exactly one targeted recheck after verified recovery. A real assertion still reaches its owner. |
| Repeated callbacks and unstable readiness with zero model cost | No duplicate setup or test loop. Probes continue with backoff. Stable recovery releases one affected check per obligation. |
| Setup failure, no selected cases, skipped cases, misleading logs, mixed results | No invented pass or defect. Keep every affected case ID and unaffected proof. |
| Repeated objection, reworded ticket, replan, model switch, A → B → A | No repeat spend for an exhausted cause. No empty review round. New evidence wakes only the affected work. |
| Parallel branches, shared preparation, a blocked producer and an independent consumer | One compatible preparation. Unrelated work proceeds. An affected consumer cannot start on stale data. |
| Expired grant, unavailable backend, occupied port, stale service and worker restart | No privilege escalation or second fleet. Recheck the real dependency. Reclaim only owned resources. |
| Two claimants for the last funds, lost provider reply, cancellation, crash before and after sending | No duplicate charge authorization. Reconcile outstanding exposure. Never infer a safe retry from missing data. |
| PR head changes after approval, conditional write fails, or provider accepts and drops the response | No approval of a different head. Reconcile the submitted review before considering any fallback. Use an isolated test repository. |
| Product synthesis omits a required assignment, QA has findings plus gaps, optional chore check is blocked, exact command fails | Each workflow preserves its own completion rule across the board, API and downstream consumers. |
| Existing workflow resumes after policy or adapter upgrade | Pin the original contract or record a validated migration. Never reset claims, reuse incompatible proof or start a second paid operation. |

Run the matrix on the same trees and settings for each affected path. Include normal successes,
parallel work under contention, end-to-end delivery and downstream reads. Compare paid calls,
wall time and costs only for equivalent work. Record board and execution evidence privately.
Reject a rollout that achieves speed by omitting a requirement. Stop rollout on any false pass,
unapproved write or duplicate authorization. Rolling back must preserve outstanding claims,
exposure and the ability to reconcile operations started by the newer version.
