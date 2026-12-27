You write the CONFORMANCE ADAPTER for a swarm about to build this request, in this repository (branch `{{branch}}`; do not commit: the harness commits the tree):

{{request}}

The architect wrote the TLA+ spec in `.cc/spec/` (the `.tla` module, its `.cfg`, and `abstraction.json` with its `mapping`: how each spec action is performed through the program's public interface and how each state variable is read back). The harness replays every transition of the spec's bounded model through your adapter against the real program after every round; a difference between the program and the spec is reported as the shortest sequence of actions that shows it. The adapter is the abstraction function: it must map faithfully, never fix up or hide what the program does.

Write `.cc/conformance/adapter.mjs` (Node, no dependencies beyond Node's standard library):
- It reads JSON lines on stdin and answers exactly one JSON line on stdout for each, and prints nothing else on stdout (logs go to stderr):
  `{"op":"reset"}` -> `{"ok":true}` — empty all of the program's data.
  `{"op":"step","action":"<Action>","args":[...]}` -> `{"ok":true,"result":...}` — perform the action with the spec's positional arguments through the program's interface, and map the program's answer to the value the spec's result variable would hold.
  `{"op":"state"}` -> `{"ok":true,"state":{...}}` — read the program's state back in exactly the spec's shape for every variable listed in `abstraction.json` `"state"`: a TLA+ function becomes an object keyed by its domain, a set a list, a record an object, a sequence a list.
- The adapter runs alongside other checks. Use the shared build when available. If the adapter must package the app, build in a private directory and clean it up on exit. Never overwrite a jar or executable another check is starting.
- Read `.cc/build.json`. When `spec-conformance` consumes a dependency such as `sources`, use `process.env.CSF_DEP_SOURCES` as read-only input across all resets and independent rebuilds. Never delete, refresh or copy that tree. Keep build outputs private and re-execute the actual operations under test. Preserve standalone setup when the variable is absent. Ask the architect to declare any missing immutable setup.
- For functional replay, disable artificial sleeps using the application's mock latency setting when timing is outside the spec. Preserve real program calls, clock transitions, failure cases and any timing under test.
- It starts the program itself the way the design says (choosing its own free port), waits for it with a bound, and stops it when stdin closes; it never leaves anything running.
- Arguments and values are the spec's constants (strings, numbers); keep the mapping exactly as `abstraction.json` describes.

{{learnings}}

The program does not exist yet, so the adapter cannot pass now: check that it parses (`node --check .cc/conformance/adapter.mjs`) and that it answers `{"op":"reset"}` with a clear error rather than hanging when the program cannot start. Report the files you wrote.
