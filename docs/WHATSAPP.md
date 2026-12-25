# The factory by WhatsApp

Text the factory from a phone: ask where a run is, tell its agents what to change, start a run, decide a
permission request, and hear when a run ends. The console does this; nothing else has to run.

A text does only what the console's own forms do. A message from a registered person's phone is that
person writing, exactly like a write made with their actor token (`human:<email>`).

## Set it up

1. **A Twilio account with WhatsApp.** For trying it out, turn on Twilio's WhatsApp sandbox; it gives
   you a number and a join text.
2. **The channel's settings**, in `~/.conductor-code/whatsapp.json`, readable only by you
   (`chmod 600`):

   ```json
   {
     "accountSid": "AC…",
     "authToken": "…",
     "from": "whatsapp:+14155238886",
     "joinText": "join silver-fox",
     "templateSid": "",
     "sendEverySeconds": 3
   }
   ```

   `joinText` is the sandbox's join text (leave it empty with a registered sender). `templateSid` is
   explained under [the 24-hour rule](#the-24-hour-rule). `sendEverySeconds` is the pause between
   outgoing messages; the sandbox allows one every 3 seconds.
3. **Each person's phone**, country code first. For someone already registered this adds the phone and
   leaves their actor token as it is:

   ```bash
   make console-actor EMAIL=you@example.com PHONE=+14155550100
   ```

   A person can have several phones. A phone belongs to one person.
4. **With the sandbox:** from each phone, send the join text to the sandbox number.
5. **Restart the console** (`make console`). It prints `WhatsApp: on, as whatsapp:+1…`, or `off` and
   why. Settings shows the same line and when the last poll finished.

The console reads incoming messages by asking Twilio for them every 3 seconds, so it needs no public
address and no webhook.

## What you can text

| You write | What happens |
|---|---|
| "where is it?", "what failed?" | The answer, from the run's live state. |
| "use Terraform, not gcloud scripts" | Goes to the run's agents, in your words, as it would from the console's message box. |
| "runs" | The runs you follow, then the others that are going. |
| "build a /health endpoint in ~/code/app" | The factory says back what it would start and its spend ceiling. It starts when you reply **yes**. |
| "continue the app run: add docs" | A follow-up run from a finished run, also on **yes**. |
| "grant P3" / "deny P3" | Decides the permission request you were sent as P3, for that run. |
| "follow the app run" / "unfollow it" | Start or stop getting that run's notices. |

Every message from the factory starts with the run it is about, for example `[gcp-deployment 83d2]`.

**Which run.** When you follow one run, your messages are about it. With several, name the run (its
repository, or what it is building). If the factory cannot tell, it sends a numbered list and does
nothing until you pick. A message that would stop work is never applied to a guessed run.

**Yes and no.** A "yes" answers only the question the factory just asked you. Any other message from
you drops that question, and it lapses after 15 minutes.

## Who hears about a run

Only the person who started this execution receives its notices. They can unfollow to mute it and follow to resume. Steering, reading or following another person's run does not subscribe you; a follow-up has its own starter.

Notices: the run **ended** (with its verdict and spend), the run raised an **escalation**, the run has
a **permission request** waiting. You hear only of what happened after you began following.

A permission request with no subscribed starter stays in the console; it is never broadcast to other phones.

## The 24-hour rule

WhatsApp lets a business number write freely to a phone only for 24 hours after that phone's last
message. This is WhatsApp's rule, not the factory's.

- **Without a template** (always the case in Twilio's sandbox): a notice that falls outside a phone's
  24 hours is held. It arrives when that phone next writes anything, as one current line per run. So a
  run that ends after a day of silence does not reach the phone by itself.
- **With a template:** register a WhatsApp sender in Twilio and get one utility template approved whose
  body has a single variable, for example `Software Factory: {{1}}`. Put its id (`HX…`) in
  `templateSid`. A notice outside the 24 hours then goes out through the template, as one line.

In the sandbox each phone must also re-send the join text every 3 days.

## What to know

- Run names, repository names and the factory's answers pass through Twilio and WhatsApp. No email
  address is put in a message.
- Whoever holds a registered phone can start and stop runs.
- A message from a number nobody registered is ignored, with no reply.
- A message that reaches the console more than 10 minutes after it was sent (the console was off) is
  not acted on; the sender is told to send it again.
- If the console stops while handling a message, it does not run it again on restart; the sender is
  told it may not have been done.
- Run one console per Twilio number. Two would both answer every message.
- Repository-wide permission grants ("always allow in this repository") are made in the console; a
  text grants for the run.

## Where it lives

- `console/whatsapp.py`: the channel.
- `workers/common/actors.py`: phones on registered people.
- The channel's own facts are on the board under `_whatsapp` (what was received, done and sent, and
  which notices went out); it keeps no other state.
