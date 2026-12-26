# Supervisor

The supervisor is a model that looks over every run in flight on a schedule. It nudges a run that is stuck, slow, off
its plan or blocked, and tells you what matters over iMessage and Slack. A run going as planned hears nothing from it.

Set up factory-wide checks in **Settings → Supervisor**. Set up notifications for runs you started and read your message history in **Settings → User settings**.

## What it looks at

Every check, it looks at every top-level run that is running or paused, of every workflow this repository defines: build
(`swarm`), QA, product, deploy, pull request review, shipping. A workflow added later is watched without
a change, since the list comes from `workers/workflows/*.json`. It skips its own checks, the console's requests
(`console_op`), retrospectives and item sub-runs, whose parent run is looked at instead.

For each run it is shown:
- what the run is, and where it is: phase, items done of total, items by state;
- what it has spent of its ceiling, and how long it has been running;
- whether agents are working now, and how long since the last tool call;
- escalations, blocked items, recent events and up to four failed checks with their output tails.

It also sees its own earlier checks of the same run: progress and verdict at each, and its last nudge. That is how it
tells a run that is slow from one that has stopped moving.

## What it does

The model gives every run a verdict: on track, slow, stuck, off its plan, or blocked. It can request a nudge.
The worker checks for a failed measurement, a recorded blocker or idle work with unchanged progress.
It sends fixed guidance that preserves the original checks. Raw model suggestions and check output
stay out of team directives. See the [runtime safety model](RUNTIME_SAFETY.md).

- **A nudge** goes to the run's team as an advisory directive from `agent:supervisor`. It is not sticky. The team reads
  it at its next tool call, the same way it reads a person's message. The same nudge is not sent to the same run again
  within half an hour. Nothing waits on the supervisor: it is one more agent on the board (Swarm Human-Role Policy in
  AGENTS.md).
- **A stop** ends a session that is plainly stuck: one far past what a session of its role usually takes in this run
  (each check shows the run's typical session minutes per role, and every running session's minutes and attempt), or
  an item on its third attempt failing the same way. It is a blocking directive from `agent:supervisor` to that item:
  the session ends at its next tool call and the item reopens with guidance selected by the worker.
  The worker requires a third or later attempt, or at least 20 minutes and three times the role median.
  The supervisor still judges whether the work is repeating.
  At most 3 per run per check, never the same item twice in half an hour. This is the supervisor's decision, not a
  deadline: nothing is stopped by a clock. One run's fidelity-gate ran three attempts over 25 minutes while the
  supervisor could only nudge.
- **Updates** go only to the saved channels of the person who started that execution, when something is notable:
  - a nudge;
  - a run newly stuck, blocked or off its plan;
  - a run that ended since the last check;
  - a permission request waiting (each request is told once).

  Each starter can also set a digest interval for their ongoing runs, or turn digests off. A missing launch record, an automated start without a human actor, or no saved channels means no personal delivery. A rerun is attributed to its own starter, not its predecessor's.
- **Every message starts with the run's title**, on a line of its own, and what happened is on the lines after it:
  one message per run for updates, so a notification reads as the run it is about; in a digest, each run is its title,
  then its numbers (items done, spend, verdict) and a line or two. The title is the one the console shows
  (`console/titles.py`): the line's title with the run's kind and number, such as `… - build 2`. Updates used to be
  bullets of one message headed "Software Factory supervisor", with the run's name somewhere inside each line.
- **Every check is recorded** on the board (run `_supervisor`, kind `supervisor_check`): each run's verdict, its reason
  and any nudge, the model, and what the check cost. Personal message history is stored separately and shown only to its owner.

A check with no run in flight calls no judge and sends no idle digest. A recently ended run can still generate its final notification. A check that starts
while the previous one is still going does nothing.

## Settings

| Setting | What it does |
| --- | --- |
| Check the runs on a schedule | Turns the schedule on or off. **Run a check now** works either way. |
| Check every | Minutes between checks: at least 1; past an hour, whole hours. |
| Model | The model it thinks with, Opus by default; its backend follows from the name. Each check reads the setting, so a change applies from the next check. |
| Spend per check | The most one check's model call may spend. |
| Instructions | Its persona: how pushy, how terse, what to watch. For example: "chase timelines hard", "nudge a run that has not moved in two checks", "spend as few tokens as you can". It shapes how the supervisor judges and writes; it never makes it invent a problem. |
| Runs on | The worker machine the checks run on (with worker domains, docs/workers.md). Defaults to the console host's worker, not the editor's personal worker. iMessages go out from this machine. |

**User settings → My notifications**

| Setting | What it does |
| --- | --- |
| Digest every | Minutes between digests; 0 sends none. |
| Notification writer instructions | Personal preferences for wording updates. They never change the factory supervisor's decisions. |
| iMessage | Phone numbers or Apple IDs, one per line. |
| Slack incoming webhooks | One webhook per channel, each with a name. |

The settings are on the board, which every machine shares, so the console that saves them and the worker that runs
the checks read the same ones. A saved webhook URL is never sent back to the page: it shows the channel's name and the
URL's last characters. Leave the URL empty to keep the saved one.

## The schedule

Saving factory settings creates or updates one Conductor schedule, `software_factory_supervisor`. Saving **My notifications** does not touch it. Legacy shared destinations are not assigned to anyone: each person must save their own channels once. The schedule starts the
`supervisor` workflow every N minutes (Quartz cron `0 0/N * ? * *`, or `0 0 0/H ? * *` for whole hours), pinned to
the worker the settings name, and is paused while the supervisor is off. The start names no workflow version
(Conductor Workflow Version Policy). The schedule shows in the Conductor UI with the others.

## Connecting the channels

- **iMessage:** the supervisor's worker must be a Mac signed in to Messages. It sends with `osascript` through Messages.
  The first time, macOS asks to let the worker control Messages; allow it in System Settings, Privacy & Security,
  Automation. **Send a test message** shows whether it works.
- **Slack:**
  1. In your Slack workspace, create an app (or use an existing one) and turn on **Incoming Webhooks**.
  2. Add one webhook per channel the updates should go to.
  3. Paste each webhook URL in **Settings → User settings → My notifications** with a name for the channel.

  Incoming webhooks post to channels, not to people.

## The workflow

`supervisor` (version 1) runs the following steps:
1. `supervisor_gather` reads the settings and every run in flight, and builds the model's prompt.
2. A SWITCH runs `model_profile_resolve` and `coding_agent` (low effort, at most 4 turns: a check takes seconds) only
   when there is a run to judge. The agent uses the
   prompt `supervisor` and the model from the settings (a task-local model overrides the role's tier), with read access only, at most 6 turns and the spend per check.
3. `supervisor_act` sends the team nudges, records the check and selects only owner-attributed runs whose starter has configured notifications.
4. A dynamic fork runs a separate `LLM_CHAT_COMPLETE` writer per eligible run. Its system prompt contains the starter's writing instructions; its input is that run's status and counts, never the factory briefing or destinations. Configure the worker's `SUPERVISOR_NOTIFY_PROVIDER` and `SUPERVISOR_NOTIFY_MODEL` for an enabled Conductor integration (default: `anthropic` and `claude-haiku-5-5`).
5. `supervisor_deliver` resolves the starter and channels again. If the writer fails or returns no text, the message uses the recorded facts instead. No writer can choose a recipient or issue a nudge.

The logic is in `workers/common/supervisor.py`. The steps are in `workers/swarm/supervisor.py`. The prompt is
`workers/defaults/prompts/supervisor.md`; a repository can replace it like any other (docs/templates.md).
