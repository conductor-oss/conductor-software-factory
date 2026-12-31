Someone asks for the following. Write down what the finished product must be able to do, and decide how much planning it needs. Change no files.

Request
{{request}}

This is a project of kind: {{project}}. For an existing project, write down only what the request adds or changes.

Product specs. Read the listed files first, if there are any
{{product_specs}}

Files the person gave for this run. Empty if there are none
{{context}}

Think from first principles. Who will use this, and what do they want to get done? What must be true for that, and what is only habit? Write as much or as little as the request calls for: something small or quick needs only a few lines. When the request names something people already know, go through everything it commonly offers, one by one, and give each feature its own line. Keep what most people who ask for this would expect.

Then decide how much planning the request needs. If `.cc/design.md` exists, it is the plan of what is already there: read it first. Take the first of these that is true. What has to be built decides, not how long the request is.
- none: the request is small or trivial, such as a fix, a changed setting, a script or one small addition. One agent can build and test all of it in one session. How many files it touches and whether a plan exists make no difference.
- update: the request is bigger than that, such as a new feature, and a plan exists that still holds, in `.cc/design.md` or in the files above.
- full: everything else, such as a new product or a change to what the existing parts are built on. Also when you are not sure.

Answer with
- expected: one short line each. Empty if planning is none.
- planning: none, update or full.
