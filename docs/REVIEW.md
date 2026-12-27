# Review

The console's **Review** area sits beside Build, QA, Product and Deploy. Give it a pull request, and optionally what you
want looked at. A reviewer agent reads the changes and the code around them, then drafts one review:

- **LGTM:** nothing the author must change;
- **or the changes the author must make,** each anchored to a line of the pull request.

**The console holds the draft for your decision.** If you start `pr_review` directly,
[pass `approve: true`](quickstart.md#review-a-pull-request) to get the same behavior.
Omitting it can post a review to GitHub automatically.

It reads code and runs nothing. To test a pull request, start a QA run on its link. See [QA](QA.md).

## Starting a review

- **In the console:** **Review a pull request** in the Review area, or **Review this pull request** on a build run
  that opened one.
- **Pull request:** its link (`https://github.com/owner/name/pull/12`) or `owner/name#12`. A link that names a
  repository or an issue is refused, with the reason.
- **Quick review** (default) uses one reviewer. **Detailed review** assigns the changed files to
  parallel reviewers, one per six files rounded up, with a minimum of two and a maximum of eight.
  For one file, both read it with different focuses. A lead checks their findings against the code,
  combines duplicates and answers follow-up questions. The readers, lead and follow-up investigations share one
  review budget. Both modes produce one private draft. API callers set `reviewMode` to
  `quick` or `detailed`.
- **What to look at** (optional): a behaviour, a risk, a part of the code. The reviewer takes it as its focus, but not
  as proof of a defect.
- **Spend ceiling** (default $50).
- **Follow-up questions** (Advanced, at most 5, the default): how many times you can ask the reviewer to look deeper
  before deciding.

The console starts the `pr_review` workflow with `repo`, `prNumber`, `reviewGuidance` and `approve: true`. The review
gate is therefore always on: the draft waits at the gate.

A merged or closed pull request can be reviewed too. When its head branch has been deleted, `pr_checkout` fetches the
pull request from `refs/pull/<N>/head`, which GitHub keeps, and the run's output says so (`checkoutFallback`). A pull
request that does not exist or that the account cannot see fails the checkout at once instead of retrying; network
and rate-limit errors are still retried.

## Deciding

The review's page shows:
- the verdict and the summary;
- each line comment (file and line), with a box to leave it out;
- the questions already asked and the reviewer's answers;
- what it cost.

| Decision | What happens |
|---|---|
| **Approve on GitHub** | Posts an approving review: `LGTM` and the ticked comments. |
| **Request changes on GitHub** | Posts the ticked comments and your note as **Request changes**. The note is required. |
| **Ask the reviewer** | The reviewer looks into the question in your note, in the same session, and the draft comes back to the page, revised if the answer changed it. |
| **Don't post** | The review ends and nothing is posted. |

On a merged or closed pull request an approval can no longer gate anything, so it is posted as a plain review comment
with the same content, and the run's output says so (`prState`, `reviewNote`). Request changes is posted as asked.

Both posting buttons take a second click. An open review publishes nothing however long it is left.

The decision goes through `POST /api/review/decide` with `{run, action: approve | revise | investigate | stop, note,
comments}`. `comments` lists the indexes of the draft's comments to post (all when absent). It is signed by the actor
token, like every other change made from the console.

## Where it ends

The list shows each review as:
- **Approved** or **Changes requested:** what was posted, with a link to it on GitHub;
- **Not posted:** you chose not to post, or the follow-up questions ran out before a decision.

The review rules themselves (one review, comments only for concrete changes, no praise or nits) are the pull request
review policy in AGENTS.md. The workflow's own inputs and prompt templates are in
[CODING_AGENT_WORKER.md](CODING_AGENT_WORKER.md).
