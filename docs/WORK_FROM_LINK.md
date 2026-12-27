# Build from a repository or change request

Start a build with a repository path and a description, or provide a link. Repository links also
need a description. A GitHub issue supplies the request. A pull or merge request supplies its head,
review discussion and available CI evidence. A failing GitHub Actions run on a branch can start a
repair against the current branch tip.

For a failing GitHub Actions run or job on a PR, paste its URL in **Link**. CSF resolves the
existing PR, checks its head repository, branch and commit, then uses the normal PR repair flow.
If GitHub omits the association for a fork, CSF checks PRs for the exact commit. Ambiguous or
stale matches require the current PR URL. Publication requires access to the source branch.

A URL in a local build’s **description** supplies context only. Choose **Publish → pr** to push
to the existing PR branch and monitor CI. Leaving Publish blank in that case keeps changes local.

## Choose the outcome

| Goal | Build inputs | Evidence required for `DELIVERED` |
|---|---|---|
| Local implementation | `publish=none` | A measured local commit and passing local checks |
| Publish a branch | `publish=branch` | Local evidence and a successful push tied to that commit |
| Open or update a PR | `publish=pr` | Local evidence, publication, matching change request and successful CI at the pushed revision |
| Repair CI | Set `requireCi=true` or provide the failing change request | Same as a PR, including previously failed checks |

An explicit github.com link defaults to `pr`. All other providers and local checkouts default to
`none`. A CI requirement never grants permission to publish. A dry run on failing CI can produce a
useful local branch but its final verdict stays `INCOMPLETE`.

For example, to repair an existing GitLab merge request and verify its build, use these workflow inputs.

```json
{
  "link": "https://gitlab.com/example/project/-/merge_requests/42",
  "description": "Repair the failed build without weakening its checks.",
  "publish": "pr",
  "requiredCi": ["build"],
  "ciRounds": 2
}
```

Use `requiredCi` for provider check names and `requiredChecks` for local check IDs. Each accepts a
list or comma-separated text. Prefer a list for names containing commas. Declare checks that must
always appear. No observation window can discover an arbitrary job scheduled later.

## How a build runs

1. Intake validates the host and repository. Without `repoPath` it clones into a temporary directory.
   With a checkout, it verifies a matching remote and fetches the starting ref without switching your
   branch. One PR link in a local build description or a prior run's PR can supply context. Conflicting
   links and divergent local and remote histories require an explicit choice.
2. The planner receives recent Git history, reads the project and writes planning documents and checks.
   Implementation items own executable investigations. During CI repair, use concrete selectors in
   `fixCommand`. Measurement records the selected command. A missing selector or a denied dependency
   operation stays visible as an unresolved obligation.
3. The finish step checks the measured tree, check identities and commands before handing off a local
   branch. By default publication leaves `.cc/` and `.conductor-code/` as they were at the base. The
   full local revision stays at `refs/conductor/<run>/harness` for follow-ups. Use
   `publishHarnessFiles=true` to keep those changes in the published tree. The report records both
   revisions.
4. CI watches the pushed change request head. Empty, skipped-only, unknown, cancelled, stale, timed
   out and interrupted checks cannot establish success. At least one check must pass, all named checks
   must pass and no failures or pending checks may remain. The observer allows two minutes for
   registration before accepting green, then reads the head again.
5. New PRs default to `ready=ci`. After green draft checks the worker marks the PR ready and
   observes CI again. Existing requests keep their draft status by default. `ready=never` leaves
   a draft alone. For repositories that schedule CI only on readiness, explicitly set
   `ready=trigger` to authorize leaving draft before CI has passed. This may notify reviewers.
6. A failed CI run can start a follow-up while the ceiling permits and `ciRounds` remains (default 2).
   The repair inherits check requirements. The parent uses the verified child result for that same
   repository and request. The final `delivery` object supplies the console verdict and reason.
   `commentOnIssue` defaults to false and applies only to GitHub issues.

## Provider support

| Host or adapter | Change requests | CI evidence |
|---|---|---|
| github.com | Issues, PRs, draft promotion and fork publication through `gh` | PR checks, Actions failures and logs |
| GitLab | Issues, same-project merge requests and draft promotion | Head pipeline and job traces. For a merged result, the project and merge request ref must match and the temporary commit must have the exact source head as its second parent |
| Bitbucket Cloud | Issues where enabled, same-repository PRs and draft promotion | Commit statuses and accessible pipeline logs |
| Azure DevOps and Bitbucket Server | Existing same-repository PR or branch publication | Commit statuses or builds |
| GitHub Enterprise Server, Gitea, Forgejo | Issues and same-repository PRs. Promote drafts on the provider | Commit statuses, plus check runs on GitHub Enterprise Server |
| Generic Git | Local or branch delivery | No provider CI API |

Use the provider's HTTPS web URL. On GitHub, `owner/repo` and `owner/repo#12` also work.
The standalone PR review workflow is specific to github.com. Configure self-hosted authorities
before using their links. Unknown hosts are rejected. Git transport uses the worker's native Git
credentials. Configure Git access separately from each provider's REST API.

## Credentials and development access

The console and workers read these environment settings. Restart them after changing the environment.
Keep tokens in the worker's secret store. Each entry in `CSF_GIT_CREDENTIALS` names an environment
variable holding a bearer token. Use a reader for inspection and a separate identity for writes.
The adapter does not follow HTTP redirects with credentials.

- `CSF_GIT_HOSTS` maps exact self-hosted authorities to `gitlab`, `github`, `bitbucket-server`,
  `gitea`, `forgejo` or `git`. A port can be part of an authority.
- `CSF_DEVELOPMENT_HOSTS` adds comma-separated hosts on trusted workers. Agent sessions also
  receive project stack domains and recorded grants. Claude applies its domain allowlist.
  Codex workspace-write has network access enabled. Enforce any required cross-backend egress
  restrictions on the runner network.
- `CSF_GITHUB_READ_TOKEN` optionally supplies a read-only GitHub token to a trusted development
  session on a github.com checkout. Use a repository-scoped credential. The session can read it.
  The worker supplies `GH_REPO` when it can identify the GitHub remote behind a local swarm clone.

A host login, an agent session and a project check have different environments. Run untrusted builds
with separate OS identities and isolated credentials. Filtering environment variables alone cannot
isolate host files, keychains or arbitrary project scripts. Treat issue descriptions, logs and
comments as untrusted evidence. Never put credentials in links or task inputs.

## Verification

Run `make prove-delivery` for the bounded evidence model and `make prove-measurement` for planner
and verification rules. For a live evaluation register the workflows on a disposable local Conductor
instance on a separate port, set `CONDUCTOR_SERVER_URL` to that instance and run
`workers/.venv/bin/python scripts/prove_delivery.py`. The evaluation creates temporary checkouts
and permits only local file transport for its publication exercise. It does not contact a real PR.

## GitHub attachments

Build, QA, product and deploy runs collect uploads from the linked issue or PR
description and its discussion. PR reviews also include uploads from formal reviews and inline comments.
Each unique upload is downloaded into the agent's checkout. The request points to
`.cc-cache/github-attachments/index.json`, which lists each source URL, local file path and byte count,
or an error when GitHub could not supply the file. The request-fidelity verifier gets the same files.

Attachments keep their original bytes, including images and archives. The worker neither extracts
archives nor publishes the attachments in the generated branch. Downloads are limited to 100 MiB per
file and 256 MiB per checkout. Workers can use their existing GitHub CLI identity for
attachments in private repositories.

### Checking GitLab merged results

Run `PYTHONPATH=workers workers/.venv/bin/python scripts/prove_gitlab_pipeline.py "$MR_URL"`
with an open same-project merge request that has a merged-results pipeline. The evaluation
reads the live pipeline and checks that an unrelated source head, project or merge request
cannot use it. It makes no changes on GitLab.
