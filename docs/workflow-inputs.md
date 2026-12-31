# Workflow input reference

Workflow definitions live in `workers/workflows/`. Start builds with `swarm_coder`, publish finished
work with `ship_run` and request pull request review with `pr_review`. An input is **required** when it is listed in `inputParameters`
and has no value in `inputTemplate`; every other listed input is **optional**, with the shown default.

Empty strings mean “use the normal runtime default” for that field. Model fields are blank by
default so the selected model profile can resolve them; do not replace them with a provider
default unless you are deliberately overriding the profile. `*PromptTemplateSource` records the
provenance of its companion override.

For a build, `authentication` defaults to `false`. Set it to `true` to generate a protected Django web app with local Dex and external OIDC support (see `APP_AUTH.md`). Build reads supplied product specifications in place. Without one, the architect uses the existing planning session to identify the user outcome and any consequential assumptions. Obvious tasks need only the requested output and one real invocation. Interacting rules call for concrete examples and controls through the public interface. Setup creates no product document.

The following optional policy envelope is available on **every** workflow and is listed here once
rather than repeated in every optional-parameter line below:

- `modelProfile` defaults to `""`; pass a profile name (for example,
  `anthropic-standard` or `openai-standard`) or leave it blank for the configured default. Console
  launches snapshot the user's models file in that case; raw API/CLI callers retain bundled/repository defaulting.
- `modelPolicy` defaults to `{}` and carries the selected one-file user-policy snapshot.
- `modelPolicySource`, `modelPolicySha256`, and `modelsConfig` default to `""`; they record the
  snapshot provenance and optionally select a contained repository policy path.
- `modelOverrides` defaults to `{}` for explicit structured role overrides.

Every workflow resolves this envelope before agent work. The resulting role tier is carried into
sub-workflows, dynamic forks, and scheduled children; workers record the selected profile, role,
model, and source hashes in their task output. A nonblank legacy backend/model field remains an
explicit override for that task role.

**A `repoPath` does not have to be a git repository yet.** Point any workflow at an existing
directory — empty, or holding files that were never committed — and the first step that touches it
makes it a repository: `git init`, a local identity when none is configured, and an empty base commit
that leaves the directory's own files exactly as they were (uncommitted). The agent worker does this
before it reads `HEAD` (`coding_agent` output `initializedRepo`), so a planner never fails on a fresh
directory; the swarm's first step (`repo_memory_read`) does the same. A directory inside an existing
repository belongs to that repository and is left alone, and a path that does not exist is refused,
never created. Before this, one run failed four times on `git rev-parse HEAD` in an empty
directory and ended before planning.

## Images in run descriptions

Paste a screenshot into a run description, QA focus or PR review guidance. Review the preview and remove any unwanted images before submitting.

The console accepts up to four images. It converts them to JPEG, up to 2048 pixels on the longest edge and 384 KiB combined. API clients can send the same JPEG data URLs in `values.descriptionImages`. Workers place them under `.cc-cache/description-images/` in the run checkout and exclude them from Git.

## `swarm_coder`

Supply `repoPath` and `description` or a supported `link`. Use `continueFrom` to give
the assessment the prior run and `restoreHarnessFrom` to recover the associated harness when the
published branch omits it. Existing projects are assessed even without a prior run ID.

With `specs=auto`, the [change assessment](workflows.md#build) decides whether the change needs
a specification. `none` disables specification work. `tla` and `openspec` require their respective
format. A matching specification can be preserved if the contract is unchanged. The independent
`design` setting controls design documentation. `auto` follows the assessed need, `always` writes
`design/workstreams.md`, and `none` leaves design documents alone. All modes retain executable checks.

The input defaults below are shared with historical `swarm` executions. The
[build guide](workflows.md#build) describes how `swarm_coder` schedules work and tests it.

## `swarm`

Required: none.

Optional: `descriptionImages` = `[]`; `repair` = `false` (use targeted verification for a repair run); `authentication` = `false`, `repoPath` = `""`; `description` = `""`; `link` = `""`; `base` = `""`; `publish` = `""`; `ready` = `""`; `ciRounds` = `2`; `ciRound` = `0`; `commentOnIssue` = `false`; `closesIssue` = `0`; `permissionWaitMinutes` = `0`; `branchName` = `""`; `maxRounds` = `8`; `maxWidth` = `10`; `ceilingUsd` = `60`; `specs` = `"auto"`; `design` = `"auto"`; `skills` = `""`; `publishHarnessFiles` = `false`; `restoreHarnessFrom` = `""`; `architects` = `"auto"`; `verifiers` = `"auto"`; `continueFrom` = `""`; `contextFiles` = `""` (files or folders, a list or one per line, every agent is handed in its starting pack); `mergeBranch` = `""`; `mergeStrategy` = `""`; `mobilePlatform` = `""`; `template` = `""`; `theme` = `""`.

`mergeBranch` makes the run an integration run (the console's **Resolve and merge**, docs/workflows.md): at setup the named branch of `repoPath` is merged into the run's checkout (the branch `repoPath` has checked out). A clean merge is committed; a conflicting one is left in progress: the harness settles its own files (`.cc/checks.json` and `.cc/findings.json` keep both lines' records, `.conductor-code/repo_memory.json` keeps the base's), the team resolves every other conflict, the run's first commit concludes the merge, and every measurement adds the check `merge-conflicts-resolved`, red while any git conflict marker is left in the tree. With `mergeStrategy: "ours"` (two competing builds of the same thing, the console's **Choose between two builds**), the run starts from the line the person kept (`base`) and the other is recorded as merged without any of its files (`git merge -s ours`); the team ports only what the kept line lacks.

A build takes a `link` or a local `repoPath` and a `description`. See [work from a link](WORK_FROM_LINK.md)
for supported hosts and publication rules. The default is local delivery unless an explicit github.com
link is supplied. The build accepts `requiredChecks` (local IDs), `requiredCi` (provider check names)
and `requireCi` (positive published evidence). A linked CI repair preserves its failed check names.
`ready=trigger` authorizes taking a draft out of draft before CI. The final `delivery` result covers
the local tree, the published revision and any CI repair.

### Historical `swarm` rounds

After each round's decision, `swarm_permissions` settles the permission requests the round review returned (docs/PERMISSIONS.md): by the run's earlier decisions, the repository's standing grants and the policy, else it waits for an approver deciding through `POST /api/permissions/decide`; `permissionWaitMinutes` bounds the wait (`0`: until decided). Granted paths reach the next round's sessions as `writableRoots`, granted hosts as `allowedDomains`. `skills` (`all`, `none`, names or GitHub links; blank: the worker's `CONDUCTOR_SKILLS`, else all) picks the installed skills every agent of the run is offered, the same on Claude, Codex and Antigravity: `swarm_setup` settles the list once (a link such as `https://github.com/owner/name` is fetched and the skills it holds are installed in the harness's own folder, reported in `skillsInstalled`; a name no skill folder has stops the run there; a skill over 20 MB is left out of `all` and named in `skillsLeftOut`, and refused when a role names it) and every session lists those skills in its prompt (docs/CODING_AGENT_WORKER.md §15). `skills` may also give a role its own skills and require one of it, `{"*": "all", "review": [{"name": "conductor-dev:team-review", "required": true}]}`: a required review skill runs in every item review, the lead rules on its findings at its round review (`findingRulings`), and the loop goes on until it is clean, settled, not converging or at its pass cap (§15).

`mobilePlatform` (`ios`, `android` or `both`; blank: `MOBILE_PLATFORM` in `.env`, `ios` by default) is the platform a mobile app is built and checked for, in the build and in the product team's plan (docs/STACKS.md); a platform the app already supports stays supported.

`template` (blank: none, or the one the tree already carries) is the app template the app is built on and must keep to: its scaffolding, design, dependency stack and rules (docs/APP_TEMPLATES.md). An id no template folder holds stops the run in setup.

`theme` (blank: the tree's, else the template's, else none; a product run uses `material-3`) is the UX theme the app is designed and built in (docs/UX_THEMES.md). Like `template`, it is chosen only when a project starts.

`architects` sizes the design team (`auto`, the default: the lead decides, and a small change gets no team; `1`: the lead alone; `N`: at most N-1 architects; never more than six). With a team, planning runs as: the SPLIT (`kickoff`, the lead, prompt `swarm_kickoff`): non-overlapping subsystems, what each owns, the SEAMS between them as exact signatures in `design/architecture.md`, and the spec kind; the DESIGN (one `swarm_item` per subsystem, round 0, prompt `swarm_design`, on the code role's second rung): each architect designs alone against the seams, writes a short document `design/<subsystem>.md` (at most about 6 KB) and its OpenSpec capability, and proposes its subsystem's build items and acceptance checks; a seam it cannot satisfy is a blocker for the lead, and a design its review or the harness's spec check rejects goes back to it (at most two reworks, the second a rung higher); the REVIEW (`design_review`, the lead, prompt `swarm_review_design`, low effort): gaps and overlaps, blockers decided, `.cc/design.md` written, changes to the proposals only; GAPS (`gap_dispatch`): one gap-filler architect per missing piece, when there is any; then `swarm_assemble` builds the plan from the proposals and the lead's changes, and the gate, the check authors and the rounds follow. Planning writes only `design/` and `.cc/`: the lead's and the kickoff's sessions may write nothing else, and the gate sends back a plan that changed other files. The lead's files (`design/architecture.md`, `.cc/design.md`, the spec, `.cc/checks*`, `.cc/conformance`, `.cc/findings.json`) are copied when a round starts and any change an item made to them is put back when the round's work ends, unless the lead handed the file to that item in its `owns`. Every role reads the same order of precedence: request, spec, seams, architecture, the part's document, the item's brief, notes. The run's output carries `phases`: each phase's wall minutes and the member it waited on.

The architect starts from the current request and any supplied product requirements. Those requirements
go into the existing plan, owner briefs, checks and review unchanged unless the person explicitly amends them.
A follow-up makes earlier requests available in `.cc-cache/prior-requests.md`, newest first. They supply context
for the current work. They do not authorize extra work. Future milestones stay outside the current scope.

For gaps the person left open, the architect briefly considers who will use the result, what real input
they bring, what counts as a useful outcome and how a shortcut could appear to work. For example,
a comparison command must distinguish different inputs even if its output format is correct.
The architect records assumptions, assigns the work and gives a discriminating example inside the existing
planning step. There is no extra product workflow or approval.

For an existing public contract, copy the invocation, argument names and defaults into the owner's
brief. Use the existing acceptance client to exercise real input, the exact expected result and
a nearby input that exposes a shortcut. For instance, changing a function should report its callers.
Selecting a different function with no callers should return an empty list. Keep the script path in
`file` and both observations in `scenario` in `.cc/checks.json`. When delegating a changed scenario to
an author at the same path, mark it `written: false`. A completed script needs no extra author.

The reviewer fixes defects in the item. If the correction affects protected files, the lead can
inspect the round's local diff named by `proposedPatch` in the reports and apply the valid changes.
At verification, list adopted finding IDs in the repair item's `fixes`. The worker resolves them to
the frozen checks the repair must pass.

With a design team the spec is written and checked by its authors before any plan exists: with OpenSpec each architect writes its subsystem's capability, every scenario named `<subsystem>: ...` and proven by one of its own proposed checks, and `swarm_item_release` checks that when the architect finishes (a problem sends the design back to it through the rework loop); with TLA+ the harness adds a `design-spec` architect whose model must pass TLC when it finishes. The gate after the plan (`swarm_formal`) then judges the plan against the spec: its message says when the plan does not cover the spec, and the lead adds or fixes checks; it never edits the spec.

The harness measures acceptance checks on the shared tree. Fixes first get their own targeted checks.
The architect receives outstanding failures and integration questions in `swarm_evaluate`.
Complete rounds with independent item reviews and passing evidence skip that session.

### Independent verification

The `verifiers` input controls the optional probes after a green measurement.

| Value | Effect |
| --- | --- |
| `auto` (default) | Run one probe per distinct unresolved focus, up to four. With no gaps, start none. |
| `0` | Disable optional probes. Required checks, reviews and CI remain in force. |
| `1` through `4` | Request that many probes, prioritizing risks and the lead's preferred focuses. |

A plan can supply `verification.risks`. Reviewers and the architect can also identify `risks`.
Each entry names a `focus`, the `requirement` and a specific `gap`. Use `coveredBy` only if that
check's pass fully answers the question. Leave it out for a weak assertion or an explicitly
requested independent assessment. A legacy `verification.focuses` list alone sets preferences
for a numeric count. Inspect `decide.output.questions` for the questions sent to each verifier.

```json
{"focus":"checks","requirement":"The default applies when the option is absent","gap":"The existing check reads metadata without invoking the consumer"}
```

The gate runs once, when `decide.gate` indicates a green build is ready for delivery.
`swarm_verify_fork` starts one `coding_agent` per focus with the `judge` role and `swarm_verify` prompt.
Each gets a throwaway copy of the committed tree and no board feed. A fidelity verifier sees the user's
requests and the product without the generated design, checks or Git history. Other verifiers exercise
flows across components, look for weak checks or examine security, data or performance when in scope.

The gate considers up to five findings and three notes per verifier. It records missing responses.
Up to twelve observations are reproduced. A defect requires a failing script on a clean copy.
A stronger check must pass on that tree and fail on the verifier's mutation while the named check
still passes. Exact quotes help locate the applicable request, product handoff, spec or design.
Duplicate observations merge. Distinct
defects under one requirement remain separate. Prior lead rulings in `.cc/findings.json` stand.
The gate can reconsider an automatic dismissal for a missing quote.

For a reproduced defect that quotes a complete, unqualified sentence or list item of the current
request, the gate creates a repair directly. It preserves case and operators when comparing the
text. Scope qualifications, paraphrases, historical or product documents alone and proposals to
strengthen checks go to the lead. The lead sees only those findings in `swarm_rule`, with the
saved probe under `.cc-cache/verify/<id>/`, the observed result and relevant source excerpts.
The clean copy's command uses the destination the probe will have after adoption.

The lead rules `fix`, `followup` or `reject` for each remaining finding. The switch skips the
session when no ruling is needed. `verification.automatic` lists the findings routed directly
to repair. The `swarm_gate_apply` task records
the decisions in `.cc/findings.json` and in each verifier's history. It adopts each accepted probe
under `.cc/checks/verify-<name>.*`, commits the changes and reopens work on defects within
`ceilingUsd`. The gate runs only once. The output includes `verification` with counts, fixes, adopted
checks, rejections, unresolved probes, notes and reasons for dropped findings. The final
`followUps` list includes work the lead deferred and probes that could not run.

The simple swarm. The harness provisions, fans out, measures and loops; every judgment is an agent's. `swarm_setup` makes a private clone of `repoPath` under `.cc-worktrees/swarm-<run>` on branch `<branchName>-<run>` (blank: `swarm/<words of the request>-<run>`). An architect `coding_agent` (role `design`, prompt `swarm_plan`) decides the architecture, writes the team's brief `.cc/design.md` (which design documents apply, and THE CONTRACT THE CHECKS USE), lists the acceptance checks (id, file, command, scenario, and `covers`: the OpenSpec scenarios each proves) and returns `spec` and `design`. `design` (`auto`, the default: the architect writes design documents in `design/` when the change needs them and none for a small fix; `always`; `none`) decides the documents for the project's people. `specs` (`auto`, the default: the architect chooses per request; `tla`; `openspec`; `none`) decides the spec, the coding factory's own material in `.cc/`: a TLA+ state machine in `.cc/spec/` (bounds, invariants, a fault per invariant, and a mapping onto the program's interface), or OpenSpec requirements and scenarios in `.cc/openspec/specs/<capability>/spec.md`. A spec the repository already has is revised, never replaced or dropped (a TLA+ spec in the old `design/spec/` is moved to `.cc/spec/`). The architect does not run TLC. `swarm_formal` is the gate after planning: the plan must give what the run's choices ask for, a TLA+ spec must be proven (TLC checks every invariant in every reachable state of the bounded model, every fault must break its invariant, and the state graph becomes a transition-covering trace suite), and an OpenSpec spec must be well formed with every scenario covered by a check; anything else goes back to the architect with what to fix, up to three times. See [FORMAL_SPEC_DESIGN.md](FORMAL_SPEC_DESIGN.md). Then `swarm_authoring` writes `.cc/checks.json` (the repository's existing checks stay, minus the plan's `retireChecks`, with the plan's new or changed ones) and starts, all at once on the code role's cheapest rung, one author session per new or changed check, as branches of round 1's graph beside its items (prompt `swarm_author_check`: writes the script; the round's measurement runs it) and, for a TLA+ spec without an adapter or changed by this run, one for the conformance adapter (prompt `swarm_author_adapter`). The architect's plan also splits the work into items. Each round, `swarm_dispatch` records the dependency graph and Conductor schedules
the items. The harness checks the combined tree and collects item reviews. See the
[build workflow](workflows.md) for how failures, unresolved questions, permissions and delivery work.

A `swarm` API request can set `repair: true` to require targeted local verification from its first round. CI repairs and console fixes from QA or failed deployments set this scope automatically. Each fix names check IDs in `fixes`; each check supplies a direct test selector in `fixCommand`. A missing selector reports **Test target unresolved**.

### Planning an existing project

For a build in `auto`, existing code with a compatible spec, acceptance checks, `design/architecture.md` and `.cc/design.md` uses the lead alone. Substantial changes still get an initial decision pass under the [planning effort policy](workflows.md). The lead updates the contract and plans the requested changes. The formal gate, check authors, build rounds and verification still follow. Select two or more architects or `design=always` to keep the design kickoff available for a redesign. A new project or a switch of spec format does not take this shortcut.

### What source does an agent get up front?

For existing unlabelled checks, the lead receives a bounded inventory of test-driver evidence from the scripts (for example, browser navigation versus an in-process DOM). It still decides the level. Acceptance-check authors get source excerpts ranked for their individual check's scenario and coverage, not for the whole project's request.

No new workflow input is needed. Before a coding session starts, the worker fills `{{context}}` from its current checkout. The existing pack supplies declared `owns`/`files`, review diffs, hand-overs and `contextFiles`. A second, local pass matches terms in the item's title, brief and acceptance criteria (the request for a lead) to tracked source filenames. A UI task can also get the shell, layout, shared state or theme; a cross-screen styling consistency task gets labeled lines from screens. The pack distinguishes complete files from opening excerpts. A weak match is not proof, and agents can still read missing or changed code. Blind first-look reviews get no predictions.

The predicted section is limited to 12,000 characters, reads no symlinks and does not call a model or queue another task. It reads current file contents, not `HEAD` blobs or a previous agent's cached predictions. An operator can still name exact files in `contextFiles` instead of relying on inference.

**Measure it on a real project.** Use a disposable, clean checkout pinned to a commit, an authenticated `codex` CLI, and a trusted case file. Each trial spends model tokens. The runner alternates baseline and prefill order, uses fresh sessions with the same model/effort, and verifies edits in temporary clones. It reports wall time, model-reported usage (cached input is included in total input), command count, missing evidence and aggregate speedup. Clone setup and independent verification are outside the timed interval. These are session measurements, not build throughput.

```sh
.venv-ci/bin/python scripts/bench_context_prefill.py /path/to/storefront-checkout \
  scripts/fixtures/storefront-prefill.json --model gpt-5.6-sol --rounds 2
```

The included cases illustrate a specific storefront layout (Node with TypeScript support for the edit check). For another project supply its own observable answers and behavior checks. To replay an architect task, use a private local case file such as `[{"name":"architect","taskInput":"plan.input.json","specs":"none","design":"none"}]`: `taskInput` is the captured `coding_agent` task's `inputData`, relative to the case file, and the two modes must match the original run. Do not commit run inputs. Both arms use the same current template; the baseline omits only predictions.

**Measured on December 5, 2026** (`gpt-5.6-sol`, medium effort, same storefront revision). Two pairs per focused case, mean seconds; one pair for the full, original architect task. The baseline already contained the factory's normal context pack.

| Task | Baseline | With predicted source | Speedup |
|---|---:|---:|---:|
| Navigation and loading-state audit | 21.41 s | 9.90 s | 2.16× |
| Stock and money-format audit | 20.25 s | 9.48 s | 2.14× |
| Implement and independently verify a money-parser change | 41.80 s | 24.97 s | 1.67× |
| Replay the full architect task for the storefront | 155.96 s | 139.12 s | 1.12× |

All focused sessions passed their evidence checks, including ten executable parser cases per edit. Across those six pairs the aggregate was **1.88×** (166.92 s vs 88.72 s), with 19 shell commands vs 4, and 173,806 vs 152,061 noncached input tokens. Both architect plans updated `.cc/design.md` and passed the factory's spec/design, team, screen and hand-over checks; neither plan was built as part of the benchmark. The architect used more shell commands with the samples (15 vs 6), not fewer. An earlier filenames-only variant took 294.31 s on that task: more prompt context is not automatically faster. This is not evidence of a 2× speedup for complete builds. The benchmark exits with status 1 for missing evidence or 2 for a missed speed target (default 2×).

**Where the storefront run actually spent its time.** The original execution took 27m51s: 428s planning, 344s waiting for the slowest of four concurrent check authors, 480s for the item graph, and 332s for the first measurement. Forks and joins include their children's time; adding both double-counts it. Halving planning alone would take this run to about 24m17s (1.15×), assuming everything else stayed the same.

The architect was sent all 24 existing check IDs and commands twice. Prompt assembly now omits the compact list only when the rendered prompt already includes every pair with its level; a differing command or a custom prompt without that inventory keeps the file. Replay removed 1,719 characters without removing the richer coverage information. Do not assign this a wall-time saving without measuring it.

In a separate paired experiment on this task, moving 56,226 characters of less obviously relevant retrospective and stack material out of the inline prompt (still available as files) reduced architect time from 151.50s to 137.77s. Both plans passed the hand-over gates, but one proposed nine items and five checks, the other five items and one check. Neither was built. The filtering is **not enabled**: passing a plan gate does not establish equivalent delivery. The demonstrated check-runtime improvement is documented in `MEASUREMENT.md`.

## `swarm_item` (internal)

Required: `item`, `round`, `runId`, `workdir`.

Optional: `branch` = `""`; `description` = `""`; `repoPath` = `""`; `target` = `""`; `ceilingUsd` = `0`; `specBrief` = `""`; `skills` = `""`; `skillHistory` = `""`; `given` = `"no"`; `givenPrep` = `{}`; `givenWork` = `{}`.

One item of a round, started by the round's graph (`graph_r<n>`, docs/workflows.md): a loop of build and review. `swarm_item_prep` sets the implementer's rung (the architect's), the reviewer's rung (`common/rung_policy` history for role `review` and this kind of item) and each session's spend cap (its share of what is left of `ceilingUsd`). `skillHistory` is what the run's required review skill found in earlier rounds, with the lead's rulings, read once by the round's dispatch: the reviewer names a repeat instead of reporting it as new. The implementer `coding_agent` (`swarm_work`) builds it. When the item names checks in `fixes`, the harness runs them next, each a `check_run` task (`own_checks`): one still red sends the item back without a review. The reviewer `coding_agent` (`swarm_review_item`, for each implementation attempt that clears the harness checks) reads the files the implementer reports, may fix a small contract mismatch, and accepts it or not; `swarm_item_release` records the outcome on the board and decides whether the loop runs again (a rework, once). What waits on the item is the graph's business, not the item's. `given` = `"yes"` with `givenPrep` and `givenWork` is an item whose first build ran as a task of the graph (one others wait on): its loop starts at that build's review.

## `ship_run`

Required: `repoPath`, `branch`, `head`, `title`.

Optional: `base` = `""`; `summary` = `""`; `draft` = `false`; `remote` = `"origin"`; `pushBase` = `""`.

Ships a finished swarm run: `git_push` pushes the run's result branch to `remote`, bound to `head` (the commit the result card showed; a branch that moved since is refused), then `pr_create` opens a pull request from it into `base` (empty: the repository's default branch), with `summary` as the body's single Summary paragraph. `pushBase` names a local branch to push as well, before the pull request: the base a follow-up's pull request targets when that base exists only on this machine (a line of work whose earlier run was merged locally), so the pull request has a base on GitHub. An open pull request for the branch is reused and its summary updated. The console's **Open pull request** starts it for a run whose repository has a GitHub remote; a repository without one is merged locally instead (console **Merge into &lt;branch&gt;**), which never needs a workflow.

## `qa`

Required: none.

Optional: `descriptionImages` = `[]`; `repoPath` = `""`; `link` = `""`; `description` = `"Test this code: find what is broken, and what breaks it."`; `suites` = `"auto"`; `qaScope` = `"changes"` (set to `"full"` for repository-wide QA); `targetUrl` = `""`; `baselines` = `"compare"`; `ceilingUsd` = `75`; `maxRounds` = `3`; `maxWidth` = `12`; `permissionWaitMinutes` = `0`; `branchName` = `""`; `skills` = `""`; `continueFrom` = `""` (the run this one continues: its agents are handed what changed since it and where it ended); `restoreHarnessFrom` = `""` (set by the console on a follow-up of published work: the ref its harness files are brought back from).

The dedicated QA workflow (docs/QA.md): it tests code that already exists and reports; it never changes the code under test and starts no fix run. Give a `repoPath`, or a `link` (a GitHub repository, branch or pull request; `swarm_intake` as in `swarm`); `description` says what to look at. `suites` is `auto` (the QA lead decides which of `functional`, `browser`, `visual`, `a11y`, `chaos`, `performance` apply) or a list of them; a suite that does not run is named in the report with its reason. By default the team starts the app from the code; with `targetUrl` it tests that deployed environment instead: chaos never runs there, performance only when `suites` names it, and only the routine suite charters run (nothing that writes, breaks or loads). `baselines` is `compare`, or `update` to accept the current look and speed as the new visual and performance baselines. `suites`: `auto` lets the QA lead decide, without chaos; chaos is optional and runs only when asked for (`auto,chaos`, or by name). `maxRounds` is how deep the team digs (`1` is a quick pass), `maxWidth` how many charters run at once, `ceilingUsd` the spend ceiling: each round gets an even share of what is left of it, takes on only the charters that share pays for (the routine suite charters always; then the highest risks), and starts no charter once the share is spent. The run works on a private clone on branch `qa/<name>-<run>` (`branchName`, else from the request), commits only `.cc/qa/` (the tests, baselines and `report.md`/`report.json`), hands the branch back to the repository, and ends with a `run_retrospective`.

## `product`

Required: none.

Optional: `descriptionImages` = `[]`; `repoPath` = `""`; `link` = `""`; `description` = `""`; `ceilingUsd` = `100`; `maxRounds` = `3`; `maxWidth` = `8`; `permissionWaitMinutes` = `0`; `branchName` = `""`; `skills` = `""`; `mobilePlatform` = `""`; `template` = `""` (the product team's mocks wear its design; the build after it lays down its scaffold); `theme` = `""` (the UX theme the mocks are drawn in; Material 3 when blank and no template); `review` = `false` (a product review of what was built: every journey on the running product, its UX, UI and API against the hand-over, written to `product/review.md` with a fix request for a build); `continueFrom` = `""` (the run this one continues: its agents are handed what changed since it and where it ended); `restoreHarnessFrom` = `""` (set by the console on a follow-up of published work: the ref its harness files are brought back from).

[Product](PRODUCT.md) uses the same evidence and review workflow for every run. Give it a `repoPath` or
a `link`. A new folder starts a design. Set `review` to `true` to assess an existing product. The planner
chooses assignments for the request, including research, repository inspection, benchmarking, prototyping
and browser checks when needed. The assignments share the run budget. The team hands off its evidence,
decisions and roadmap or review on the product branch.

## `deploy`

Required: none.

Optional: `descriptionImages` = `[]`; `repoPath` = `""`; `link` = `""`; `description` = `"Deploy this code."`; `service` = `""`; `gcpProject` = `""`; `gcpRegion` = `""`; `arRepo` = `"software-factory"`; `public` = `false`; `watchMinutes` = `3`; `ceilingUsd` = `10`; `permissionWaitMinutes` = `0`; `branchName` = `""`; `skills` = `""`; `restoreHarnessFrom` = `""` (set by the console on a follow-up of published work: the ref its harness files are brought back from).

Deploys a finished build to Google Cloud Run in the operator's own project (docs/DEPLOY.md), as a fixed sequence, independent of QA. Usually started from a finished build (the console's Deploy button), whose branch is the `repoPath`. `gcpProject` and `gcpRegion` name where it goes; the console fills them from `DEPLOY_GCP_PROJECT` and `DEPLOY_GCP_REGION` when left empty, and without them the run ends `NOT_DEPLOYED` saying so. `service` is the service's name (default: the folder's name). The harness packages the code by recipe (a static site, a Node server or a Python server; a repository's own `Dockerfile` is used as it is); only code no recipe fits goes to a packaging agent (at most `ceilingUsd`). It builds the image with Cloud Build into the Artifact Registry repository `arRepo` (a failed build goes back to the agent, at most three times) and asks an approver once for what the release creates in the project (a repository-wide grant covers later releases; a database, public access or a new secret asks again). After a database backup and the migration, when the app keeps data, the image runs as a tagged revision with no traffic, which must answer its health path and serve its front page; then all traffic moves to it and, when there is a release before it to go back to, it is watched for `watchMinutes` (health probes and server errors against that release) and rolled back if it does not hold. A first release is not watched: there is nothing to roll back to. `public` makes the service reachable by anyone (asked as its own permission); otherwise it is private and reached through a local proxy. The run never ends `FAILED`: an expired gcloud login waits for the operator, an API this run just turned on is waited for, a refusal from Google Cloud goes to an approver, and a release that cannot go out ends `NOT_DEPLOYED` with its reason and a fix request. It works on branch `deploy/<name>-<run>` (the packaging and `.cc/deploy/report.md`), hands it back, and ends with a `run_retrospective`.

## `pr_review`

Required: `repo`, `prNumber`.

Optional: `descriptionImages` = `[]`; `agent` = `""`; `model` = `""`; `approve` = `false`; `approvalMode` = `""`; `reviewGuidance` = `""`; `maxInvestigationPasses` = `5`; `reviewPromptTemplate` = `""`; `reviewPromptTemplateSource` = `""`; `reviewInvestigationPromptTemplate` = `""`; `reviewInvestigationPromptTemplateSource` = `""`; `maxBudgetUsd` = `50`; `skills` = `""` (as a build's, handed to the review agent: `{"review": [{"name": "conductor-dev:team-review", "required": true}]}` has it run that review and report its findings). A clean review posts only `LGTM` and APPROVEs. With `approve:true` (or `approvalMode:"human"`), the run waits at its `review_gate` WAIT task with the draft review; an approver completes that task (Conductor UI or API) with an action: `approve`, `revise` (post REQUEST_CHANGES feedback), `investigate` (privately investigate and refresh the draft) or `stop` (defer without publishing). Investigation history is durable workflow output and is never posted.

## `measure` (internal)

Required: none.

Optional: `workdir` = `""`; `label` = `""`; `stage` = `"measure"`; `round` = `""`; `run` = `""`; `specKind` = `""`; `previous` = `{}`; `evaluation` = `{}`; `mergeBranch` = `""`; `reviewContext` = `{}`.

A round's measurement (docs/MEASUREMENT.md), started by `swarm` as a sub-workflow at its three measurements: `stage` is
`baseline` (runs no check), `measure` (after a round's work, `round` the loop's iteration) or `remeasure` (after the
round review, with its `evaluation`). `workdir` is the run's clone, `run` the swarm run, `previous` the measurement
before. Only the build's initial measurement of each round supplies `reviewContext` with the run,
round, skills and obligations. It returns `review` and `reviewReason` to the build. Each check that runs is a `check_run` task of its own; the output is the same as the old `swarm_measure` step's:
`results`, `allGreen`, `summary`, `brief`, `tree`, `commit`, `reused`, `changes`, `qaOnly`, `sharedBuild`, `skipped`.

## `supervisor` (internal)

Required: none.

Optional: `force` = `"false"`.

The supervisor's check (docs/SUPERVISOR.md), started by its Conductor schedule `software_factory_supervisor` and by the
console's **Run a check now** (`force` = `"true"`: a check even while the supervisor is off). It reads its settings
from the board, so it takes no other input: the model and instructions of the moment apply.

## `console_op` (internal)

Required: `op`, `args`.

Optional: none beyond the policy envelope (it runs no agent).

One request from the console to the worker that holds a run's repository (docs/workers.md): the Files tab, a diff, a
branch list, a merge, a pull request, a follow-up's checkout, a launch's folder checks. The console starts it in the
run's worker domain and waits for it; the worker runs the console's own function `op` from `console/app.py` (`OPS`)
with `args` and returns its answer as `result`. Only the operations in that table are accepted. It is never retried: a
failed request answers the console at once with its reason.

## `qa_check` (internal)

Required: `work`, `charter`, `test`, `shared`, `sha`, `run`.

Optional: none beyond the policy envelope (it runs no agent).

The harness's own check of one QA finding the moment its tester lists it (docs/QA.md, `common/qa_live.py`), started in
the worker domain that holds the run's tree. `work` is the run's tree, `charter` the tester's item, `test` the test as
its manifest lists it, `shared` whether it runs against the run's shared instance, `sha` the code it tests and `run`
the QA run. Each of its runs is a `qa_test_run` task; its output is the finding's verdict.

## `run_retrospective` (internal)

Required: none.

Optional: `runId` = `""`; `workflowId` = `""`; `repoPath` = `""`; `workdir` = `""`; `verdict` = `""`; `report` = `""`; `reason` = `""`; `failureStatus` = `""`.

The retrospective of one finished `swarm` run (`runId`; `workflowId` when Conductor starts it as the swarm's failure workflow). Every run gets one however it ends: the run starts it as its last step (`retrospective`, after the pull request and CI), Conductor starts it when the run fails (`failureWorkflow`), the console starts it when a person stops the run, and the next run's first step (`repo_memory_read`) starts it for a run stopped any other way (the Conductor UI or CLI, a worker that died), for runs that ended in the last 7 days, at most 5 per run start. The workers' recovery loop catches up too, every two minutes, at most 2 at a time, for runs that ended over 30 minutes ago and are over for good (a failed run once the workers continued it or ran out of resumptions): a run past Conductor's payload limit fails, and its failure workflow cannot start, since Conductor hands it the whole failed run as input. `retro_evidence` claims the run on its board first, so a second trigger skips (`skipReason`: already done), and a run that did nothing (refused at intake) is skipped too. It gathers what happened: the outcome, every item's attempts (rung, cause, the review's notes, blockers), the checks that failed in each round, waits, smoke breaks, verification rulings, permission requests, the architect's decisions, people's steering, the board's lessons, and the engine's real failure reasons across the run and its `swarm_item` sub-workflows. A read-only agent (role `plan`, prompt `retrospective`, up to $2) reads that and the run's clone and returns at most 10 learnings, each scoped to the repository, this machine, a language, or the process; Each learning names the roles it is for (`roles`) and, where it applies, a `framework`, and answers four checks: the learning on file it repeats (`repeats`), who acts on it (`audience`: agent or operator), whether it only restates the run's request (`restates`, the request being shown to the agent beside the evidence) and the instruction of an agent's prompt it contradicts (`conflicts`). `retro_record` refuses a learning that fails a check, that cites a learning on file without replacing it, whose words are advice for the operator ("when starting a run…") or tell a reviewer or implementer to run checks, or that records a limit without the way past it (``defeatist``); it files a learning about "this repository" under the repository whatever scope it was given, drops exact repeats, and notes the summary, the learnings and the refusals with their reasons on the run's board (the console's run page) and in the workflow's output (`refused`). When that leaves one of the run's lists (its repository's, a language's, the machine's, the process one) past its limit and it has grown by half that limit since it was last sent for merging, `record` reports it (`mergeNeeded`), and a second read-only agent (prompt `learnings_merge`, up to $2, answering none of those checks; a learning it writes is for the roles of those it carries) whose only job is those lists merges learnings that say the same thing and moves a project's own to that project's list; `retro_record` runs again with `mergeOnly` and records only learnings that name what they replace, withdrawing each replaced one after its replacement is on file. The limits, which trigger merging, are sized for one rule per learning: 12 repository, 10 per product domain, 12 per language, 5 machine, 20 process. The lead (before it plans, and as the evaluator of each round) and every implementer, item reviewer, check author and verifier get at most six in its prompt (`{{memory}}` for the lead and the evaluator, from `repo_memory_read`'s `digest` and `evaluatorDigest`; `{{learnings}}` for the others): those whose `roles` include its role or name none, one from each list in turn, the process list first. A learning may carry `roles` and `framework`; one recorded without them is stored as before. The learning board is the only place a run reads them from: nothing is written to or read from the run's branch. Each learning in a prompt shows its id; each agent lists the ids it applied, and the run's board keeps per role what was given and what was applied (`learningsUsed` in the evidence). Retrospectives never publish lessons to Git or open pull requests.

## `chore`

Required: none.

Optional: `descriptionImages` = `[]`; `choreParent` = `{}`; `ceilingUsd` = `50`; `repoPath` = `""`; `link` = `""`; `description` = `""`; `category` = `""`; `tool` = `""`; `command` = `""`; `skills` = `"none"`. Supply a repository folder or GitHub repository and a tool, request, or exact command. An empty tool lets the router select within the optional category or create a custom chore for this run.

For a follow-up, send `continueFrom` with the previous chore’s run ID at the top level of the console launch request. Supply the new task in `values`. The console resolves the worker, repository and result commit from the parent and passes them with the previous report to the workflow.

## `factory_a2a_start` (internal)

Required: `agent`, `settings`, `domains`.
Optional: none at the dispatch level.

The console sends the target workflow's complete launch input in `settings`, including its optional model-policy envelope. The dispatcher passes this object intact to the target and forwards the selected private task-domain map.
