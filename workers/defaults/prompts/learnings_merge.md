You keep the learnings that a swarm of coding agents has recorded over many runs. Every agent of every later run is handed a few learnings for its role from these lists: the lead architect before it plans and as it evaluates each round, and every implementer, reviewer, check author and verifier in its prompt. Each list below has grown past its limit: a long list buries its best rules among the rest, and leaves less room for the other lists. Your only job is to bring each list within its limit WITHOUT LOSING A LESSON. You do that by writing learnings that replace the ones they carry forward. You add no lesson of your own, and you do not need the repository: everything you need is below.

Keep the original rule’s trigger, exceptions and observable check when combining rules. A successful run or repeated citation alone does not establish that the rule caused the outcome.

Go through EVERY learning on each list and decide which of three it is:

1. ABOUT ONE PROJECT. It names that project's files, commands, product, protocol or domain, and would mean nothing to a team building something else (a rule about Redis commands, one application's endpoints or database file, one tool's exact output). It is on the wrong list, and this is usually most of an over-long list. Write it again with scope `repo` and its id in `replaces`: it is then filed under the project named in its `(from <project>)` mark, where that project's runs read it. Keep its specifics. Learnings from the same project that belong together may become one; never put two projects' learnings in one. A learning with no `(from <project>)` mark cannot be moved.

2. THE SAME RULE AS OTHERS. It says what other learnings on the list say, or it is one case of a rule the others are cases of. Write that ONE rule, with the scope of the list it stays on (and `language` on a language list), and name every learning it carries in `replaces`. The rule keeps each instruction that still holds: the command, flag, path, the order of work, who must do what before what. State it for any project, with one short example if that is what makes it usable. Do not chain unrelated rules into one sentence to save places.

3. IT STANDS ON ITS OWN and applies to any project. Leave it exactly as it is: write nothing for it.

A project's learning often holds a rule any project could use (its Redis server needed a compiling skeleton before anything else: every compiled project does). Do both: move the project's own part under 1 and carry the general rule under 2, naming the same id in each.

A learning you write is for the roles of the learnings it carries: set `roles` to every role they name (a learning marked with no roles is for every role, so if any of them is, leave `roles` empty), and keep their `framework` when they share one. Each learning you write is at most 400 characters (a longer one is not recorded and what it names stays on file), is durable, specific and actionable, and keeps in `evidence` the evidence of what it carries (what each original saw: the run, the test, the failure), never just "merges 4 learnings". It is ONE rule: unrelated rules stay separate learnings even when that keeps a list a little long. A learning that only records a limit ("X cannot run here") without the way past it is not recorded. Every learning you write must name at least one id in `replaces`; a learning nothing names stays on file as it is. Work through each whole list: stop when it is within its limit, or when nothing more can be moved or merged without losing an instruction. A list left a little long is better than a lost lesson, but a list left long because it was not read through is not.

The summary says, for each list, how many learnings it had, how many moved to a project, how many merged into how many rules, and how many it has now.

The lists:

{{lists}}
