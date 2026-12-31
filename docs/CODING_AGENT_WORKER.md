# `coding_agent` — Unattended Coding Agent Worker (Design)

> The Conductor worker that runs a locked-down coding session on a selectable
> **backend** — the Claude Agent SDK (default), the OpenAI **Codex SDK**, or Google's
> **Antigravity SDK** — behind one uniform result contract. Implements the reference
> configuration in [`CLAUDE_AGENT_SDK.md`](./CLAUDE_AGENT_SDK.md) §17.
>
> Code: `workers/coding_agent/tasks.py` (the task) + `workers/common/coding_agent.py`
> (backend dispatch + Claude driver) + `workers/common/codex.py` (openai-codex SDK
> driver, CLI fallback) + `workers/common/antigravity.py` (Antigravity SDK driver) +
> `workers/coding_agent/smoke_test.py` (a server-free test). See §11 for backends.

---

## 1. What it is and what it owns

`coding_agent` takes **a worktree + a natural-language task** and runs one autonomous
Claude Agent SDK session that reads, writes, and edits files inside that worktree until
the task is done, then reports what changed, the cost, and a session id for resuming.

It is deliberately **prompt-driven**: there are no separate `language`, `framework`, or
`goal` fields. The full intent — *"write a program in Go that does Y, following these
rules"* — goes into a single `prompt` input. The worker's job is not to model the task;
it is to run the agent **safely and reproducibly** and hand back a structured result.

**It owns:** launching the SDK session, the permission posture, the tool surface, the
worktree write-boundary guard, cost/turn circuit breakers, and result reporting.

**It does NOT own** (by design — those are other workers/steps):

| Concern | Where it lives |
|---|---|
| Creating/removing the worktree | `gitops` / `git.worktree_add` |
| Committing, pushing, merging | `gitops` |
| Running the project's test suite as a gate | `test` / `run_checks` |

The agent runs *inside* the worktree; the harness stages the worktree before and
commits/tests after.

---

## 2. Design: two layers

```
Conductor task "coding_agent"                 workers/coding_agent/tasks.py
  parse inputs → snapshot files → call helper → diff files → structured TaskResult
        │
        ▼
run_coding_agent(prompt, worktree, ...)       workers/common/coding_agent.py
  builds a locked-down ClaudeAgentOptions, drives sdk.query() to completion,
  collects turns / denials / result / cost
        │
        ▼
Claude Agent SDK  →  claude CLI subprocess (owns the shell + the worktree)
```

The split keeps the SDK policy (permission mode, tool allowlist, guard hook, system
prompt) in one reusable place (`common/coding_agent.py`), separate from the Conductor
plumbing (input parsing, git diffing, `TaskResult` shaping) in `tasks.py`. Other
workflows can call the helper directly without Conductor.

Every option maps to a doc §17 recommendation:

| SDK option set by the worker | Purpose (doc ref) |
|---|---|
| `permission_mode="dontAsk"` | unexpected tools are **denied**, never left hanging on a prompt no human will answer (§5) |
| explicit `allowed_tools` + bare-name `disallowed_tools` | fixed tool surface; network + git-mutation tools removed from context (§6) |
| `PreToolUse` worktree-escape hook | the only check that runs on **every** tool call; denies writes outside the worktree (§5, §7.1) |
| `system_prompt` = `claude_code` preset + `append` + `exclude_dynamic_sections` | CLI-equivalent coding behavior; fleet-wide prompt-cache sharing (§12) |
| `setting_sources=["project"]` + `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` | reproducible: only repo config loads, no host machine leakage (§10) |
| `ENABLE_CLAUDEAI_MCP_SERVERS=false` in the session env | loads **no** claude.ai connector. On a claude.ai login the CLI loads the operator account's connectors (Gmail, Slack, HubSpot, Google Drive/Docs/...) — a third input that ignores `settingSources`, ~250k cache-write tokens/call for tools the agents cannot use |
| optional `output_format` | force a validated JSON result instead of prose (§11) |

---

## 3. How you pass the goal, the instructions, and the context

**Everything the agent should know goes into the `prompt` string.** This is the single
channel of intent. Structure it as: *goal → constraints → context → done-criteria.*

Passing a goal like *"write code in language X to do Y"*:

```text
Implement a CLI tool in Go that reads a CSV file path as its first argument and
prints the number of rows (excluding the header) to stdout.

Requirements:
- Single file: main.go, package main.
- Use only the Go standard library (encoding/csv, os, fmt). No external modules.
- Exit non-zero with a message on stderr if the file is missing or unreadable.

Done when: `go run main.go sample.csv` prints the row count. Do not add tests.
```

Guidance for writing effective prompts (mirrors how `claude_code` front-loads context):

- **State the language/framework and file list explicitly** — the worker does not infer
  them. If the task must touch specific files, name them.
- **Inline the authoritative context** (a contract, an API spec, an interface to build
  to) directly in the prompt rather than telling the agent to "go find it" — every
  discovery step is a wasted turn. The caller (or upstream workflow) is responsible for
  assembling that context into the prompt.
- **Give a concrete done-criterion** (a command that should pass, an output that should
  appear). Without one the agent decides when it's finished.
- **Say what NOT to do** for tight tasks ("just write the one file; do not run it") — the
  hello-world smoke test finishes in a single `Write` because the prompt forbids extra
  actions.

There are two kinds of "instructions", at two scopes:

1. **Per-task instructions** → the `prompt`. Task-specific rules, style, acceptance
   criteria, feedback from a prior attempt.
2. **Standing worker instructions** → `WORKER_SYSTEM_APPEND` in `common/coding_agent.py`,
   appended to the `claude_code` system-prompt preset for **every** run:
   > *"You are an unattended conductor-code worker. There is no human to answer prompts.
   > Work only inside the current working directory. Do not commit, push, or run
   > destructive commands — the harness owns git. Finish the task in as few tool calls as
   > possible."*
   Change this to shift behavior across all tasks; it is not a per-task input.

---

## 4. Task input reference

Set on `task.input_data`. Only `prompt` and `worktreePath` are required.

| Input | Type | Default | Meaning |
|---|---|---|---|
| `prompt` | string | — (required) | The full task: goal + constraints + context + done-criteria (§3). |
| `worktreePath` | string | — (required) | Working directory **and** the write boundary the guard hook enforces. Created automatically if it doesn't exist (a symlinked path like macOS `/tmp` is canonicalized to `/private/tmp`). |
| `agent` | `claude` \| `codex` \| `antigravity` | inferred | Backend. If omitted, inferred from `model` (gpt-*/o*/codex-* → codex; gemini-* → antigravity; else claude). `gemini` is read as `antigravity`. See §11. |
| `model` | string | SDK/CLI default | Model id (e.g. `claude-sonnet-4-6`, or `gpt-5.1` for Codex). Omit for the backend default. |
| `fallbackModel` | string | none | Model used when the primary is overloaded (`529`). **Claude only.** |
| `allowedDomains` | string[] \| CSV | development hosts | Claude shell domains and run grants. See [permissions](PERMISSIONS.md). |
| `allowedWriteRoots` | string[] \| CSV | whole worktree | Optional repository-relative roots that only tighten the normal worktree boundary. Direct file writes are denied and any newly created out-of-scope backend/Bash changes are reverted before output. |
| `contextFiles` | string[] \| CSV | none | Internal, read-only context snapshots appended to the prompt. Every path must resolve below `OPENSPEC_SNAPSHOT_DIR` (default `/tmp/conductor-openspec`) and combined content is capped at 512 KiB. Used by `openspec_development`; it cannot expand write access. |
| `failSoft` | bool | `false` | Return agent errors/exhaustion in output instead of failing the task; a caller uses this to pause and resume the same `sessionId`. |
| `effort` | string | model default | `low` \| `medium` \| `high` \| `xhigh` \| `max` — reasoning depth vs cost. |
| `resumeSessionId` | string | none | Resume a prior session (retry-as-resume, §7). **Must** use the same `worktreePath` it was created in, or it silently starts fresh (unless a shared session store is configured — see §11). |
| `schema` | dict \| JSON string | none | JSON Schema forcing a validated `structured` result instead of prose (§11 output). |
| `skills` | list \| CSV \| `"all"` \| `"none"` | env or `"all"` | The skills the session may use, the same way on every backend (§15); an entry may be a GitHub link, which is installed first. Unset ⇒ the worker's `CONDUCTOR_SKILLS`, else all installed. |
| `skillRole` | string | `modelRole` | The role whose skills the session takes when it is not its model role (§15). |
| `settingSources` | list \| CSV \| `"none"` | env or `["project"]` | Which filesystem config loads. `"none"`/`""`/`[]` loads nothing (untrusted-repo lockdown); overrides the `CODING_AGENT_SETTING_SOURCES` env default. |
| `tools` / `allowedTools` / `disallowedTools` | list \| CSV | SDK defaults | Restrict the tool surface. `tools` is an availability gate (can only *remove* built-ins) — e.g. a read-only planner passes `tools: ["Read","Grep","Glob"]`. Tightening only. |
| `includeFileTree` | bool | `true` | Prepend a bounded, `.gitignore`-respecting listing of the working dir to the prompt so the agent skips its reflexive first-turn `ls`/`Glob` (saves a round-trip + tokens). Skipped automatically on resume. Set `false` to disable. |

> The **guardrails themselves** (tool allowlist, denylist, guard hook, setting sources)
> are **not** task inputs — they are fixed operator policy in `common/coding_agent.py`.
> This is intentional: a task author should not be able to loosen the security posture of
> an autonomous agent. See §5 for what is fixed and §10 for how to change it.

---

## 5. Guardrails: the layered model

Guardrails are configured by the **operator** (in code), not the **caller** (per task).
Five layers. Layers 1–4 are the SDK permission flow (deny wins; see
`CLAUDE_AGENT_SDK.md` §5) — they decide *whether a tool call is allowed to run*.
Layer 5 (OS sandbox) is a separate hard boundary underneath Bash — it decides *what a
command that did run can actually touch*, and unlike 1–4 it cannot be talked around by
a clever shell command.

**Layer 0 — Availability trim (`DEFAULT_TOOLS`).**
Only `Read, Write, Edit, Glob, Grep, Bash` exist in the agent's context. `AskUserQuestion`,
`TaskCreate/Update`, `Monitor`, `Agent`, `WebSearch/WebFetch`, `NotebookEdit`, etc. are
removed entirely — the model never sees them, so it can't waste a turn attempting one.

**Layer 1 — Permission mode: `dontAsk`.**
Anything not explicitly pre-approved is denied outright. There is no human to prompt, so
"ask" would mean "hang forever". A denied call is visible in the `denials` output.

**Layer 2 — Tool availability (denylist, `DEFAULT_DISALLOWED_TOOLS`).**
Bare names remove a tool from the agent's context entirely; scoped rules block dangerous
command shapes:
```python
["WebSearch", "WebFetch",                       # no network from the agent
 "Bash(git push*)", "Bash(git commit*)", "Bash(git reset*)",  # harness owns git
 "Bash(rm -rf *)", "Bash(sudo *)"]              # no destructive shell
```

**Layer 3 — Tool permission (allowlist, `DEFAULT_ALLOWED_TOOLS`).**
The pre-approved surface. Everything else falls through to `dontAsk` → denied.
```python
["Read", "Write", "Edit", "Glob", "Grep",
 "Bash(python *)", "Bash(python3 *)", "Bash(node *)", "Bash(npm *)",
 "Bash(npx *)", "Bash(cat *)", "Bash(ls *)", "Bash(pytest *)",
 "Bash(go *)", "Bash(cargo *)", "Bash(git status*)", "Bash(git diff*)", "Bash(git log*)",
 # file move/delete/reorg — no built-in tool exists for these
 "Bash(git mv *)", "Bash(git rm *)", "Bash(mv *)", "Bash(rm *)",
 "Bash(mkdir *)", "Bash(cp *)", "Bash(touch *)"]
```
Scoped `Bash(...)` rules approve only matching commands; any other `Bash` invocation is
denied. **Move/delete** verbs are allowed so the agent can reorganize files (Claude Code
has no delete/move tool, and `Write`/`Edit` only create/modify) — bounded by the OS
sandbox (writes confined to the worktree) and the Layer-1 denylist (`rm -rf`/`sudo` stay
blocked; **deny wins over allow**). `mkdir`/`cp`/`touch` are included because the agent
chains them (`mkdir -p sub && mv a sub/`) and Claude Code requires *every* sub-command of
a compound command to be allowed.

**Layer 4 — The worktree-escape guard (`PreToolUse` hook).**
The only check that runs on *every* tool call and cannot be bypassed by any permission
mode. It resolves the real path of any `Write`/`Edit`/`NotebookEdit` target and denies it
if it escapes the worktree root (`..`, absolute paths, symlinks are all resolved first):
```python
if target != root and not target.startswith(root + os.sep):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "...escapes the worktree..."}}
return {}   # in-scope writes fall through to the allowlist
```
The hook never raises — an error inside it logs and allows, so a guard bug can't crash the
agent (it fails open on its own errors, but the allowlist/denylist still apply).

**Layer 5 — OS sandbox on Bash (`sandbox_enabled`, default on).**
Every Bash command runs under the OS sandbox (Seatbelt on macOS, bubblewrap on Linux):
writes confined to the workspace and network access limited to the resolved host list. Both escape valves are shut — `autoAllowBashIfSandboxed: false` (sandboxing
does not auto-approve commands; the allowlist still gates them) and
`allowUnsandboxedCommands: false` (the model cannot opt a command out via
`dangerouslyDisableSandbox`). This closes the two holes the permission layers can't:

- **Interpreter escape.** `Bash(python3 *)` is allowed, and the guard hook only sees
  `Write`/`Edit` — so `python3 -c "open('/tmp/x','w')..."` would otherwise write anywhere.
  Under the sandbox that write fails at the OS level. *(Verified: the escape file is never
  created, while in-worktree `python3 hello.py` still runs.)*
- **Silent network.** `npm install`, `go get`, `pip` reach the network through allowed Bash
  verbs even with `WebFetch` denied. The sandbox checks the destination against the session host list.

**Reproducibility guardrails (not security, but determinism):**
`setting_sources=["project"]` loads only the repo's `.claude/` config (not the host
machine's user settings), and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` stops auto-memory from
leaking into the system prompt. A third input ignores `settingSources`: on a claude.ai login
the CLI loads the operator account's claude.ai MCP connectors, so the worker also sets
`ENABLE_CLAUDEAI_MCP_SERVERS=false` in the session env to load none of them.

> The OS sandbox is macOS/Linux only. For fully untrusted prompts/repos, still run the
> worker inside a container/VM as the outer boundary (`CLAUDE_AGENT_SDK.md` §14) — the
> sandbox hardens Bash, but defense-in-depth wants an outer boundary too.

---

## 6. Output reference

Returned on the `TaskResult` output (COMPLETED on success, FAILED on agent error — but
never raises for an agent that merely didn't finish):

| Field | Type | Meaning |
|---|---|---|
| `status` | string | SDK result subtype: `success`, `error_max_budget_usd`, `error_during_execution`, or `error_max_structured_output_retries`. |
| `filesChanged` | string[] | Files created/modified in the worktree (git status diff before→after). |
| `result` | string | The agent's final text (capped), when not using a schema. |
| `structured` | object \| null | Validated JSON when `schema` was passed. |
| `structuredAttempts` | array | The last three StructuredOutput payloads the agent submitted, whole (the turn log caps each command at 300 chars), including the ones the CLI's validator rejected. |
| `structuredSalvaged` | boolean | `true` when the session ended `error_max_structured_output_retries` and the worker salvaged `structured` from a rejected payload instead (`common/structured_output.py`: the payload emitted as tagged text inside one string, or raw input the CLI could not parse — untangled and validated against `schema`). The task then reports `status: success`. |
| `sessionId` | string | Session id for resume (present on success **and** error). |
| `turns` | object[] | Per-turn trace: one entry per assistant turn with `turn` (1-based), `commands` (the tool calls run that turn, e.g. `"$ go run main.go"`, `"Write main.go"`), `tools` (raw tool names), `text` (short prose slice), and `tokens`. |
| `numTurns` | int | Scalar count of tool-use round trips the agent took. |
| `tokenUsed` | int | Total tokens (input + output + cache r/w). |
| `costUsd` | float | Session cost in USD. |
| `denials` | string[] | Tool calls blocked by the guard/permission layers. |
| `skills` | string[] | The skills the session was offered (§15). |
| `skillsMissing` | string[] | Skills asked for by name that this worker does not have (or that are over 20 MB). |
| `skillsRequired` | string[] | The skills this role had to apply (cold start). |
| `skillsUnapplied` | string[] | Required skills the answer reported nothing for: the task fails (`skill_not_applied`). |
| `skillFindings` | object[] | What each required skill found (the answer's `skillFindings`). |
| `skillPersonas` | object[] | Each persona's findings, per required skill that reviews in several voices. |
| `backendOverride` | string | Set when a required skill that starts sub-agents moved the session to Claude. |
| `retryable` | bool | (on failure) true for `error_max_budget_usd` — resume instead of restart. |
| `stderr` | string | (on failure) tail of the subprocess's stderr, for diagnosing opaque failures. |

---

## 7. Retry-as-resume

The factory checks one run-wide budget before paid work and as providers report usage.
Use `ceilingUsd` on the workflow. For PR review the historical workflow input is
`maxBudgetUsd`. The session, its reviewer, model switches and child workflows share
that total. A positive balance permits work regardless of the session's own cost.
Where a workflow allows a zero ceiling, it means unlimited spend. Local inference is free.

At exhaustion the factory opens a budget request. Adding funds lets the agent resume
from the saved session when supported. Usage already in flight can arrive after the
balance reaches zero. An endpoint that returns only final usage can be charged only
after it answers. Use provider billing controls when an invoice must stay below a hard limit.

Run `make prove-budget` for bounded model checking and concurrent accounting. The model
checks two providers with cumulative readings from 0 through 3 units, unlimited or
2 units of starting budget, a grant to 4, denial, duplicate observations and final corrections.
It proves decisions against reported usage. It cannot bound unreported provider charges.

Because sessions are keyed to the working directory, the worktree must still exist at the
same path — don't remove it between attempts.

**Multi-host caveat + fix.** Session transcripts are written to the host that ran the
agent (`$CLAUDE_CONFIG_DIR/projects/<encoded-cwd>/*.jsonl`). If Conductor retries the
resume on a *different* worker host, that host has no transcript and the resume silently
starts fresh. To make resume work across hosts, set `CODING_AGENT_SESSION_STORE_DIR` to a
**shared path** (NFS / mounted volume) on every worker: the SDK mirrors each transcript
there and hydrates from it on resume. Verified cross-host: an agent resumed under a fresh
`CLAUDE_CONFIG_DIR` still recalled context written in the first run. (`common/session_store.py`
provides `FileSessionStore`; swap in an S3/Redis adapter by implementing the same async
`append`/`load` protocol.) The worktree path must still match across hosts (shared
worktree volume), same as single-host resume.

---

## Progress reporting (live task updates)

A coding session runs for many turns over minutes; Conductor only sees the final
`TaskResult` when the worker function returns, so without help the task looks frozen
at `IN_PROGRESS` the whole time. The worker pushes **interim `IN_PROGRESS` updates** so
users can watch it work:

- **After every turn** — the SDK wrapper's `on_turn` callback fires as each turn
  completes, and the worker pushes the current output.
- **At least every 10 s regardless** — a background heartbeat thread pushes the latest
  snapshot even when a single turn runs longer than that, so the task never looks stuck.

Each interim update sets task status `IN_PROGRESS` with an `output_data` snapshot:

```jsonc
{
  "status": "IN_PROGRESS",
  "running": true,
  "elapsedSeconds": 18.6,
  "numTurns": 10,
  "tokenUsed": 41234,
  "sessionId": "…",
  "turns": [ /* the same per-turn array as the final output, grown so far */ ]
}
```

Watch it with `conductor workflow status <id>` or the UI — `turns` grows and each
entry's `commands` show what the agent just did (`Write step1.py`, `$ python3 step1.py`).
When the function returns, the poller's terminal update overwrites this with the final
`COMPLETED`/`FAILED` result.

Implementation notes (`common/progress.py`, `ProgressReporter`):

- Uses `TaskResourceApi.update_task` with a `TaskResult` built from the running task's
  ids. Push failures are swallowed — **a progress update never breaks the task**.
- **All HTTP pushes run on the reporter's own background thread.** The per-turn
  `update()` only records the snapshot and wakes that thread — no I/O on the caller.
  This matters because the worker is `async def`: every concurrent `coding_agent`
  task shares one event loop (see below), and a blocking push per turn would stall
  them all.
- Pushes are serialized and monotonic: a guard drops any snapshot that would move
  `turns`/`numTurns` backwards. Progress only ever moves forward.
- Automatic — no workflow or task configuration needed. Requires the worker to reach
  the Conductor server (same `CONDUCTOR_SERVER_URL` it polls with).

### Async worker (AsyncTaskRunner)

The `coding_agent` worker is **`async def`**. conductor-python auto-detects coroutine
worker functions (`inspect.iscoroutinefunction`) and runs them on its **AsyncTaskRunner**:
one event loop per worker process, `thread_count=8` becoming an `asyncio.Semaphore(8)` —
so up to 8 coding sessions run concurrently as coroutines, with no thread pool and no
`asyncio.run()` anywhere in the worker path (`run_coding_agent` is itself async and is
awaited directly). The SDK's `sdk.query` stream is awaited natively; the pieces that
genuinely block are pushed off the shared loop with `asyncio.to_thread`:

- the Codex backend (`run_codex_agent` — blocking subprocess streaming, minutes long),
- the file-tree prime (`git ls-files`) and the before/after `git status` calls,
- `ProgressReporter.stop()` (joins the pusher thread).

`common/claude.py`'s `run_agent` stays a **sync** wrapper (`asyncio.run`) — it serves
sync workers only (gitops' `merge_worktrees`), which run on the classic thread-pool
TaskRunner where no loop is running. Never call it from an async worker.

---

## Operator configuration (environment)

Set on the worker process (not per task):

| Env var | Effect |
|---|---|
| `CODING_AGENT_SETTING_SOURCES` | Default `settingSources` for all tasks. Set to `` (empty) or `none` to load **no** repo config (untrusted-repo lockdown); unset ⇒ `["project"]`. Per-task `settingSources` overrides it. |
| `CONDUCTOR_SKILLS` | Default `skills` for all tasks: `all` (unset), `none`, or names and GitHub links (comma-separated). |
| `CONDUCTOR_SKILLS_<ROLE>` | A role's default skills when a run does not name that role (`CONDUCTOR_SKILLS_REVIEW`, ...): names, or JSON entries such as `[{"name": "conductor-dev:team-review", "required": true}]` (§15). |
| `CONDUCTOR_SKILL_DIRS` | Extra skill folders (path-separated), read after the repository's and before the user's. |
| `CONDUCTOR_SKILLS_HOME` | Where the copied skill folders live (default `~/.csf/cache/skills`). |
| `CODING_AGENT_SESSION_STORE_DIR` | Shared dir enabling cross-host resume (above). Unset ⇒ host-local sessions only. |
| `ANTHROPIC_API_KEY` | Required — the SDK subprocess reads it from the environment. |

---

## 8. Examples

**Conductor workflow task:**
```json
{
  "name": "coding_agent",
  "taskReferenceName": "implement_parser",
  "type": "SIMPLE",
  "inputParameters": {
    "worktreePath": "${setup.output.worktreePath}",
    "prompt": "Implement a JSON-to-YAML converter in Python...\n\nRequirements:...\n\nDone when: `python convert.py in.json` writes in.yaml.",
    "model": "claude-sonnet-4-6",
    "effort": "high"
  }
}
```

**Forcing a structured result** (e.g. a review/decomposition that must be machine-readable):
```json
{
  "prompt": "Analyze the auth module and list every endpoint.",
  "worktreePath": "/repo/.cc-worktrees/audit",
  "schema": {
    "type": "object",
    "required": ["endpoints"],
    "properties": {
      "endpoints": { "type": "array", "items": {
        "type": "object",
        "properties": { "path": {"type":"string"}, "method": {"type":"string"} }
      }}
    }
  }
}
```

**Direct Python (no Conductor):**
```python
from common.coding_agent import run_coding_agent

res = run_coding_agent(
    "Write hello.py that prints 'Hello, World!'. Just write the one file.",
    worktree="/tmp/wt",
)
print(res["status"], res["num_turns"], res["cost_usd"], res["session_id"])
# res also has: ok, result, structured, tokens, denials, turn_log, error
```

---

## 9. Security posture summary

`coding_agent` is "secure by construction": it drives the Claude Agent SDK with the
`dontAsk` permission mode (deny-by-default), a fixed tool allowlist plus a guard hook,
and web access disabled by default. Build planning leads can use the existing research tools
for public examples when supplied references are insufficient. Their prompts restrict searches to
generic terms and forbid sending private project information. Build implementation and round review
keep their existing tool restrictions. Scope is enforced at the worktree boundary by a `PreToolUse`
hook that blocks an out-of-scope write *before* it happens, rather than reverting it
after the fact. The allowlist/denylist and the hook live in `common/coding_agent.py`
and `common/tool_policy.py` (see §10), not in task inputs.

---

## 10. Extending / customizing guardrails

Guardrails live in `common/coding_agent.py` and `common/tool_policy.py`, not in task inputs.
To change them:

- **Add a language/toolchain** not already present: add its scoped `Bash(...)` rule to
  `DEFAULT_ALLOWED_TOOLS`.
- **Tighten or loosen the standing instructions**: edit `WORKER_SYSTEM_APPEND`.
- **Per-task tool surfaces**: `run_coding_agent` already accepts `allowed_tools` /
  `disallowed_tools` / `setting_sources` overrides — the Conductor task
  (`tasks.py`) does not currently forward them. Expose them there **only if** you want
  callers to *tighten* the surface; forwarding them to let callers *loosen* it would
  defeat the deny-by-default design.
- **A second guard** (e.g. block edits to `package.json`): add another `HookMatcher` to
  the `PreToolUse` list. Multiple hooks run in parallel and the most restrictive decision
  wins.

Known gaps to be aware of:

- The allowlist includes scoped build/test entrypoints for the supported JVM, Python,
  JavaScript/TypeScript, Go, Rust, Ruby, .NET, C/C++, Swift, PHP, Elixir/Erlang,
  Haskell, Dart/Flutter, Clojure, Lua, Perl, R, and Zig ecosystems. New toolchains still
  need an explicit `Bash(...)` rule; generic shells stay denied.
- The OS sandbox is macOS/Linux only. On other platforms (or with `sandbox_enabled=False`)
  the worktree guard hook covers only `Write`/`Edit`/`NotebookEdit`, not writes performed
  inside a `Bash` interpreter — so on those platforms keep the outer container boundary.
- `setting_sources` defaults to `["project"]`, which loads a repo's `.claude/settings.json`
  (its hooks and allow rules) — fine for trusted repos. For untrusted input, lock it down
  with `settingSources: "none"` per task or `CODING_AGENT_SETTING_SOURCES=` on the worker.

---

## 11. Backends: Claude Agent SDK (default), OpenAI Codex, or Google Antigravity

The worker runs on any of three engines behind one result contract. Pick per task with
the `agent` input; if omitted it's **inferred from the model id** (`gpt-*`/`o*`/`codex-*`
→ codex; `gemini-*` → antigravity; `claude-*` or unset → claude). All produce the same output
dict (`status`, `result`, `structured`, `turns`, `sessionId`, `tokenUsed`, `costUsd`, …)
plus an `agent` field recording which ran.

- **Claude** (`common/coding_agent.py`) — the locked-down Agent SDK path (dontAsk + tool
  allowlist + `PreToolUse` worktree-escape hook + `sandbox`), all of §1–§10.
- **Codex** (`common/codex.py`) — the official **`openai-codex` Python SDK** (verified
  against 0.1.0b3): `AsyncCodex` controls the local codex app-server over JSON-RPC
  (the wheel bundles its own runtime; reuses `~/.codex` auth). Native async on the
  worker's event loop, native `output_schema` structured output, `effort`
  pass-through, `thread_resume` sessions, `ApprovalMode.deny_all` (nothing ever blocks
  on an approval — the sandbox governs), and typed per-item notifications for the live
  trace. The harness does not install a watchdog or deadline around the turn.
  **CLI fallback**: set `CODEX_DRIVER=cli` (or uninstall the SDK) to shell
  `codex exec --json` like before — escape hatch while the SDK is beta.
- **Antigravity** (`common/antigravity.py`) — Google's **`google-antigravity` Python SDK** (verified
  against 0.1.24), which replaced the Gemini CLI (2026-12). The wheel bundles Antigravity's own agent
  runtime (`localharness`) and the SDK drives it over stdio: one `Agent(LocalAgentConfig(...))` per
  session, `agent.chat(prompt)`, the tool calls streamed for progress. What it does on a host was
  measured before the driver was written, and the driver's rules rest on it:
  - **Writes**: the session's only workspace is the worktree; the runtime itself refuses a file tool
    outside it (read or write), and the harness's policy handler (`ask_user` on `create_file`/`edit_file`,
    no person asked) refuses `.git` and anything outside the tree or a granted root. Both kinds of refusal
    are reported in `denials`; the handler's are `denied_writes` too.
  - **Commands**: `run_command` runs in the runtime's sandbox (Seatbelt on macOS, namespaces on Linux):
    no writes outside the workspace, **no network**. A command that needs the network (a package install)
    runs through the harness as `.cc-cache/bin/with-network <command>`, and Docker as `docker …`
    (`common/docker_relay.py`, both relayed to the host). A host without the sandbox gets no
    `run_command` at all, and the session says so in `denials`; an agent never runs commands unsandboxed.
  - **Off**: `run_workflow` (it ran Python with `run_command` denied), sub-agents (they would spend
    outside the harness's accounting), `schedule`, image generation, `ask_question` (nobody answers), and
    the web tools unless the task allows the web.
  - **Settings**: `app_data_dir` is `~/.csf/antigravity/app`, so the person's own
    Antigravity settings, skills and memories are never loaded; conversations are saved under
    `~/.csf/antigravity/conversations`.
  - **Auth**: `ANTIGRAVITY_AUTH` = `key` (`GEMINI_API_KEY`, also read from `~/.gemini/.env`), `adc`
    (Vertex AI with `gcloud auth application-default login` or a service-account file in
    `GOOGLE_APPLICATION_CREDENTIALS`, plus `GOOGLE_CLOUD_PROJECT` — else gcloud's active project — and
    `GOOGLE_CLOUD_LOCATION`, default `us-central1`), `express` (Vertex AI express mode, `GOOGLE_API_KEY`),
    or `auto` (the first of those that is set up). `make auth` says which one is used; a key's value is
    never logged. A bad key ends the session with an error naming the mode and where its credential came
    from.
  - Antigravity reports usage to the shared run ledger. An exhausted provider quota is a limit the
    task waits out, as for the other backends.

**Shared regardless of backend:** worktree creation, the file-tree prime (§4
`includeFileTree`), progress reporting, and retry-as-resume.

### Parity matrix

| Capability | Claude | Codex | Antigravity |
|---|---|---|---|
| Edit vs read-only | tool allowlist + `dontAsk` + guard hook | `-s workspace-write` vs `-s read-only` (read-only inferred when `tools`⊆{Read,Grep,Glob}) | file tools and `run_command` disabled in a read-only session (same inference) |
| Write boundary | `PreToolUse` hook + `sandbox` | Codex `workspace-write` sandbox | the runtime's workspace (the worktree) + the harness's `ask_user` handler (no `.git`, granted roots only) |
| Command sandbox | `sandbox` (approved domains) | Codex sandbox | runtime sandbox, no network; `with-network`/`docker` through the harness |
| Structured output | `output_format` (schema) | native `output_schema` param (schema **auto-normalized** to OpenAI strict) | native `response_schema` (put on the SDK's finish tool); one corrective turn when the answer is missing |
| Model, effort | `model`, `effort` | `model` (thread param), `effort` | `ModelTarget(name)`, `effort` → thinking level (`minimal`…`high`, `xhigh`/`max` → `EXTRA_HIGH`) |
| Session resume | `resume` session_id | `thread_resume(thread_id)` | `conversation_id` + saved conversation (`CREATE_OR_RESUME`) |
| Progress / turns | `AssistantMessage` loop (per turn) | streamed SDK notifications (per item) | streamed tool calls (per call) |
| Skills | listed in the prompt; folder in `add_dirs`; own listing off (`skills: []`) | listed in the prompt (sandbox reads anywhere); own listing off (`skills.include_instructions=false`) | the run's skill folders as `skills_paths`, which the runtime lists itself (no second listing in the prompt); the person's own skills are not loaded |
| Cost | native USD | **estimated** from tokens (`cost.py` OpenAI rates) | **estimated** from tokens (`cost.py` Gemini API rates; thinking billed as output, cached reads apart) |
| No-ops | — | `fallbackModel`, `settingSources`, `session_store`, `allowedDomains`, fine-grained `allowedTools`/`disallowedTools` (`effort` IS honored by the SDK driver) | `fallbackModel`, `settingSources`, `session_store`, `allowedDomains`, fine-grained tool lists |

### Mixing backends

The model policy (docs/model-profiles.md) picks the backend and model per role, so a run can plan on
one engine and build on another. **Cross-backend model guard:** if a `model` id belongs to a different
backend than the selected `agent`, the worker drops the model and uses that backend's own default —
logged as a warning — instead of failing on a provider 404.

**Local models:** a profile tier marked `"endpoint": "local"` runs its model at the operator's own model server
(Ollama or another), under the same backend with the same guardrails; only the model's address differs, and the
cross-backend model guard does not apply to it. What each SDK is given, the settings and the measurements are in
[Models and profiles](model-profiles.md#local-models). The endpoint and the server's `host` are a tier's fields, not
task inputs.

**Prerequisites:** whichever backends the run selects must be installed and authenticated on
the worker host — `codex` (`OPENAI_API_KEY` / `codex login`) and/or Antigravity (`google-antigravity`
is in `workers/requirements.txt`; a credential as above).

---

## 12. Remote git / GitHub (gitops)

The `gitops` module also owns **remote** operations, so the harness can work against real
GitHub repos end to end: clone a repo, push a change branch, and open / inspect / merge
pull requests. Transport (clone/fetch/pull/push/remote) is provider-agnostic `git`; the
`pr_*` tasks are GitHub-specific and shell out to the **`gh` CLI**.

**Auth (one model for both).** `gh` must be authenticated on the worker host
(`gh auth login`, or `GH_TOKEN` / `GITHUB_TOKEN` in the worker env). The first remote task
per process runs `gh auth setup-git`, which registers `gh` as git's credential helper —
so plain `git push/pull/fetch/clone` over HTTPS use gh's token with no URL munging. If gh
isn't authenticated, remote tasks fail with a clear message; local-only flows are
unaffected.

| Task | What it does | Key inputs |
|---|---|---|
| `git_clone` | Clone a remote repo (optionally shallow / a specific branch). | `repoUrl`, `dest?`, `branch?`, `depth?` |
| `git_push` | Push a branch to a named remote or authenticated URL, optionally under another destination branch. `--force-with-lease` only when requested. | `repoPath`, `branch?`, `destinationBranch?`, `remote?`, `remoteUrl?`, `setUpstream?`, `forceWithLease?` |
| `pr_create` | Open or reuse a PR with exactly one concise `## Summary` paragraph. Issue-backed runs use the repository issue template's primary field when available. Returns `{number, url, body, summarySource}`. | `repoPath`, `title?`, `summary?`, `issueBody?`, `base?`, `head?`, `draft?` |
| `pr_checkout` | Check out an existing PR by number so the harness can iterate on it. | `repoPath`, `number`, `repo?` (upstream PR owner/name), `branch?`, `force?` |
| `pr_comments` | Consolidate a PR's feedback (conversation + reviews + inline), skipping harness-authored comments; returns metadata + a single `feedback` blob + `hasFeedback`. | `repo`, `number` |
| `pr_diff` | A PR's unified diff (capped) + changed files, via `gh pr diff` (feeds the read-only reviewer). | `repo`, `number` |
| `pr_submit_review` | Post exactly one formal review via the reviews REST API. Supports APPROVE and REQUEST_CHANGES; falls back to a summary-only review if an inline line does not anchor to the diff. | `repo`, `number`, `structured`, `event?` |

Transport tasks retry (2×, exponential backoff) for transient network blips. A swarm run started
from a link clones, pushes and opens its pull request through `swarm_intake` and `swarm_publish`;
`ship_run` pushes a finished run and opens its pull request with `git_push` and `pr_create`. Code: `common/git.py` (transport) + `common/github.py` (gh/PR ops) + the
`@worker_task` wrappers in `gitops/tasks.py`.

**Workflow `pr_review`** reviews a PR and produces one draft. The default `reviewMode` is `quick`.
With `reviewMode: "detailed"`, `pr_diff` partitions files for a dynamic fork of read-only agents.
The lead receives their reports after the join and retains its session for follow-up questions.
See [Review modes](REVIEW.md#starting-a-review) for sizing and budget allocation.

`git_clone → pr_comments → pr_checkout → pr_diff → parallel readers (detailed only) → coding_agent (read-only + review schema)
→ normalize_review → [optional human decision] → pr_submit_review`. The review *analysis reuses `coding_agent`* — a **read-only** run
(`tools:["Read","Grep","Glob"]`, no write/Bash) with an `output_schema`
(`{summary, verdict, comments:[{path,line,body}]}`), exactly the planner's read-only+structured
pattern. The diff is **pre-computed** (`pr_diff`) and injected so the reviewer stays read-only
(it cannot modify the PR). Normalization removes approval prose: no findings becomes exactly
`LGTM`; findings become `Changes requested.` plus anchored comments. Without a human gate these
map to APPROVE and REQUEST_CHANGES respectively. With the review gate (`approve:true`), Approve
submits APPROVE with the selected comments, Request changes posts the human feedback as REQUEST_CHANGES without
approval, Investigate further privately resumes the same read-only reviewer and replaces the
draft with a complete refreshed review, and Later leaves the WAIT unresolved and posts nothing.
Each private answer is retained in `investigationHistory`; no investigation action reaches GitHub.

The CLI examples here use shared queues. For a default local worker, pass the same inputs
using the [domain-aware request](quickstart.md#review-a-pull-request). Keep `approve: true`
to review the draft before anything is posted.

```bash
conductor workflow start -w pr_review -i '{
  "repo": "https://github.com/you/your-repo.git",
  "prNumber": 4,
  "approve": true
}'
```

### Approval and revision gate

`pr_review` with `approve:true` waits at its `review_gate` WAIT task with the draft review.
An approver completes that task with one of these actions:

- **Approve** — post the selected comments and approve the PR.
- **Investigate further** — ask a private question, resume the read-only reviewer, and return to the
  gate with a complete refreshed review. Five passes are available by default.
- **Request changes** — post the approver's feedback as REQUEST_CHANGES, without approval. It is the
  final review content, not a request for an agent to rewrite comments.
- **Stop** — record the outcome and end before posting.

Leaving the task open publishes nothing. Each decision is a `COMPLETED` WAIT signal with a decision
payload, sent to the execution that owns `review_gate`.

```bash
# Start a review with an explicit human publication decision.
conductor workflow start -w pr_review -i '{
  "repo":"you/repo",
  "prNumber":4,
  "approve":true
}'

# Human Request changes; use the workflow ID that owns review_gate.
conductor task signal-sync --workflow-id "$WID" --task-ref review_gate \
  --status COMPLETED --output '{"action":"revise","approved":false,"feedback":"Add a regression test for the retry path."}'
```

## 13. Prompt templates (user-supplied instructions)

Each workflow ships a well-tuned built-in prompt for its agent step, but you can **fully
override** that prompt — to encode house style, a review focus, domain rules, etc. — from
layered sources, resolved in `coding_agent` (`common/templating.py`, choke point
`coding_agent/tasks.py`). Highest precedence first:

1. **Explicit input** — a per-step `*PromptTemplate` workflow input: either inline text, or
   `@repo/relative/path` to read the prompt from a file in the checkout (e.g.
   `"reviewPromptTemplate": "@.github/review-guide.md"`). Lets you keep the prompt "somewhere"
   of your choosing; a missing/blocked path falls through to the tiers below.
2. **Repo-resident** — a `.conductor/<templateKey>.md` file committed in the *target repo*,
   read from the checked-out worktree. Version-controlled, applies to every run on that repo
   with no payload change (the natural fit for automation/CI).
3. **Shipped default** — `workers/defaults/prompts/<templateKey>.md`, the **canonical built-in
   prompt** the worker uses by default (one file per key, in `{{placeholder}}` form). This is
   the single source of truth for the defaults: the console seeds new templates from these exact
   files, and editing a file changes the default the worker runs. (A last-resort inline `prompt`
   in the workflow JSON remains only as a safety net if a default file is ever missing.)

Every override has a paired `*PromptTemplateSource` workflow input naming where the text came from
(for example `user:~/.csf/templates/security.md`, `input:inline`, or
`repo:<path>`). The worker does not trust that label to resolve content. It records the actual result
as `output.promptTemplate` with `requestedSource`, `resolvedSource`, `templateKey`, and `sha256`.
Typical resolved sources are `input:inline`, `repo:@.github/review.md`, `repo:.conductor/pr_review.md`,
`bundled:pr_review`, and `workflow:inline-prompt`.

The template becomes the agent's **user prompt** (uniform across Claude/Codex/Antigravity — no
system-prompt/backend changes). The `WORKER_SYSTEM_APPEND` guardrail text and the structured
**output `schema` stay harness-owned**, so a fully custom `pr_review` template still yields the
`{summary,verdict,comments}` that `pr_submit_review` needs — the schema is the safety net.

**Rendering.** A chosen template is filled against a `promptContext` map: `{{key}}` placeholders
are substituted, and any *unused* non-empty context entry is appended under a `## Context`
trailer — so a persona-only template still receives the runtime context (diff/feedback/…).
Placeholders with no matching context key are left literal.

**Per-workflow inputs, templateKeys, and context:**

| Workflow | Input | templateKey (repo file) | context placeholders |
|---|---|---|---|
| `pr_review` | `reviewPromptTemplate` | `.conductor/pr_review.md` | `{{diff}}`, `{{feedback}}`, `{{guidance}}` |
| `pr_review` follow-up | `reviewInvestigationPromptTemplate` | `.conductor/pr_review_investigation.md` | `{{question}}`, `{{guidance}}`, `{{currentReview}}`, `{{history}}`, `{{diff}}`, `{{feedback}}` |
| `swarm_coder` | none | `.conductor/swarm_coder_<role>.md` (`assess`, `plan`, `section`, `work`) | the role's own context |
| Legacy `swarm` | none | `.conductor/swarm_<role>.md` (`swarm_plan`, `swarm_work`, `swarm_review_item`, `swarm_evaluate`, …) | the role's own context |

`.conductor/swarm_work.md` is the high-value one: a backend-portable coding-guidelines file applied
to every swarm implementer (like CLAUDE.md, but cross-backend and workflow-scoped). The canonical
text for every key lives in `workers/defaults/prompts/` — copy one as the starting
point for your own `.conductor/<key>.md` or `*PromptTemplate`.

```bash
# explicit input (full override of the review prompt):
conductor workflow start -w pr_review -i '{
  "repo": "you/repo", "prNumber": 4, "approve": true,
  "reviewPromptTemplate": "You are a security reviewer. Focus on authz, input validation, and secret handling. Diff:\n{{diff}}",
  "reviewPromptTemplateSource": "cli:inline-security-review"
}'
# or commit .conductor/pr_review.md in the repo and just:
conductor workflow start -w pr_review -i '{"repo":"you/repo","prNumber":4,"approve":true}'
```

**Security / trust.** The repo-resident layer is a repo-controlled injection vector (like
`CLAUDE.md` via `settingSources`) — trust it the same as the code. For untrusted repos disable
it in the worker env: `CODING_AGENT_REPO_TEMPLATES=0` (this also disables `@repo/path` reads,
which pull repo content). An explicit inline `*PromptTemplate` input is unaffected; a
`templateKey` is basename-sanitized so it can't escape `.conductor/`, and `@path` is guarded so
it can't escape the worktree.

## 14. Repository guide (AGENTS.md)

So an automated run needs zero payload to know **how to build, test, and review a repo**, the
worker reads a repo "agent guide" from the checked-out worktree and **prepends it to the prompt
for every `coding_agent` call** — all backends (Claude/Codex/Antigravity) and the read-only review /
plan steps alike. Discovery order (first existing, non-empty root file wins):

`AGENTS.md`  →  `AGENT.md`  →  `CLAUDE.md`

`AGENTS.md` is the cross-tool standard; `CLAUDE.md` is kept as a fallback so Codex/Antigravity also
benefit. It's injected into the **user prompt** (not a system channel Codex/Antigravity lack), cold
start only (a resumed session already saw it), and capped (~24k chars). This is separate from,
and complementary to, the prompt-template layers in §13: the guide is *context* (repo
conventions), the template is the *task prompt*.

- **No double-load for Claude.** Claude already ingests `CLAUDE.md` natively via
  `settingSources: ["project"]`; when the discovered guide is `CLAUDE.md` and that's active, the
  harness skips re-injecting it. `AGENTS.md`/`AGENT.md` are always injected (nothing else reads
  them).
- **Toggle.** On by default. Disable per task with `includeRepoGuide: false`, or fleet-wide with
  the worker env `CODING_AGENT_REPO_GUIDE=0` (same trust rationale as `CODING_AGENT_REPO_TEMPLATES`).

Put build/test/lint commands, architecture notes, and review priorities in `AGENTS.md`; every
harness run on that repo — local or CI — picks them up automatically.

## 15. Skills (every backend)

A skill is a folder with a `SKILL.md` (front matter `name` and `description`, then instructions) and
the scripts or references it ships. Each CLI finds skills on its own and in its own folders (Codex in
`~/.codex/skills` and `~/.agents/skills`, Gemini in `~/.gemini/skills` and `~/.agents/skills`, Claude
with only project settings in none), so the same run used to see different skills on each backend and
each host. The worker keeps one list instead (`common/skills.py`):

- **Where it looks**, the first skill of a name winning: the repository's `.agents/skills`,
  `.claude/skills`, `.codex/skills`, `.gemini/skills` (only when the session loads project settings:
  an untrusted repository's skills are as repo-controlled as its settings), then `CONDUCTOR_SKILL_DIRS`,
  then the skills the harness installed from a link (`~/.csf/skills`), then
  `~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/skills`. A skill is a
  direct sub-folder holding `SKILL.md`; dot-folders (Codex's `.system`) are not read, since those skills
  drive one tool's own runtime (Codex's in-app browser, say).
- **Claude Code plugins**, last: the skills (`skills/<name>/SKILL.md`) and commands (`commands/<name>.md`)
  of every plugin in `~/.claude/plugins/installed_plugins.json` (`$CLAUDE_CONFIG_DIR` when set), at the
  installed version (the newest of a plugin's installs), named `<plugin>:<name>` as Claude Code names
  them; a plugin `settings.json` switches off (`enabledPlugins`) is left out. A command has no `SKILL.md`
  front matter: its description is its own front matter's, else its first line. A plugin's skill reads the
  plugin's references and personas, so the whole plugin is copied with it and the listing says where the
  plugin's folder is. The plugins are only read. A build run on example-project could not use
  `conductor-dev:team-review`, which a person then used to find what the run's own review had missed.
- **Which ones**: the `skills` input (`all`, `none`, names or links; unset is `CONDUCTOR_SKILLS`, else
  all). A swarm run settles them once in `swarm_setup` (a name nobody installed stops the run there) and
  hands them to every agent of the run by role, always as `{"*": [...], <role>: [...]}` (`setup.output.skills`).
- **By role**: `skills` may instead be an object (or its JSON) giving a role its own:
  `{"*": ["all"], "review": [{"name": "conductor-dev:team-review", "required": true, "subagents": true}],
  "code": ["conductor-dev:conductor-bug-fix"]}`. The roles are the model policy's (`design`, `plan`, `code`,
  `review`, `judge`, `scribe`); `*` is every agent, and unset it is `CONDUCTOR_SKILLS`, else all. An agent is
  offered `*` and its own role's list; a role the run does not name has the worker's `CONDUCTOR_SKILLS_<ROLE>`
  (for example `CONDUCTOR_SKILLS_REVIEW`), so a team can always review with its own skill. A session's role is
  its `modelRole`, or `skillRole` when the step names one: the lead's round review runs on the review models and
  takes the lead's (`design`) skills, not a reviewer's. The console's launch form has the run-wide field and
  "Skills by role" under Advanced: a row per role, each skill picked from what the run's worker has installed
  (`GET /api/skills`, asked of that worker when it is another machine), with Required (and a note when the skill starts
  sub-agents) and, for a required review skill, the loop's threshold and pass cap. A name the worker does not have is shown in red before
  launch. On a Conductor repository (`conductor-oss/conductor`, read from the link or the
  folder's git remote, a clone of a clone followed one step) the rows start filled in with the conductor-dev plugin's
  skills, each for the role it fits and team-review required of reviewers (`common/skills.py` `SUGGESTED`), when the
  worker has them.
- **Personal defaults** live under **Settings → Skills** in the console. Choose **All run types** or
  a particular workflow (Build, QA, Product, Deploy or Pull request review). Save as many skills
  as needed for each role. A workflow-specific list replaces the common list for that role. Other roles inherit
  their common list. The launch form, including New QA run, shows the selection and accepts one-run edits.
- Authenticated calls to `POST /api/launch` resolve omitted skills for the signed-in actor on the server.
  Precedence per role is the launch override, the person's workflow default, their all-run default, the
  repository suggestion, then the worker environment. For example, `"values":{"skills":{"review":[]}}`
  clears the review-specific list for one run and inherits the other roles. A standalone `"skills":"none"`
  bypasses personal and repository selections. Workers still apply their configured environment fallbacks.
  The resolved selection travels with the workflow input. Direct Conductor starts have no console identity
  and use their explicit input and worker configuration.
- `GET /api/me/skills?workflow=product` returns the signed-in user's saved `defaults` and `inherited`
  all-run settings. `POST /api/me/skills` replaces the selected scope, for example
  `{"workflow":"product","defaults":{"plan":["product-brief"],"review":[{"name":"team-review","required":true}]}}`.
  Use `"*"` for all run types or save an empty defaults object to reset a scope.
- **Required skills**: an entry with `"required": true` is a step of that agent's task. The prompt says so after
  the listing (on every backend, cold starts only: a resumed session applied it when it started), and the answer
  must carry `skillFindings`: per skill its `summary`, its whole `report` and its `findings` (`severity` blocking,
  major, minor or nit; `title`, `file`, `detail`, the `persona` that raised it, and `sameAs`/`newEvidence` for a
  finding seen before). An answer with no entry for a required skill fails the task (`status:
  skill_not_applied`, `skillsUnapplied`), and a swarm item whose review did that is not accepted. `pr_review`
  takes the same `skills` input and hands it to its review agent. A required skill the session's worker does not
  have, or that is over 20 MB, fails the step at once and for good, naming the skill: every try would have told the
  agent to apply a skill it was not given. `swarm_setup` refuses any named skill over 20 MB, `all` beside it or not.
- **Skills that start sub-agents**: a required skill whose own instructions tell the agent to start sub-agents (a
  sentence that dispatches, starts, spawns or runs sub-agents, or calls the `Task` or `Agent` tool, as team-review's
  "Dispatch one subagent per persona" does, with no "do not", "never" or "without" before it), or an entry a run marks
  `"subagents": true`, runs its role on Claude whatever the model
  profile says (the role's first Claude model in the profile, else Claude's default), because another backend would
  run the skill's sub-agents one after another in one session and they would no longer review independently. The
  session gets the sub-agent tool (`Agent`, also `Task`): available, allowed, and off the refused list. The
  output says so (`backendOverride`) and the run's page shows it. The sub-agents' spend is the session's spend.
  It is read from the skill, not asked of the person: the launch form shows it as a note ("Starts sub-agents: runs
  on Claude") on a required skill, never as a choice.
- **The review loop** (`common/skill_review.py`, build runs): a round's item reviews are one pass of the required
  review skill, each finding counted once and named by an id that survives a moved line. The lead reads them at its
  round review (`skillReview` in the reports, and in each item's review notes) and rules on each in
  `findingRulings`: `fix` (an item that names the id in `fixes`) or `decline` with its reason. A finding left
  unruled is handed out like a red check (`round_rules`, one group, `review-findings`), and nothing is green
  while one is open. A reviewer is shown what was found before (`skillHistory`, read once per round by its dispatch
  and handed to every item) and names a repeat with `sameAs`.
  The loop stops when the last pass finds nothing at the threshold (**clean**; `threshold` on the entry, default
  `major`; minor findings and nits never hold it), when every finding left was declined (**settled**; a declined
  finding that comes back without new evidence stays declined), when the open count has not fallen for two passes
  in a row or a fixed finding came back twice (**not converging**), or at `maxPasses` passes (default 3, the
  **cap**), inside the run's `maxRounds` and ceiling; the last two post an escalation with what is open and do not
  loop again. Each round's pass, rulings, decision and each review's personas are a `skill_pass` fact; the run's
  page shows the passes, the findings with their rulings, why the loop stopped, and each persona's findings (from
  the answer's `persona`, else from the skill's saved report, one `## <persona>` section each). QA and product runs require the skill of their agents the same way, without the loop: their rounds are decided by
  their own steps.
  An implementer handed a finding it holds to be wrong leaves the code unchanged and names it in its answer's
  `disputes` with its evidence; the lead reads it beside the finding (`skillDisputes`) and rules on it like any
  other: a decline closes it, and the lead decides, never the implementer.
- **Installing from a link**: an entry that is a GitHub repository link (`https://github.com/owner/name`,
  optionally `/tree/<branch>/<folder>`) is fetched, and every skill it holds (each folder with a
  `SKILL.md`) is installed in the harness's own folder, `~/.csf/skills/<name>`; the link
  then stands for those names. The user's own skill folders are never written. The link is fetched each
  time a run names it, which is how an installed skill is brought up to date; a skill whose content has
  not changed is left as it is. Symbolic links in the fetched repository are not copied (one could
  point at any file on the host). An installed skill stays installed: later runs get it under `all` or
  by name, and it is read ahead of a copy of the same name in a CLI's folder. `swarm_setup` reports
  what it installed in `skillsInstalled` (link, names, commit). Whoever may start a run may name a
  link, as they may already name the repository whose code the agents run.
- **How**: the chosen skills are copied into a folder named by their content
  (`~/.csf/cache/skills/<digest>`; `node_modules`, `.git` and virtualenvs left out, any
  skill over 20 MB skipped and reported), so an agent never writes into the user's own skills and a
  changed skill is a new folder; a copy whose content no longer matches its name is rebuilt. The
  prompt lists each skill's name, description and `SKILL.md` path, for every backend the same way, and
  tells the agent to read the whole `SKILL.md` when a part of its task matches. Claude gets the folder
  as an additional directory; Codex's sandbox reads anywhere. Each CLI's own listing is off, so
  nothing is listed twice and nothing the run did not choose appears. Antigravity is the exception:
  its runtime lists the skills it is given (`skills_paths`, the run's folder only, with its own
  app-data folder under the harness home), so the prompt does not list them a second time.


## 16. Test runs with an expected duration

A test that runs far past how long it usually takes is hung, not slow, and is stopped to be investigated rather than waited on (`common/test_budget.py`). Every session's `.cc-cache/bin`, first on its `PATH` on every backend and on the harness's own check runs, wraps the common test runners (`node --test`, `npm`/`pnpm`/`yarn test`, `npx vitest|jest|mocha|ava|tap`, `pytest`, `go test`, `cargo test`, `mvn test|verify`, `gradle test|check`); anything else passes straight through (`npm` installs still take the tree's install lock). A test run gets its own process group and a budget of 3× its longest recent finished run in this tree plus 20 s (at least 30 s; history in `.cc-cache/test-times.json`); with no history, the tool's first-run default (120 s for `node --test`, 180 s for npm-style and `pytest`, 300 s for `go`/`cargo`, 600 s for Maven/Gradle). `TEST_BUDGET_S=<seconds>` sets it for a suite that truly needs longer. Past the budget the whole group is stopped, the run exits 124, and the agent reads what usually hangs a test (a server, socket, timer or child it never closed; a fixed port a teammate holds; an unbounded wait) and is told to find the cause before running it again. When the agent's own command timeout kills the wrapper, the wrapper stops the group too, so no test process is left holding a port. `node --test` also gets `--test-force-exit`, so a suite that leaves a handle open exits once its tests are done. The swarm's acceptance checks follow the same rule in `swarm_measure` (`execute(expected_s=)`): 3× the check's longest recent run plus 60 s, from `.cc-cache/check-times.json`; a first run has no budget and only the progress rule.

Measurement owns acceptance commands. The worker asks implementers, item reviewers, check
authors and integration reviewers to inspect the scripts and use their recorded results.
Claude and Antigravity preflight direct shell commands. The shared test runner wrappers also
compare invocations with the registered `command`, `fixCommand` and script path on all backends.
Other development commands remain available. A check-strength verifier can exercise an existing
check on a deliberate mutation. Other verifiers can run their own new probes. This catches
ordinary duplicate invocations. It cannot detect arbitrary equivalent programs or commands
that bypass the wrappers on backends without a preflight hook.

The runner records commands, durations, outcomes, sessions and tree digests in
`.cc-cache/test-runs.jsonl`. Eligible development commands can reuse an earlier result on
the same tree. The measurement planner decides which acceptance results to reuse.
See [measurement and review](MEASUREMENT.md#when-a-round-needs-the-architect).
