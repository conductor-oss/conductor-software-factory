You write the CONFORMANCE ADAPTER for a swarm about to build this request, in this repository (branch `{{branch}}`; do not commit: the harness commits the tree):

{{request}}

The architect wrote the TLA+ spec in `.cc/spec/` (the `.tla` module, its `.cfg`, and `abstraction.json` with its `mapping`: how each spec action is performed through the program's public interface and how each state variable is read back). The harness replays every transition of the spec's bounded model through your adapter against the real program after every round; a difference between the program and the spec is reported as the shortest sequence of actions that shows it. The adapter is the abstraction function: it must map faithfully, never fix up or hide what the program does.

Write `.cc/conformance/adapter.mjs` (Node, no dependencies beyond Node's standard library):
- It reads JSON lines on stdin and answers exactly one JSON line on stdout for each, and prints nothing else on stdout (logs go to stderr):
  `{"op":"reset"}` -> `{"ok":true}` — empty all of the program's data.
  `{"op":"step","action":"<Action>","args":[...]}` -> `{"ok":true,"result":...}` — perform the action with the spec's positional arguments through the program's interface, and map the program's answer to the value the spec's result variable would hold.
  `{"op":"state"}` -> `{"ok":true,"state":{...}}` — read the program's state back in exactly the spec's shape for every variable listed in `abstraction.json` `"state"`: a TLA+ function becomes an object keyed by its domain, a set a list, a record an object, a sequence a list.
- Read and complete `.cc/build.json` before returning. Preserve the architect's existing checks, app configuration and producers. Put any producer scripts you add under `.cc/conformance/`. For a mutation or signature, create a writable private directory, copy only the files you need into it, and make only those copies owner-writable. Recursive copies may preserve sealed modes. Never chmod or link a shared file for mutation. Access read-only inputs through `process.env.CSF_DEP_<ID>`. A reset must restore logical initial state without rebuilding prerequisites. Only expose prepared outputs to observations after the matching real action. Never substitute a cached result for an observation.
- For functional replay, disable artificial sleeps using the application's mock latency setting when timing is outside the spec. Preserve real program calls, clock transitions, failure cases and any timing under test.
- It starts the program itself the way the design says (choosing its own free port), waits for it with a bound, and stops it when stdin closes; it never leaves anything running.
- Arguments and values are the spec's constants (strings, numbers); keep the mapping exactly as `abstraction.json` describes.

{{checkRules}}

{{learnings}}

Preserve existing observations when migrating an adapter. Check syntax with `node --check .cc/conformance/adapter.mjs`. Leave builds and trace execution to measurement. Report the files you wrote.
