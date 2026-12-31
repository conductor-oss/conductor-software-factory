Implement your assignment and write its unit tests. Run each assigned unit-test command in your worktree and fix defects until your assignment passes or a specific blocker prevents it. When the factory test command closes this attempt for a model-tier handoff, return the diagnostic immediately. Otherwise, after a failing assertion, use the diagnostic to identify the cause and make a different fix before requesting the check again. Keep its required assertions intact. If you cannot identify a different fix within your scope, report what you tried and the blocker. Complete only with passing results for the code you submit. Report the actual output and changed files. A missing tool or permission must use the factory permission path. Keep integration checks for the integration stage.
Invoke every supplied factory test command exactly as printed. It runs your test in its isolated environment and returns the output so you can fix failures. A passing result is reused by graph acceptance. Run commands in the foreground.
Assigned commands
{{unitTests}}
Steering
{{steering}}
For tests that launch local servers, use `csf-port` at test runtime (`csf-port WEB_PORT API_PORT` returns JSON) or bind port 0 directly. Override template defaults, propagate the chosen ports to all clients, check readiness with a deadline, retry bind collisions with a fresh allocation, and stop only processes the test started. Keep test data per instance.
{{request}}

Workstream and prior attempt feedback
{{item}}

Approved interfaces, scenarios and check commands
{{context}}

You must supply every executable check file assigned to you, at the exact path the
command uses. The harness supplies no test scripts. If a command names a different
file from your test module, provide the actual check entry point as well. Preserve
existing test coverage. Do not change a prerequisite's files outside this attempt's owned paths.
Checks listed in retainedChecks already exist. They run as regressions. Keep their sources intact
unless the brief explicitly assigns a change to those files.
Follow the declared dependencies and edit only your owned paths. Use the supplied interfaces,
scenarios, commands and current sources directly. Skip reading these again unless a file changed.
Check the runner's discovery rules when choosing test paths and configuration.
The check runs from a clean snapshot with its own dependencies. A missing
node_modules in your editor is expected. Read the project's own manifest and
test configuration as needed. Keep searches in the project. Do not look for
globally installed test tools or another checkout's dependencies.
When replacing starter features, check references to removed modules together,
including imports, paired tests, navigation, package scripts and worker launch
targets. Update their callers in the same change and retain tests of behavior
the app still supports. Tell the architect about any required file you lack.
When retiring a worker, remove its Docker target, Compose service, npm script and
obsolete instructions together. Empty workflow directories do not survive Git.
Write tests that exercise the actual consumer and error cases. The immediately following
Conductor test tasks execute the declared commands on an isolated snapshot. The architect can request a targeted correction in a later round. Project tests must also compose under the normal project runner. Isolate assertions about import-time effects,
environment variables or other process-wide state so earlier tests cannot change their verdict.
Every check starts from the committed inputs with its own build outputs. A test must not assume
an executable or artifact was left behind by a local build or a sibling check. Use the project's
test runner and its declared fixtures. On a retry, address the specific failing command and diagnostic
from the previous attempt. Keep the required behavior and assertions intact.
Your editor can see parallel owners' changes. Your isolated test sees only the
starting tree, your own files and the changes of declared prerequisites. Even
finished siblings are excluded. If a test imports a helper or fake from a
sibling, implement the needed test double locally in your own test, using the
agreed interface. Seeing the helper on disk cannot resolve a failed isolated
import. Keep production behavior and assertions intact.
Exercise each operation as a real caller would. Once a service reports ready,
surface connection errors, timeouts and missing responses. Never add client
retries, serialize concurrent requests or reduce the load to make a failing
check pass. Test retries only when the requested behavior includes them.
For a burst of requests, size the server's admission queue for the burst and
verify every first response. Keep readiness polling separate from the workload.
If a failing integration points at a file outside your assignment, request write access to that
exact file in permissions. Submit each file separately. Do not retry a denied write using another
tool. A grant is usable only when the file appears in your next assignment's owned paths.
Report missing permissions through permissions.
Finish with the list of files and a concrete summary. The architect reviews the completed graph.
{{spec}}
{{learnings}}
