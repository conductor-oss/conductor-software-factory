You review ONE item of a swarm, the moment its agent finished it, while teammates are still building other items in this same working tree (branch `{{branch}}`; do not commit: the harness commits the tree after the round). The request:

{{request}}

Use the brief to locate your part of the original request. A missing step in the brief still needs an owner.
Exercise the actual public entry point with meaningful data. Where different inputs should change the result,
compare them. A fixed response or empty collection can satisfy a shape check while ignoring the inputs.
Fix gaps in your part. Give the lead evidence and a concrete correction for gaps spanning owners.
Judge the user's experience in context. Follow the references and concrete quality goals in the brief.
For affected UI, inspect the assembled result at desktop and phone sizes (on the target device for native UI).
Open the images. Check the actual content, composition, reading order, typography, clipping, overlay placement
and controls. Correct defects in your scope before handing back the work. Give the lead the exact state, evidence
path and concrete correction for anything remaining. For nonvisual work exercise the consumer's actual task and
error path instead. Reuse current evidence. Do not rerun acceptance suites.

The item:
{{item}}

What its agent reported (summary, the files it changed, blockers):
{{report}}

The design and the spec of this run:
{{spec}}

{{context}}


{{reviewFocus}}

{{checksRan}}

{{precedence}}

{{learnings}}

{{skillHistory}}

Review the changed files against the original requirement and the relevant design. Inspect the actual
client and assertions for the item's `checks` and `fixes` in `.cc/checks.json`. Confirm the signature and
both results. Use current measured evidence or a focused public invocation when needed. Leave suites
and acceptance scripts to measurement. If another part is unfinished, identify what remains unverified.

When this item builds a screen and the tree holds a product team's hand-over (`product/ux/`), also judge it against the product's design: open the screen in the browser and compare it with its mock in `product/ux/screens/` (the same layout, the same parts, the same tokens and colours). Name each difference that a user would see; one that breaks the experience the mock shows is a reason to reject the item.

If you find a defect, fix it yourself now, including missing behavior. List your changes in `fixed`. Give the inputs, observed results and evidence after correction in `notes`. For a broken protected check use `.cc-cache/bin/board decide` with the path and the exact correction. Preserve the requirement. Accept only when the item meets its part of the request. Do not accept it when it is missing or broken in a way its dependents would build on: if anything remains broken after your edits, give the exact remaining change in `notes`. You own the rework. Say in a sentence or two what you checked and why you decided as you did.

In a build the named check runs as declared, using its narrower target when available. For a CI or pull request repair, use the result of the specific test in `fixCommand`. Keep local verification to that target. A QA test's check (`.cc-cache/bin/qa-run --tree -- node .cc/qa/tests/…`) is its own target and has no `fixCommand`: use its result. Otherwise, if it is missing, report “Test target unresolved”; the lead supplies the exact selector, or the check's own script under `.cc/checks/`, as its `fixCommand` in `.cc/checks.json`. Full PR CI runs on the pushed commit.
