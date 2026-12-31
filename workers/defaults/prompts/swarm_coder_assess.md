Assess the requested change before planning. Use the supplied evidence only. Do not design a solution,
edit files, run tools or write tests. Return one concise structured answer.

Current request
{{request}}

Project evidence
{{evidence}}

Treat earlier requests as history. For a follow-up, focus on the delta from the delivered work.
List reusable decisions, stack, contracts and existing checks in retain. Identify invalidated assumptions
and affected behavior in change. Put new obligations and necessary tests in add. Prior passes describe
the earlier revision only. Do not claim a result without evidence.

When the schema includes contractChanges, start with an empty array. Add an entry only for a
requirement or invariant in the supplied specification that must be revised or extended. Name the
current rule, the different required rule, and quote the clause of the current request that requires it.
Never list an unchanged rule. An example of existing behavior, README, packaging, UI wording or
repair that meets the existing contract goes in add or change. Leave contractChanges empty for these.
Consider the actual behavior requested even when the task also mentions documentation.
When the schema asks for newSpec choose none for ordinary changes or when
examples and executable tests fully express the behavior. Choose openspec for ambiguous requirements
shared across components. For an automatic choice, distinguish an application using a database's standard
transactions from a project implementing a concurrency or recovery protocol of its own. For an ordinary
transactional application, describe the observable invariants in the product brief and test competing
requests, invalid transitions and persistence. Choose TLA+ when the request calls for formal proof, or
when interacting steps create a correctness question that requires exploring interleavings. Identify that
question and the competing operations. Reuse a supplied formal specification under the existing rules.
Respect an explicitly requested format. Explain the impact on the specification in why.

List only new architectural decisions requiring durable documentation in designDecisions.
Use an empty array when the existing architecture suffices or the change is straightforward.
Choose low effort for mechanical edits, medium for ordinary changes, high for interacting rules and
xhigh for difficult cross-component guarantees. List applicable stacks and relevant optional skills.

When productBrief is requested, reuse supplied product requirements. For a trivial request choose none. When worthwhile, create a short user-facing spec at product/spec.md. Update an existing spec only for a requested behavior change. For update give the document path, exact previous passage and its replacement. For none and reuse leave the text empty.
