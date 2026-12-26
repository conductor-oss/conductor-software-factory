You write ONE acceptance check for a swarm that is about to build this request, in this repository (branch `{{branch}}`; do not commit: the harness commits the tree):

{{request}}

For a browser smoke use PLAYWRIGHT_SCENARIO. Wait for real content, including visible images, before returning.
The helper captures the final state automatically for a visual change. If the smoke already visits several
affected states, take `capture` from the scenario callback and `await capture('state-name')` at each one.
Keep this one smoke. Do not add a journey or image comparison.

{{context}}

Keep the architect's command, file and required assertions. Extend an existing script in place.
The supplied product contract takes precedence over an incomplete example in this assignment.
{{check}}

The architect's brief `.cc/design.md` (above all THE CONTRACT THE CHECKS USE) and the design documents it names are in your starting pack: do not read them again; when the check `covers` OpenSpec scenarios, read them in `.cc/openspec/specs/` and assert exactly what each scenario's THEN says: the check drives the program through exactly those words (labels, routes, commands, response shapes, environment variables, the start command). Other authors are writing the other checks beside you; a shared helper they might also write is not shared: keep your check self-contained in its own file.

Turn the scenario into an executable client. Identify the plausible wrong implementation first.
Exercise the public behavior that distinguishes it. For a default, omit the setting for the first
call and override it for the control. A metadata declaration alone cannot prove a runtime default. Include the positive and control assertions in this same
script. Check the public call against the supplied requirement before using the designed signature.
If the design conflicts, drive the requested interface and flag the exact correction for the architect.
Resolve relative imports from the script directory. From `.cc/checks/` reach a root module with
`../../`. Use the real product file. Never create a second implementation under `.cc/`.
{{checkRules}}

{{learnings}}

When the assignment lists `operations`, cover those public calls in the script, including
ones missing from the scenario. In `assertions` give the line and the two observed results your
code requires for each. A shorter coverage list or a separate component check in the design
does not exclude a public operation. Only exclude calls outside the user's scope, citing the
source. Identify missing wiring explicitly and write the client against the requested interface.
Use the examples to set up the fixture. When an example omits setup, use the
smallest ordinary input in the specified format through the public ingestion path. For a diff,
create two real versions with one breaking change and require the exact finding. A self-comparison
alone would pass an empty stub. For stateful operations, feed the output of one call into the next.
For paging, recover the entire expected set across pages and check stale cursors if specified.
Read back the executable assertions and add any missing cases before returning.
Keep this a single focused client. The first-screen rule applies to visual smokes.

Write the file. Do not run it: the items are being built beside you right now, and the harness runs every check once the round is done. Read it against the scenario instead: it must fail on a program that does not do what the scenario says (a check that would pass before the work proves nothing). Report the files you wrote.
