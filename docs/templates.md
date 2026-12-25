# Prompt templates

Prompt templates add repository conventions, review focus, or task-specific guidance without
changing a workflow definition. They replace the agent’s user prompt; harness guardrails and the
structured output schema remain enforced.

## Resolution order

For each prompt role the worker chooses one source, highest precedence first:

1. An explicit `*PromptTemplate` workflow input. It can be inline text or `@repo/relative/path`.
2. A committed repository file, `.conductor/<templateKey>.md`.
3. The bundled default in `workers/defaults/prompts/`.

The worker records the actual `requestedSource`, `resolvedSource`, template key, and SHA-256 in
`output.promptTemplate`. A paired `*PromptTemplateSource` input is provenance only; it does not
grant file access or override the resolved content.

## Every agent step has a default

Each agent step of every workflow and sub-workflow has its own file in `workers/defaults/prompts/`,
named after its template key. Workflows with no agent step, such as `ship_run`, need none.
`workers/tests/test_prompt_defaults.py` fails if a step has no default or a default needs a value its
step does not supply. Steps composed in code render from these files too, so the swarm's prompts are
ordinary templates:

| Key | Step |
|---|---|
| `swarm_kickoff`, `swarm_design`, `swarm_review_design` | the lead splitting the system, one architect designing a subsystem, the lead's review of the designs |
| `swarm_plan` | the lead's plan: architecture, checks and items |
| `swarm_author_check`, `swarm_author_adapter` | writing one acceptance check, and the spec's conformance adapter |
| `swarm_work`, `swarm_review_item` | an implementer building an item, and its reviewer |
| `swarm_evaluate` | the round review |
| `swarm_verify`, `swarm_rule` | independent verification and the lead's ruling on ambiguous scope or stronger checks |
| `architect_decide` | the architect's tie-break when agents disagree (`board decide`) |
| `pr_review`, `pr_review_investigation` | the pull request reviewer, and its private follow-up |

To change any of them for one repository, commit `.conductor/<key>.md`; it can use the same
placeholders. The console's **Settings → Prompts** lists every default with the workflows that run it.

## Inputs and context

`pr_review` also takes `reviewPromptTemplate` and `reviewInvestigationPromptTemplate` as workflow
inputs (inline text or `@repo/path`), with their `*PromptTemplateSource` provenance fields.

Templates use `{{placeholder}}` values from the step's context, such as `{{diff}}`, `{{feedback}}` and
`{{guidance}}` for a review. Context that a placeholder does not consume is appended to the prompt, so
a concise style-only template still receives the task details.

The CLI examples here use shared queues. For a default local worker, pass the same inputs
using the [domain-aware request](quickstart.md#review-a-pull-request). Keep `approve: true`
to review the draft before anything is posted.

```bash
conductor workflow start --workflow pr_review -i '{
  "repo":"acme/service",
  "prNumber":42,
  "approve":true,
  "reviewPromptTemplate":"Review for authorization and secret-handling mistakes.\n\n{{diff}}",
  "reviewPromptTemplateSource":"cli:security-review"
}'
```

## Trust boundary

Repository templates and `@repo/path` are repository-controlled input. Treat them like source
code. For untrusted repositories set `CODING_AGENT_REPO_TEMPLATES=0`; inline input remains
available. Paths are constrained to the worktree, template keys are basename-sanitized, and keys
or credentials must never be passed in templates or workflow inputs.
