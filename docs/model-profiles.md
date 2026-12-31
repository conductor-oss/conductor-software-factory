# Models and profiles

Every workflow accepts the same model-policy envelope. Leave it blank to use the resolved
default (the console's user policy for runs it launches; otherwise bundled `standard`), select a named profile
with `modelProfile`, or attach a declarative policy snapshot with `modelPolicy`. The policy selects roles—not just one model—so planning, coding,
review, judging, and summarizing can use different backends.

## Quick start

The console creates one editable policy in the factory database on first use.
Files mode uses `$CSF_HOME/model-profiles/models.json`. Edit the policy under
**Settings → Models**; a save is validated by the workers' own rules before it is written. **New profile** there
makes a profile as a copy of one that exists (a name of letters, digits, dots, dashes and underscores): change its
roles, then save.

For a local API start, follow the [domain-aware example](quickstart.md#advanced-command-line-launch).
The bundled `standard` profile includes both Claude and Codex. The console passes a separate
policy with [single-provider profiles](#the-consoles-starter-profiles). Sending only a console
profile name to a worker without its policy may fail resolution.

## Resolution and overrides

The worker resolves policy in this order: bundled defaults, repository
`.conductor-code/models.json`, the console/inline snapshot, the selected profile variant, nonblank
legacy agent/model inputs, then `modelOverrides`. Repository policy is read from the prepared
worktree; `modelsConfig` may select another **relative** path inside that worktree.

Use `modelOverrides` for a deliberate role-level exception. Backend/model combinations are
validated and a mismatch fails before agent or repository mutation. A role selects the backend,
model and effort. All roles share the [run budget](CODING_AGENT_WORKER.md#7-retry-as-resume).
The factory ignores legacy turn and spending caps in profiles, task inputs and saved resolutions.

```json
{
  "modelProfile": "standard",
  "modelOverrides": {
    "review": { "agent": "codex", "model": "gpt-5.6-terra" }
  }
}
```

The console copies the user policy and its canonical SHA-256 into every launch's inputs. That makes re-runs durable even if the local policy file later changes. Run details show
the effective role tiers, policy-source hashes, cost labels, and any diversity warning.

## Bundled profiles and roles

Policy version 1 is data-only JSON: it may define profiles, `design`, `plan`, `code`, `review`,
`judge`, and `scribe` roles, tiers, review-loop settings, budgets, and prices. It cannot define
commands, environment variables, or credentials.

| Profile | Intended use | Role behavior |
|---|---|---|
| `legacy` | Compatibility with one-pass Claude-style runs | Claude roles, no automatic profile selection. |
| `trivial` | Small, low-cost changes | Sonnet producers, two review rounds, lower caps. |
| `standard` | Default | Opus design/plan; Sonnet then Opus coding; Codex (`gpt-5.6-terra`) review/judge; Haiku scribe; eight rounds. |
| `full` | Large or high-confidence work | Standard mapping with twelve rounds and larger aggregate caps. |

Every shipped Codex tier names its model. An empty Codex model in your own policy means the
**Codex CLI default**, priced as `codex:default` (never as a Claude model); that default changes with
Codex releases and may not be available to your sign-in (a ChatGPT-account sign-in refused
`gpt-6.1-sol`), so name the model. Provider-reported cost is authoritative. Policy prices supply explicitly marked
estimates when a backend cannot report actual cost. If bundled Codex review/judge is unavailable,
the resolver can fall back to Opus and records a prominent diversity warning; explicit user
overrides fail closed unless they provide their own fallback tier.

### Workstream coding ladder

Each build workstream starts at tier zero, including when a sibling is already using a stronger model.
The default Anthropic coding ladder is Sonnet low → Opus medium → Opus high → Opus xhigh → Fable high.
Under **Settings → Models**, edit the ordered tiers of the `coding_loop` role to change this sequence.
Profiles without this role use their existing `code` tiers, including single-model and local profiles.

The factory records the workstream, test command, source tree and result. A fresh assertion failure
promotes the next coding attempt by one tier. Several failures on one attempt earn one promotion.
A replay of the same failed inputs, a blocked test and a passing check earn none. Other workstreams
keep their own tiers. The parent controls which work needs another pass and retains its five-pass
limit and shared run budget.

## Current provider catalog

The policy files are the executable source of truth. This table is an operator-facing catalog
snapshot for the supplied policies; update the policy and this table together when changing a
default. Confirm availability and contractual pricing with the provider before production use.

| Provider | Model ID | Input / output USD per MTok | Suggested role |
|---|---|---:|---|
| Anthropic | `claude-opus-4-8` | 5 / 25 | Design, planning, escalation |
| Anthropic | `claude-sonnet-5` | 3 / 15 | Default coding tier |
| Anthropic | `claude-haiku-4-5` | 1 / 5 | Scribe and low-cost work |
| OpenAI | `gpt-5.6-sol` | 5 / 30 | Complex reasoning/coding |
| OpenAI | `gpt-5.6-terra` | 2.5 / 15 | Balanced Codex review/coding |
| OpenAI | `gpt-5.6-luna` | 1 / 6 | Cost-sensitive work |
| Google | `gemini-4-carbon` | 4 / 20 | Design, planning, judging, top coding tier |
| Google | `gemini-4-neon` | 3 / 15 | Review, escalation |
| Google | `gemini-4-hydrogen` | 1.5 / 7.5 | Second coding tier |
| Google | `gemini-3.8-flash` | 0.75 / 3.75 | First coding tier, scribe |

Anthropic’s [models overview](https://platform.claude.com/docs/en/about-claude/models/overview)
OpenAI’s [model catalog](https://developers.openai.com/api/docs/models) and Google’s
[Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) are the authoritative
availability and pricing references. The provider catalogs may include newer models than this
policy snapshot; a new provider model does not change a running harness until an operator edits
policy.

## The console's starter profiles

The console's policy file starts with one profile per provider, each using only that provider's
models: `anthropic-standard` (the default), `openai-standard` (Codex) and `google-standard`
(Antigravity: `gemini-4-carbon` for design, planning and judging; coding climbs `gemini-3.8-flash` →
`gemini-4-hydrogen` → `gemini-4-neon` → `gemini-4-carbon`; `gemini-4-neon` reviews;
`gemini-3.8-flash` writes summaries). Choose one at launch, or make it the `defaultProfile`. A file
written before a profile existed is never overwritten: add the profile under **Settings → Models**.

A policy written for the Gemini CLI (`"agent": "gemini"`) still resolves: it runs on Antigravity, and
the run's warnings say so.

### Google thinking levels

The Google adapter maps `xhigh` and `max` to `high` on `gemini-4-carbon` and
`gemini-3.8-flash`. Both rejected the SDK's extra-high setting in live requests
during a model compatibility check. Neon and Hydrogen accepted it and keep it.
For a cloud Google task, compare `modelResolution.requestedEffort` and
`modelResolution.effectiveEffort` in its output. The selected model stays the same.

## Local models

A tier can run a model that a server of your own serves (Ollama, LM Studio, vLLM, a llama.cpp server), on this
machine or on another host of your network, instead of a provider's. Mark the tier `"endpoint": "local"`, and name
the server's `host` when it is not this machine:

```json
{
  "version": 1,
  "defaultProfile": "local",
  "profiles": {
    "local": {
      "roles": {
        "plan":   {"tiers": [{"agent": "claude", "model": "qwen3.8:27b", "endpoint": "local", "host": "model-box", "effort": "high"}]},
        "code":   {"tiers": [{"agent": "claude", "model": "qwen3.8:27b", "endpoint": "local", "host": "model-box"},
                             {"agent": "claude", "model": "claude-sonnet-5"}]},
        "review": {"tiers": [{"agent": "codex", "model": "qwen3.8:27b-mlx", "endpoint": "local"}]}
      }
    }
  }
}
```

In the console it is the **Served by** choice on each tier under **Settings → Models**; a tier served by a local
server has a **Server host** line under it.

**The host is the tier's.** `host` says which server: a name or address (`model-box`, `192.0.2.20`), with a port
when it is not Ollama's 11434 (`gpu-box:8000` for vLLM), or a whole URL (`https://models.example.com`). No `host` is
this machine, `localhost`, on Ollama's port. In the example, `plan` and `code` run on the host `model-box` and `review`
on the worker's own machine. The run carries the host with its policy, so every worker of a fleet sends a tier's
sessions to the same server, and a change takes effect on the next run with no restart. Only the run's own policy
names a host: a `host` in a repository's `.conductor-code/models.json` is refused, because that file is written by
whoever writes the repository and would send a run's prompts, its code and the local server's key where it says.
The address was one setting of the fleet's environment until 2026-12-12: a profile made for `model-box` asked this
machine's server for a model only `model-box` had.

**The agent is the same SDK either way.** `agent` still names what drives the session: the Claude Agent SDK, the
Codex SDK or the Antigravity SDK, with the same sandbox, tools, write boundary, skills, resume and result
as a session on the provider's model (`common/local_model.py` holds what differs). Only the model's address changes:

| `agent` | What the SDK is given | The server must speak |
|---|---|---|
| `claude` | `ANTHROPIC_BASE_URL` and a token of the server's own in the session's `env` | Anthropic Messages (`/v1/messages`) |
| `codex` | a `model_providers.local` entry in the thread's `config` | OpenAI Responses (`/v1/responses`) |
| `antigravity` | the SDK's `LocalOpenAIAgentConfig(model, base_url)` | OpenAI Chat Completions (`/v1/chat/completions`) |

Ollama and vLLM speak all three. For another server, pick the agent whose API it has. A local model's id is never read as
another agent's model (`gpt-oss:20b` under `claude` is valid on a local tier), a local tier always names its model,
and it needs the agent's SDK on the worker but no provider credential.

**Mixing.** A profile can put some roles on local models and others on a provider's, and a role's ladder can start
on a local model and rescue to a provider's (the `code` role above): where a model is served is each tier's own.
A local review or judge tier is not given the built-in `claude-opus-4-8` fallback tier; list a second tier yourself
if you want one.

**A local model is chosen by a tier, nowhere else.** A step that names its own model (a pull-request review's
`model` input, the supervisor's model from Settings) names a provider's model, as it always did, and runs on that
provider even when the role's tier is local. The one exception is a step that names the very model its role's local
tier names: it stays on the local server.

### Settings

| `.env` | Default | What it does |
|---|---|---|
| `LOCAL_MODEL_API_KEY` | none | A key, for a server that asks for one. Sent by `claude` and `codex` to every local server a tier names. The Antigravity SDK's local configuration has a base URL and no key, so it sends none: put a tier at such a server under `claude` or `codex`. |
| `LOCAL_MODEL_CONTEXT_TOKENS` | asked from the server | The model's context window, for a server that does not report it. One value for every local server. |

**A server on another host** must listen on its network address and let the workers' host through its firewall.
Ollama listens on `127.0.0.1` only until it is started with `OLLAMA_HOST=0.0.0.0:11434`, and it has no login of its
own, so open its port to your own subnet only. `curl http://<host>:11434/v1/models` from the workers' host lists its
models when both are right.

**A vLLM server** listens on port 8000: the tier's host is `gpu-box:8000`, or `localhost:8000` on this machine. On an
Apple Silicon Mac it is vllm-metal (`brew tap vllm-project/vllm-metal https://github.com/vllm-project/vllm-metal`,
then `brew install vllm-project/vllm-metal/vllm-metal`). Start it so that agents can use it:

```sh
vllm serve mlx-community/Qwen3.8-27B-4bit --served-model-name qwen3.8:27b --max-model-len 131072 \
  --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3 \
  --default-chat-template-kwargs '{"reasoning_effort": "medium"}'
```

- `--enable-auto-tool-choice --tool-call-parser` with the model's parser: without them a tool call comes back as text
  and no agent can work. Qwen3.8 writes its calls as `<function=…><parameter=…>`, which is `qwen3_coder`.
- `--served-model-name` is the tier's `model`.
- `--max-model-len` is the window every session is told (vLLM lists it in `/v1/models`).
- `--default-chat-template-kwargs` is the effort of a session that sends none: the Antigravity SDK's. Without it this
  model thinks at `xhigh`.
- `--api-key`, when the server asks for one, is `LOCAL_MODEL_API_KEY`; the Antigravity SDK sends none (above).

### What the harness does for a local session

- **Your provider credentials never go to the local server.** A Claude session is given a blank API key and the
  server's token; Codex is given a token variable of the server's own (without it Codex sent its ChatGPT login's
  bearer token and account id to the provider it was pointed at); Antigravity is given no Google key. Measured with a
  header-recording server and this host's logins in place: `claude` and `codex` sent only the local token,
  `antigravity` no credential header.
- **The server is asked before a session starts.** No server at the address, or a model it does not have, is an
  error that says so (and names what the server serves); for a missing model the role's next tier takes the session.
- **The context window is the server's.** vLLM lists it as the model's `max_model_len` in `/v1/models`; Ollama is
  asked for the window the model is loaded with (`/api/ps`), else the model's own (`/api/show`). Each SDK is told it, so it compacts a long conversation where the model's window
  ends (Claude Code assumed 1,000,000 tokens for a 262,144-token model). Ollama's default window depends on the
  machine's memory and can be as small as 4,096 tokens, less than any agent's own instructions (8,605 tokens under
  `claude`, 48,814 under `codex`, 5,780 under `antigravity`, measured): raise it with `OLLAMA_CONTEXT_LENGTH` or the
  model's `num_ctx`.
- **A structured answer under Codex is asked for in the prompt.** Sent as the request's response format, Ollama held
  the model's first response to the schema: it called no tool and the session reported success on a tree it had not
  touched. For a local model the schema is stated in the prompt, the answer is the last JSON object of the final
  message that the schema accepts, the thread is asked once more when there is none, and a session that still has
  none is a failed session. `claude` (its `StructuredOutput` tool) and `antigravity` (its finish tool) are unchanged.
- **A request is never dropped for being slow.** A local server is silent while it reads a long prompt (2 min 10 s
  for Codex's instructions, cold) and while a request waits its turn. Left alone, Codex drops a request whose stream
  is silent for 5 minutes, and Claude Code one with no response for 6 minutes or a stream silent for 5, and each
  sends it again while the server is still working on the first. A local session is told to wait (Codex:
  `stream_idle_timeout_ms`; Claude Code: `API_TIMEOUT_MS`, `CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS` and the two other
  stream settings). Measured against a server that never answers: Claude Code then held one request for 512 s
  without sending it again.
- **A local session runs at medium effort unless its tier names another** (the tier's **Effort** under Settings →
  Models). Left to themselves, Claude Code sent `high` for a model it does not know, which Qwen3.8's template at vLLM
  refuses (it takes `low`, `medium` and `xhigh`): every Claude session failed on its first request. Codex sent none,
  and the template then thinks at `xhigh`: a build's plan session thought for nine minutes before its first step.
  `claude` and `codex` send the tier's effort, else `medium`. The Antigravity SDK's local configuration has no effort,
  so its sessions get the server's default: start vLLM with the `--default-chat-template-kwargs` below. Name an
  effort the model's template accepts; vLLM's error says which it does.
- **It costs nothing.** A local model is counted at $0, whatever price the agent's CLI guesses for a model it does
  not know, and the usage page lists it under the provider `Local`. A dollar budget cannot stop a zero-cost session. The operator can cancel it.
- **Claude Code's own side requests are off** (`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`): it otherwise asked the
  local server to title each session.

The harness does not limit how many sessions reach the server at once: the server queues them. Eight `claude`
sessions started together all finished (179 to 201 s in total on a server that generates for one request at a time).

### Measured

One host (Apple M5 Max, 128 GB), Ollama 0.40.22 serving `qwen3.8:27b-mlx` (context 262,144), through the real
drivers, 2026-12-11. The task: run a failing test, fix the bug, run it again, report in a schema.

| `agent` | Result | Requests | Wall time |
|---|---|---|---|
| `claude` | test passes, report valid | 5 × `/v1/messages` | 28 s |
| `codex` | test passes, report valid | 4 × `/v1/responses` | 153 s cold (130 s reading its instructions), 15 to 43 s after |
| `codex`, `CODEX_DRIVER=cli` | test passes, report valid | 5 × `/v1/responses` | 15 s |
| `antigravity` | test passes, report valid | 4 × `/v1/chat/completions` | 46 s |

The same task on the same host, vllm-metal 0.35.0 serving `mlx-community/Qwen3.8-27B-4bit` (the flags above,
window 131,072), 2026-12-17:

| `agent` | Result | Wall time |
|---|---|---|
| `claude` | test passes, report valid, at the default `medium` | 52 to 67 s |
| `codex` | test passes, report valid | 250 to 365 s |
| `antigravity` | test passes, report valid in 11 of 11 | 64 to 114 s |

Codex's time is its instructions (about 50,000 tokens), read in full for each request: vllm-metal's prefix cache is
experimental for a hybrid model like Qwen3.8, and the second request reused nothing of the first (on Ollama only the
first was slow). Claude's instructions are a fifth of that: on this server, run local tiers under `claude`.

Before the changes they led to: every `claude` session failed on its first request (the effort above), and no
session was told the window. `antigravity` ended 2 of 11 sessions with the work done and no report: the model wrote
its report as prose, and the driver's second request, which asked for "the schema", did not name the `finish` tool.
Naming it, the second request recovered all three sessions of ten that skipped the tool.

These prove the path, not the model. In a build run with every role on this 27B model, each session ran at the
local server, and the lead's plan was sent back three times for not naming a concrete test target for its fix. The
profile's ladder is how to use a local model where it is good enough: a local first tier with a provider's model as
its rescue tier.

## Policy files

Use [`config/models.example.json`](config/models.example.json) as a valid starter for either a
repository policy or the console's user-policy file. Its `workflows` and `repos` metadata scope
which launches the console applies it to; explicit `modelProfile` always wins. Equal-specificity user-policy
matches block a launch instead of guessing.

Never put an API key, CLI command, or environment value in a policy. Authenticate Claude, Codex,
and Antigravity in the worker environment as described in the [quickstart](quickstart.md).

Antigravity signs in one of four ways, chosen by `ANTIGRAVITY_AUTH` in `.env`:

| `ANTIGRAVITY_AUTH` | Credential | Endpoint |
|---|---|---|
| `key` | `GEMINI_API_KEY` (also read from `~/.gemini/.env`) | Gemini API |
| `adc` | `gcloud auth application-default login`, or a service-account file in `GOOGLE_APPLICATION_CREDENTIALS`; `GOOGLE_CLOUD_PROJECT` (else gcloud's active project) and `GOOGLE_CLOUD_LOCATION` (default `us-central1`) | Vertex AI |
| `express` | `GOOGLE_API_KEY` | Vertex AI express mode |
| `auto` (default) | the first of `key`, `adc`, `express` that is set up | as chosen |

`make auth` and the console's sign-in panel say which one the workers will use.
