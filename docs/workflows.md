# Workflows

| Intent | Workflow | Required inputs |
|---|---|---|
| [Design or review a product](PRODUCT.md) | `product` | `repoPath` or `link`. Set `review` to `true` to assess an existing product. |
| Build a request in a local repository | `swarm_coder` | `repoPath`, `description` |
| Work from a GitHub issue, pull request or repository | `swarm_coder` | `link` |
| Push a finished run and open its pull request | `ship_run` | `repoPath`, `branch`, `head`, `title` |
| Review a pull request and post the review | `pr_review` | `repo`, `prNumber` |
| Test code that already exists and report | `qa` | `repoPath` or `link` |

`swarm_item` is an internal workflow for existing assignments. `qa` is its own
workflow with its own area in the console: it tests and reports, changes nothing in the code and is never
part of a build ([QA](QA.md)). The complete, definition-backed contract,
including every optional input and its default, is the [workflow input reference](workflow-inputs.md).

## Build with `swarm_coder`

Choose **New run** under Build or start `swarm_coder` version 1. The console, factory API,
A2A Build agent and delegated chores all use this workflow. Open **Change assessment**
on the Board or Dependency graph to see what the run will keep, change and add. After setup restores
the project, a single read-only assessment considers the request, current files, prior run, architecture,
specification and test inventory. It also selects planning effort, stacks and optional skills.
The decision is recorded in `changeAssessment` outside the planning loop.

Planning gets at most three passes and execution gets at most five. Both read human and
supervisor messages before dispatch and before deciding the outcome. If the last allowed
pass leaves a requirement unresolved, the workflow returns `INCOMPLETE` with its evidence.
See the [build workflow contract](proposals/swarm_coder/README.md) for product scope,
incremental planning, owner tests, integration and the terminal report.

| Action | When it applies | What planning does |
| --- | --- | --- |
| `NONE` | Specs are disabled or executable tests express the whole requirement | Leaves any spec files alone |
| `PRESERVE` | The change leaves the existing contract intact | Keeps the spec as reference, checks that it is unchanged and skips spec writing and proof |
| `UPDATE` | The request changes an existing contract | Revises the affected requirements and validates the result |
| `CREATE` | A new specification is warranted or a requested format is missing | Writes and validates the new specification |

For example, adding runnable examples to an interpreter normally preserves its language model.
Changing how the interpreter evaluates an expression can require a model update. The architect
plans the affected workstreams and their dependencies. Existing checks retain their owners or
are assigned to a current workstream for regression coverage. The team plans new scenarios and
any required specification in parallel. Corrections use the same assessment.

To verify a delivered run against its local Git history, Conductor tasks and console board, run
`PYTHONPATH=workers workers/.venv/bin/python scripts/prove_coder_assessment.py RUN_ID PRESERVE`.
Replace `PRESERVE` with the action expected for that request.

In each planning pass, `sections` generates a named `SIMPLE` task for each assignment.
Conductor runs them in the `swarm_coder_plan_graph` child. Multiple assignments share one
static fork and its matching join. A single assignment runs directly. The parent reads
the results from `plan_parts` before it reviews the plan.

After planning, the architect breaks every workstream into small tasks, one session per
workstream at the same time (`breakdown`, `task_parts`). `task_graph` puts all the tasks into one
dependency graph, and the board tracks them.

The execution loop then runs up to five iterations. In each one `compile` returns a workflow
definition holding every task that is not delivered, and Conductor runs it as one native
`SUB_WORKFLOW` named `swarm_coder_work_graph`. Open **Dependency graph** to inspect the tasks and
their timings. The child inherits the parent's worker domain and budget. Independent tasks use
`FORK_JOIN` tasks paired with a `JOIN`, and a task starts when the tasks it depends on are delivered.

Each task is one `coding_agent` session. The architect gives it what to build and how to test it.
The agent writes the code and its tests, runs them and fixes the task until they pass, then
reports delivered or not delivered. The factory runs no checks or reviews of its own in this loop.

A task that is not delivered leaves a note for the architect with the reason. The tasks that depend
on it are skipped with a note, without starting a session. In the next iteration the architect
replans the outstanding work from those notes. It can reopen a delivered task with a reason. When
every task is delivered, the parent handles Git handoff and the selected publication and CI options.

## The swarm

This section documents the legacy `swarm` workflow for historical executions. Retrying a failed task
resumes that execution. Starting over, editing and running again, and creating a follow-up each
start a new `swarm_coder` run. The factory API routes older `workflow: "swarm"` requests there as well.

A run moves through these phases; the run page in the console names the phase it is in.

1. **Intake and setup.** `swarm_intake` reads the link or the request; `swarm_setup` makes a private
   clone of the repository on the run's own branch, and `swarm_host_check` names any toolchain the
   stack needs and the host lacks.
2. **Planning.** The lead architect (`swarm_plan`) decides the architecture, writes `.cc/design.md`
   (the team's brief and the contract the checks use), lists the acceptance checks and splits the work
   into items. With a design team (`architects`), the lead first splits the system into subsystems and
   each architect designs one. `swarm_formal` checks the plan: the requested spec is present and, for
   TLA+, proven; every OpenSpec scenario is covered by a check. Check authors write each new check as branches of
   round 1's graph, beside its items, and the round's measurement runs them (a check of a few lines the lead writes
   itself: "The size of a build"). Round 1 waited 9 to 10 minutes for them, and the run they made
   on the untouched tree was read by nothing: it failed 88 times in 90. Both follow the contract; a check that does not
   match the code is a red the lead settles. `swarm_authoring` also posts the plan's estimate on the board, for the people
   watching, when it is over what is left of the ceiling: nothing waits on it, and a person is asked for money only
   when work waits (Round Rules Policy).
3. **Build rounds.** A round is a graph, run as one workflow. Its items are the lead's items for the round and
   every item planned in an earlier round that is not done (never started, waiting, or reopened and not handed out
   again); an item a later one replaces is closed on the board. Their dependencies make one graph: a dependency on a
   done item is met, one on an item nothing in the round will build is dropped and said to the lead, and a cycle is
   broken (its members run side by side). Dependency chains can be arbitrarily long. The generated round
   uses at most three nested control nodes. Each producer runs in its own branch of the outer fork.
   Its review can overlap its consumers. A leaf can share its last producer's branch. Conductor joins
   readiness signals for each remaining prerequisite, including dependencies across branches.
   An item others wait on runs its first build as a task of its own (`build_<item>`), and what waits on it starts when that build is done, while it is reviewed; when the build's session did not finish, they wait for the item's own loop instead. An item never waits for an item it does not depend on (in
   waves, round 1's repair-j5 would have waited 8 s more for three unrelated items; nested, it started the moment its one
   dependency finished). A fork is as wide as its items: Conductor queues what the worker fleets cannot take yet until a
   session slot frees. A fleet runs one agent session per GB of its host's memory (three quarters of it, at least 32;
   `common/polling.py` `host_sessions`), and more worker machines add more. What every item shares (the request, the model policy, the skills) is in the graph's input once, so a round of hundreds of items stays far under the server's payload limit. All planned items join the graph. When the run exhausts its shared budget, it requests more funds. Each
   `swarm_item` has an implementer and a reviewer. A reviewer inspects each finished implementation,
   including the first attempt. It checks the public behavior, design and code quality. For each assigned
   check the reviewer cites the assertion and describes a wrong implementation it would catch.
   A rejected implementation can be reworked in its item. The design lead still integrates design parts.
   An implementer starts with its files given (`swarm_item_prep` `given_files`, at most 24): the item's own, the scripts
   of the checks it `fixes` or drives (`checks`, which the plan names per item), and what the items it depends on and
   the round's core item reported. The implementers in one build read `model.go` 13 times between them. A fix (an item that names
   checks in `fixes`) is accepted on proof: the harness runs those checks, each a `check_run` task, before the review,
   and one still red sends it back with the check's output and no review (docs/MEASUREMENT.md). Its dependents still run in
   their wave: nothing is held, and the round's review judges what was not accepted. Before, each finished item started
   what was ready from inside its own run, an item behind a rejected one was held until the round ended, and run
   one build's fifth round ran 2 items in a width of 10 while ten waited. A plan's `core` item (the module
   file and shared types) gates the round only in a new project, whose tree has no project files yet.
   **Compose stacks are the harness's.** A stack a check or an agent starts from the run's tree (`docker compose ...
   up`) is taken down, containers and networks with volumes kept, whenever nothing in the tree may run: when a round's
   work ends, when a measurement ends, and, by the workers' recovery loop, once the run is not running
   (`common/compose_sweep.py`). Two builds had left 26 stacks up for as long as 20 hours, until
   Docker's address pools ran out and an item could not create a network.
4. **Verify the integrated build.** The [measurement workflow](MEASUREMENT.md) runs once after
   the initial graph joins, before the repair loop. Repairs check failed, new or changed inputs.
   A review that assigns more work defers checks until those edits land. With complete item reviews, current passing evidence
   and no open questions, Conductor goes straight to the round decision. Otherwise the architect sees
   `fold.output.reviewReason`, the affected reports and measured results. The architect resolves
   the gap or assigns repairs. An unchanged tree keeps the original measurement.
5. **Independent verification.** Automatic probes need a specific unanswered requirement. An explicit
   [verifier count](workflow-inputs.md) also requests probes. A broad focus label alone starts none.
   Only a reproduced finding counts. A defect tied to an explicit clause of the current request goes
   straight to repair. The lead rules on uncertain scope and proposed stronger checks. A reproduction that
   runs with a program this host lacks asks for it as a `tool` request and waits until it is installed
   (docs/PERMISSIONS.md). A finding whose reproduction still could not run (the tool was denied, it does
   not import, it stalls) blocks nothing and never ends the run: it is in the run's follow-ups with the
   reason.
6. **Finish.** `swarm_finish` checks the measured tree and required commands again at handoff.
   `swarm_delivery` gives the final verdict after any required publication and CI checks.
   A local pass cannot satisfy a required remote check.

If remaining work requires
more budget or rounds, the run asks for [permission](PERMISSIONS.md) and waits. A refusal
ends the run with the work completed so far.

### Checking round dependencies

For an acyclic round, let `P(v)` be the declared predecessors of item `v`.
The scheduled predecessors of `v`, including indirect ones, must equal the
transitive closure of `P(v)`. An edge inside a branch runs after its producer.
An edge crossing branches joins the producer's readiness signal. A producer
signals after its first completed work report or, if it did not finish, after
its own item loop. Independent branches have no shared barrier before the final
join. Grouping controls the layout only. Never shorten a chain by deleting edges.

Run `python scripts/prove_round_graph.py` from the worker environment for bounded
enumeration of the 32,768 graphs on six topologically ordered vertices. With
`--live product`, `--live qa` or `--live swarm`, a disposable Conductor execution
uses the installed dispatcher and the generated control tasks. Small deterministic
bodies stand in for model calls so execution order can be checked separately
from model quality. The coding workflow uses its own acceptance rule documented
in [Workstream recovery](WORKSTREAM_RECOVERY.md).

### The size of a build

A build gets the process its request needs. The lead architect sizes the work when it plans (the SIZE rule in its
prompts, also used by the product team), and the harness reads the size from what the plan declares
(`swarm/team.py` `size`), once, at `swarm_authoring`. It is in the run's output (`size`, `sizeWhy`).

| | Direct | Standard | System |
|---|---|---|---|
| Example | hello world, one utility, a one-file fix | a React app on a template, CRUD resources, a static site | a workflow engine: a decider, queues, persistence, an SDK |
| What the plan declares | one item; no spec, design documents or verifiers | several items; no spec, design documents or verifiers | a team of architects, a spec, design documents, or verifiers |
| Checks | one, a few lines, written by the lead | retained checks and parallel authors for implementation work | an author session per check |
| Review | Item review | Parallel item reviews | Item reviews plus any required skills or independent probes |

- **Spend reasoning effort where the decisions are made.** One build used `xhigh` throughout
  a 22-minute planning session. The architect wrote seven scripts before any implementation started.
  The cloud design model sizes the work in one low-effort response from the request, excerpts from supplied
  files and product documents, and a sample across the tracked paths. The judgment in `setup.judged.why`
  names the hardest guarantee and which parts must uphold it. A large repository alone earns no increase.
  The workflow records the chosen levels in `setup.efforts`.

  | Work | Initial decisions | Repository analysis and final plan | New check scripts |
  | --- | --- | --- | --- |
  | Obvious or routine solo work identified at sizing | Skip kickoff | Low for obvious work, medium for routine work | Inline for direct work |
  | Substantial work in existing code | High | Medium | High |
  | Substantial new project or tightly coupled guarantees | Extra high | Medium | Extra high |

  Project detection uses the checkout before scaffolding. Coupling means that correctness depends on
  decisions in several parts, for example concurrent edits that must survive a crash and remain consistent
  across a store and its public clients. With no sizing result, kickoff starts at high for existing code
  or extra high for a new project. Kickoff can raise check effort if it discovers coupling. Local tiers keep
  their configured effort. The lead passes its decisions and contrasting examples into the solo plan
  or team integration. A solo kickoff gets the supplied evidence without tools. A team kickoff can
  inspect and write shared interfaces. Subsystem design also runs at medium.

- **Read independent parts of an existing project in parallel.** Before its first design edit,
  one planner spent 901 seconds on 28 batches of reads and commands. For high and extra
  high effort, the existing sizing call now pairs independent questions with tracked files and line
  ranges. Setup combines identical batches, reads each selected path once for all readers and saves
  numbered excerpts under `.cc-cache/prompts`. Each batch has a 40,000 character source budget.
  Simple requests, new projects and fewer than two usable batches skip the readers.

  The `investigate` fork lets kickoff and any design work proceed alongside a dynamic fork of
  `inspect_*` tasks. There is no fixed reader count. Each task uses the first code tier at medium
  effort without tools, and its spend is charged to the run. A positive ceiling divides a quarter
  of the remaining budget among the readers. The existing design fold gives both solo and team leads
  the findings and any unanswered questions. The timings for repository reads overlap kickoff and design.

  With complete evidence, a solo lead can return its plan, design brief and any necessary check
  scripts in one structured response. The worker restricts writes to planning files. Missing
  findings, attachments, visual projects, required skills and formal specifications keep the
  normal planning path. If the gate requests changes to a plan made from reader findings, the
  worker supplies that plan from `.cc-cache/lead-plan.json`. The lead can return only changed
  fields and documents. The gate evaluates the complete merged response. Readers supply evidence
  only. Check assignment and delivery requirements still apply.

  The verifier records the level of each reproduction it adopts. An older reproduction with the
  same command and fix command, a script and the original verification scenario marker gets the
  same level on read. Component reproductions are integration checks. Scripts driving the device
  service belong to QA. Unrelated missing levels still require a decision from the lead.


  Independent authors write new or changed scripts alongside implementation.
  Direct requests and repairs consisting only of fixes keep inline scripts because no author runs before
  a fix needs its check. The planner always declares the scenarios. Measurement owns execution.

  Sizing also selects the stacks, spec kind and relevant skills offered under `all`.
  The plan is given the rules of those stacks (and what the tree shows), the format of that
  spec kind, and those skills; the rest stays one file away (`.cc-cache/stacks.md`, `.cc-cache/spec-guide.md`). A
  console Tetris in Go was planned reading every stack's split rules, the iOS rule and both spec formats, about 10K
  characters of it irrelevant, and offered Conductor and front-end skills. A spec kind, an architects
  setting or a skill the person chose is never trimmed or overridden; a failed judgement gives everything, as before. The plan step asks `completion: auto`: on a cloud Claude model, when the project fits whole in
  its prompt (`context_pack.project_part`: the template's files in its layout's order, then the rest of the code; an
  empty tree fits), it is answered in one Messages API call (`common/completion.py`) with the whole project in the
  prompt. The files the lead writes come back in the answer and are written by the step; the answer is checked
  against the plan's schema and sent back with what is wrong, up to three times; an API error or no matching answer
  falls back to a session. Outside the parallel reading path, larger projects, required skills, Codex
  and local models use a session where the lead can inspect the repository. A sample to-do request planned in a session in 479 s for $1.98, six items
  and three authored checks; the same step by completion at medium took 153 s for $0.52, two items, and the smoke
  check written by the lead. A lead whose project is too large to give whole gets every source file's definitions by line instead
  (`context_pack.outline_part`), scoped to the folders the person named in `contextFiles`, else the whole repository
  when it fits, else none: one game lives beside an operating system in one repository.
- **Planning defines the contract.** The lead assigns implementation work, including small changes,
  and links each item to the checks that prove it. A separate author can write a check beside the implementer.
- **A person asks for more with the inputs that exist**: `specs`, `design`, `architects`, `verifiers`. A run with a
  spec or verifiers is a system, whatever its plan says.
- **A check the lead wrote gets no author.** The lead marks a complete script at its `file` as
  `written: true` for direct work or a repair. The author of a hello world's one check took 290 s to write 70
  lines.
- **The same review rules apply at every size.** A missing review, an uninspected assertion,
  a changed script, a red or missing result, pending board work, a required skill or a visual
  judgment sends the round to the architect. The board records the reason under `round_review`.
- **A one-item plan needs no `core` item.** The plan gate asks a new project in a compiled language for one `core`
  item that the others wait for; with one item there are no others. Two hello worlds each paid a second planning
  session for the mark.

## Learning across runs

Every swarm run gets a retrospective (`run_retrospective`) however it ends: delivered, incomplete,
failed or stopped. The run starts it as its last step; Conductor starts it when the run fails; the
console starts it when a person stops the run; and the next run's first step starts it for any run
stopped another way (the Conductor UI or CLI). The first one to start claims the run, so a run gets
exactly one.

The retrospective gathers what actually happened: every item's attempts (the model rung, why an
attempt was not accepted, the review's notes), the checks that failed in each round, waits, start-up
breaks, verification rulings, permission requests, the architect's decisions, people's steering, and
the engine's real failure reasons. A read-only agent turns that into at most ten learnings, each
scoped to the repository, the machine, a language, or how the swarm works, and each naming the
roles it is for. A learning is not kept when it repeats one on file, is advice for the person who
runs the factory rather than for an agent, only restates what the run was asked to do, contradicts
an agent's prompt (a reviewer told to run the checks), or only records a limit ("X cannot run here")
without the way past it; the run page lists what was refused and why. A learning that names one
codebase is filed under that repository whatever scope it was given. A learning found wrong or out
of date is withdrawn by its id: `python -m common.retrospective retract <id> "<why>"` from `workers/`.

Every later run reads the ones that apply: the lead architect before it plans and as it reviews each
round, and every implementer, item reviewer (a rework's), check author and verifier in its prompt. Each agent gets
at most six, the ones for its role: a learning may name the roles it is for (`lead`, `evaluator`,
`check-author`, `implementer`, `reviewer`, `verifier`), and one that names none is for every role. A
learning may also name the framework it is about. A task receives up to six matches. A general briefing without a task takes one from each list in turn, process first. The learning board is the one place a run reads what
earlier runs learned about a codebase; nothing is kept on the run's branch, so a run from `main` and a
follow-up run read the same. The run page shows the run's retrospective; the learning board in the
console lists everything learned so far. Builds already in progress at rollout keep their original task graph.
Workers still handle its final `repo_memory_write` step so those builds can finish. New builds skip that step.

Each learning in an agent's prompt starts with its id, and the agent's answer lists the ids it applied
(`learningsApplied`; an empty list is an answer). The coding agent worker, which runs every agent,
adds that field and keeps one `learning_use` fact on the run's board per session: the role, the agent,
the ids it was given and those it listed. The step that picked the learnings declares the role and the
ids to the session (`learningsGiven`); the prompt's words are never read for them. A session whose
prompt is a repository's own (`.conductor/<key>.md`) rather than the factory's may not show the
learnings, and one with no answer schema cannot be asked: neither is asked or recorded. An id it was not given is dropped; nothing is
inferred. The
run page shows, per role, what was given and what was applied, and the retrospective reads both in
its evidence (`learningsUsed`).

Which ones apply is decided by each learning's scope. A repository's are read by runs on that
repository (its origin URL, else its path). A machine's are read by runs on that machine, named by
the name its owner gave it, which does not change with the network. A language's are read by runs
whose repository uses the language, by its build files at the top two levels; a framework's learning
is filed under its language (React under javascript, Spring under java). The ones about how the
swarm works are read by every run.

Each of those lists has a limit that keeps it short: 12 learnings for a repository, 10 for a product
domain, 12 for a language, 5 for a machine, 20 for how the swarm works. A list never shrinks by
forgetting. When a retrospective leaves one of its
run's lists past its limit, a second agent, whose only job is those lists, goes through each one:
learnings that say the same thing become one rule, and a learning about one project that sat on a
list every project reads moves to that project's own list (its general rule, if it has one, stays
behind in a merged one). Each such learning names the ones it replaces. A replaced learning is
withdrawn only after the learning that carries it forward is recorded, and stays in the store's
history; a learning nothing replaced stays on its list as it is. A list is sent to that agent once,
and again only after it has grown by half its limit, so retrospectives that finish together do not
each pay to merge it. A retrospective may also replace a learning its run's evidence corrects.

### Where the learnings are kept

Retrospectives record which roles and prompts used a lesson. They never edit the factory's
prompts, push branches or open pull requests, even if an older installation still sets
`FACTORY_PROMPTS_REPO`. Changes to shared prompts require a separate human decision and
[paired evaluation](LEARNING_EFFECTIVENESS.md).

By default learnings share the factory board store, SQLite locally or PostgreSQL for distributed workers. With `FACTORY_STORAGE=files` they are files on the machine that runs the workers: one
JSON file per fact under the blackboard's folder, in `facts/_swarm_learnings/`. Nothing is edited in
place; a withdrawal is a new fact.

They can be kept in a Postgres database of their own, while each run's own board stays where the
blackboard keeps it:

1. Create a database, for example `createdb software_factory`.
2. Copy the current board’s learnings and create the view.
   `make learnings-postgres DSN=postgresql://localhost/software_factory`. It copies every fact byte
   for byte, copies nothing twice, and leaves the files as they are.
3. Set `SWARM_LEARNINGS_PG_DSN` to the same connection string in `.env`, then restart the workers
   and the console. Both read `.env`, and the console's Settings page says which store is in use
   and how many learnings every run reads from it.

The facts are rows of the `swarm_blackboard` table, in the same form as the files. The `learnings`
view has one row per learning ever recorded: `id`, `scope`, `list` (the repository, language or
machine it is filed under), `text`, `evidence`, `confidence`, `run`, `origin`, `merges`,
`recorded_at`, `live` (whether runs still read it), and for a withdrawn one `withdrawn_at`,
`withdrawn_by` and `merged_into` (the `id` of the learning that carries it now). For example:

```sql
SELECT scope, list, count(*) FROM learnings WHERE live GROUP BY 1, 2 ORDER BY 3 DESC;
```

The view also shows the `roles` and `framework` a learning names. It uses the `pgcrypto` extension
to give each row the same `id` the agents see.

### Learnings ranked by relevance

In Postgres, each agent receives up to six relevant lessons for its assignment. Each eligible lesson is embedded with OpenAI `text-embedding-3-small` and ranked by
cosine distance to the task's embedding (minimum cosine similarity 0.30), with the `vector` extension (pgvector). A learning is
embedded the first time a ranking needs it, into the table `learning_embeddings` (`id`, `model`,
`embedding`), which the workers create; the learning facts are never changed, so the files and the
Postgres store keep the same bytes. Two things are the operator's, once:

1. Install pgvector on the Postgres server (https://github.com/pgvector/pgvector#installation; the
   Docker image `pgvector/pgvector:pg16` replaces `postgres:16`), and have a superuser run
   `CREATE EXTENSION vector;` in the learnings' database. The factory's login is not a superuser, so
   it only checks for the extension.
2. Set `OPENAI_API_KEY` in `.env`. Embedding a thousand learnings costs well under a cent.

Without either, on files, or when an embedding request fails, the worker ranks scoped lessons locally using shared terms weighted by how rare they are in the eligible pool. Unmatched tasks receive no lesson, and the worker log says once what is missing and how to
add it; no run waits or fails for it. With the
setting on, the database has to be reachable: a retrospective that cannot record fails its task and
Conductor retries it; an agent whose prompt cannot be given the learnings still runs, and the worker
log names the error.

## The console

In Build, QA, Product, Review and Chores, choose a location in **All repositories** above search.
The selection stays with its section as you switch tabs. Choose **All runs** for completed work.
Local paths distinguish checkouts with the same folder name. A follow-up in `.cc-worktrees` belongs
to its original checkout. Reviews of different PRs in one repository appear together.

To list locations use `GET /api/swarm-runs?area=build&repositories=1`. Pass the exact URL-encoded
`repository` value to return its history, including runs older than the default page.
The other area names are `qa`, `product`, `review` and `chore`.

`make console` serves <http://localhost:8750>. The local operator is a registered human on the shared board.
Browser writes carry that author. A2A requests use a [revocable API key](A2A.md).

- **New run**: a repository and a request, or a link; advanced settings for ceilings, rounds, width,
  specs, design, architects and verifiers.
- **Run page**: the phase, the agents working now and their last commands, each item's state and
  timeline, the board (lessons, decisions, constraints), spend against the ceiling, and changed files.
  **Board** groups cards by status. **Dependency graph** shows the order of work for each round. Follow the
  arrows across a row and down to the next, where the direction reverses. Select a node to view its details.
  A green line means the prerequisite finished. A shared junction groups identical dependencies. The graph omits
  redundant arrows when another path already shows the dependency.
- **Steering**: a plain-language message to the run, a nudge or stop for one item, reopen or
  reprioritize an item, lift or replace a constraint, or terminate the run. Steering is advisory; the
  agents take it at their next step and nothing waits for it.
- **Permission requests**: approve or deny what an agent was refused and the policy could not settle
  ([PERMISSIONS.md](PERMISSIONS.md)).
- **Finished runs**: **Continue this work** (a follow-up run on top of the delivered branch; it starts from
  the earlier run's installed dependencies and build output, copied in, and from its last measurement, so
  its baseline re-runs only what may have changed; its lead
  architect reviews the design that exists once and updates only what the request changes, alone, with
  no design team unless Architects is set under Advanced; it runs in the main checkout when its branch has
  the earlier run's work, by its commits or by the same changes under other commits after a rebase, else in
  a worktree of the earlier branch, and the form says which and why),
  **Open pull request** (`ship_run`) or **Merge into &lt;branch&gt;** without a remote, **Retry** from
  the failed step, **Start over**, and **Edit and run again**. The result card says where the work is: its
  branch and commit, the worktree that has it checked out (or the `git switch` for the main checkout), and
  whether the main checkout's branch has it. A run whose work a later build carried on (a follow-up, or the
  fix build of a QA run or a product review) says it was superseded, and names the newest such run and where
  its work is.
- **The chain**: product → build → QA → deploy → fix → …. Every run started from another names it (its
  correlation id is `continue:<run>`, `qa:<run>` or `deploy:<run>`), and each run's page shows the whole chain it belongs to: where it came
  from, every run started from it, each run's state and spend, and what is still waiting (a product hand-over
  nobody has built, a finished build nobody has tested). From a product run, **Build this** builds its
  roadmap's first step; from a build, **Run QA** tests it; from a QA run, **Fix N defects** fixes what it
  found; from a delivered build of a roadmap step (or a fix of one), **Build step N of M** builds the next
  step on top of it; from any finished build (or QA run), **Deploy** puts it on Cloud Run ([DEPLOY.md](DEPLOY.md)),
  and a deploy that did not go out offers **Fix what stopped it**; a build that opened a pull request offers **Review
  this pull request** ([REVIEW.md](REVIEW.md)).
- **Branches** (on a finished run's page): the repository's run branches not yet in its base branch.
  - **What each row shows:**
    - how far the branch is ahead of and behind the base;
    - whether another branch holds all of it (merging that one brings it in);
    - whether it merges cleanly: `git merge-tree`, touching no checkout.
  - **A clean branch** gets **Merge into `<base>`**.
  - **A conflicting branch** is first classified:
    - **Complementary** (different work): **Resolve and merge…** starts an integration run (`mergeBranch`). The run
      starts from the base, merges the branch in, leaves the conflicts for its team to resolve keeping both lines'
      work, and stays red on `merge-conflicts-resolved` while any marker is left.
    - **Competing** (two builds of the same thing): the two lines built a roadmap step in common, traced back through
      each line's follow-ups, or most of the files they changed are the same. **Choose between two builds…** shows the
      lines side by side, with a recommendation: their steps, their checks, the product-design check on each tree,
      their data store and size. The person keeps one. The integration run starts from it and records the other as
      merged without any of its files (`mergeStrategy: "ours"`). Its team ports only what the kept line lacks.
  - **Why the classification matters:** gluing two implementations of one step together left a sample CRM with two
    backends and two APIs.
  - **Merge all** merges the clean branches oldest first. It starts an integration run for the first complementary
    conflict, and stops at a competing pair to ask which line to keep.
- **Settings**: the model policy for every role, and the built-in prompts with the repository file
  that replaces each.

## Pull request review

`pr_review` fetches the pull request's comments and diff, checks it out, and runs a read-only reviewer.
No findings becomes exactly `LGTM` and an APPROVE review; findings become `Changes requested.` with
anchored comments. With `approve: true` the draft review waits at the `review_gate` WAIT task, where an
approver can approve, request changes with their own feedback, investigate further (a private
follow-up question to the reviewer, up to `maxInvestigationPasses`), or stop without posting.

Use the [worker-domain example](quickstart.md#review-a-pull-request) to hold a draft.
The `make pr-review` shortcut uses the shared queue and can publish immediately.

## Shipping a run

`ship_run` pushes the run's result branch, bound to the commit the result card showed (a branch that
moved since is refused), and opens or reuses a pull request with one `## Summary` paragraph. The
console starts it from **Open pull request**.

Before it pushes, and before **Merge into &lt;branch&gt;**, the console leaves the factory's own files out of
the branch (`git.leave_out_harness_files`, as `swarm_publish` does for a run from a link): the branch becomes
one commit on where it left the target, with `.cc/` and `.conductor-code/` as the target has them. The full
commit is kept at `refs/conductor/<run>/harness`, and a follow-up run started from the console brings those
files back from it (`restoreHarnessFrom`). A run started with `publishHarnessFiles: true` keeps them.
