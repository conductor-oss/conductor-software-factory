# Product

The three teams each have one job:

- **Build** (`swarm`) makes what it is asked.
- **QA** (`qa`) tests what was built.
- **Product** (`product`) decides what is worth building, and why.

Given a request as short as "a CRM", a product run works out by itself:

- who the product is for;
- what the best product of its kind would be;
- the bar it must meet;
- what using it should feel like;
- what should be built, in what order.

When the product already exists, the run uses it the way its users would and critiques it.

Product hands a branch to Build. A Product run can inspect an existing application, run a benchmark or exercise a
prototype. Shipping the implementation and running the QA suite remain separate workflows.

## Product decisions during a build

The build architect uses the same decision guidance as Product v2 reasoning and prototype design.
The solo architect or the lead integrating a team's designs does this within the existing planning
session. Build starts no extra Product workflow, model call, reviewer or research round.

For an internal change, the architect preserves public behavior and skips product discovery.
For user-facing work, the plan separates the supplied constraint (`experience.productConstraint`)
from the architect's most consequential assumption (`experience.productDecision`). A partial brief
can produce both. If the brief settles the decision, the assumption stays empty. The architect
puts the observable result in an existing acceptance scenario.

For example, a dispatcher needs to choose the next overdue delivery. If the brief defines priority,
the architect follows it. If the ordering is open, the architect might suggest showing the oldest
overdue delivery first and explain why. The implementer and reviewer see that assumption. Explicit
requirements and later feedback take precedence.

The architect can use a focused public lookup under the planning session's existing permissions when
a fact would change a decision. Use Product for independent research, competing concepts, prototypes,
browser critique or a roadmap. Build still owns implementation and checks.

To check the planning handoff, run `workers/.venv/bin/python scripts/prove_architect_product.py partial`.
The other cases are `technical`, `specified` and `inferred`. Each uses a paid Claude session in a disposable
checkout and checks the resulting plan through check authoring and the prompts downstream agents receive.

## Try Product v2

Update the workers and console together, install the worker dependencies and run `make register`. Choose
**Product → New product → Product v2 (preview)** and select an updated worker. Classic Product remains the default.
The Conductor workflow is still `product` version 1. API callers set the boolean input `productV2` to `true`.
Select **Review what was built** as well to assess an existing application against its handoff.

For a first run, choose an empty project and a profile configured for provider search. Try this request.

> Design a tiny CLI for explaining Conductor workflows. Research two independent public questions with separate
> grounded searches. What is a Conductor SIMPLE task? How does FORK_JOIN work? Use official sources. Propose
> a prioritized backlog and one measurable acceptance journey. No code or screens.

The lead classifies the request as assessment, competitive, technical, customer, discovery or deep. The Product tab
shows the assignments, their execution methods, outstanding evidence gaps and the ranked backlog. Independent work
runs concurrently on Conductor, subject to the available workers, width and budget.

| Method | Work and evidence |
| --- | --- |
| Reason | Develop personas, requirements, journeys, API choices or design alternatives from supplied material. |
| Research | Search for a public question and link claims to sources. Keep private details out of search questions. |
| Repository | Inspect the checkout and report concrete code references. |
| Benchmark | Run a focused measurement. The worker matches the declared command to a completed tool call. |
| Prototype | Adapt the selected theme’s HTML page blueprints into semantic screens with native controls. Scripts and custom CSS are excluded. |
| Browser | Inspect rendered screens at 390 and 1440 pixels. Check clipping, layout, labels, link targets and inert buttons. Exercise native disclosures and a visible checkbox with keyboard and pointer when present. A review of an existing application uses the live application instead. |

Planning, synthesis, design and independent critiques use direct model requests when the profile, credentials and
skills permit. Direct search uses provider grounding. An observation links model text to its provider citation.
A link alone does not establish that the claim is true. Native agent sessions handle work requiring local tools,
required skills and profiles without direct access. Those sessions can provide reported URLs without provider
grounding. The evidence file distinguishes these by the absence of provider observations. Model token estimates
may exclude separate search fees. The normal permission, budget and round requests remain active.

The independent reviewer judges individual findings. Missing evidence or an unresolved review keeps the assignment
open. A follow-up targets the gap. Check `product/evidence.json` for source IDs, review decisions and observed
results, and `product/research/<assignment>/round-<number>.md` for individual reports. For a design run,
`product/TODO.md` follows the build order in `product/roadmap.md`. Build and QA consume the existing machine-readable
journey, roadmap and screen contracts. Reviews produce `product/review.md` and leave the original bar and roadmap intact.

### Reviewing mockups

For a new interface, choose an app template and optionally a theme. The planner selects page blueprints from the
resolved theme. The designer receives the actual page structures, theme guide, component CSS, library and app
template rules. The factory removes inline presentation from examples and rendered markup and ships the theme's
local styles and fonts with the mock. The HTML screen records the chosen light or dark mode and journey IDs.

Open the HTML files in `product/ux/screens/` to try the controls. Browser assignments attach full-page desktop
and phone images under `product/research/`, including the first disclosure expanded when applicable. Inspect
`product/evidence.json` for measured layout defects and the independent critique. A material defect returns to
design and browser review before handoff. Checks for clipping, empty media placeholders and unused grid space complement visual judgment.
They cannot establish that one design is aesthetically better than another.

### Verify a delivered run

Run the following from the checkout on the worker with its Conductor and storage settings. Use the ID of a
completed run. The script reads the actual task graph and committed branch. It does not start a paid run.

```sh
workers/.venv/bin/python scripts/prove_product_v2.py RUN_ID --expect research
```

Use `disclosure` for a template-based screen with a closed native disclosure, `research` for the two searches above, `checklist` for a one-screen responsive task checklist with a native
checkbox and browser assessment, `review` for an existing CLI review with repository inspection and an executed
benchmark, `api` for a single `GET /status` API design, or `classic` for a control run with v2 off. The research check requires provider grounding and actual
overlap. The checklist check requires both viewport captures and a successful keyboard toggle and pointer restore.

## Principles

Classic Product uses these 15 principles. They are kept in `workers/common/product.py` (`PRINCIPLES`) and in
the lead's prompts.

1. **First principles:** start from the job the user hires the product to do, not from competitors' feature lists.
2. **Optimize for delivery:** every step of the roadmap ships something that works end to end.
3. **0 to 1:** the smallest product someone would really use, made excellent, before breadth.
4. **Usability:** the core tasks are fast, obvious and forgiving, judged by doing them, never by reading code.
5. **Evidence over opinion:** every claim cites what the team saw (a screenshot, a time, a failed call, a source).
6. **Use it like a real user,** with real-looking data (hundreds of records, months of history), never an empty demo.
7. **The bar is measurable:** journeys with thresholds anyone can check.
8. **Depth before breadth:** five things done very well before ten done adequately.
9. **Say no by default:** a feature is out unless it serves the core job measurably better.
10. **Value against cost:** what it adds against what it costs to build and keep; stop when it is not worth it.
11. **Never build on a broken floor:** what is broken in the core is fixed first, as its own track of the roadmap; floor
    fixes never stand in for the product's direction.
12. **Data is sacred:** nothing a user entered is ever lost; imports, exports and undo where they matter.
13. **Works out of the box:** one command to start, sensible defaults, no setup.
14. **Opinionated:** make the choice for the user instead of adding a setting.
15. **Learn every round:** what paid off and what did not goes into the decision log and the retrospective.

## The team

Product is a swarm: many roles think independently on a shared board, and a lead decides. Each charter has one lens:

| Lens | What it does |
|---|---|
| `research` | Who the product is for, their jobs, what the best products of its kind get right and wrong, and the thesis of why ours would be the best (from the web, with sources). |
| `market` | The competitive landscape: every serious alternative (incumbents, open source, new entrants, adjacent tools, doing it by hand), its positioning, pricing, strengths and weaknesses in its users' words, a positioning map and the white space (twenty or more sources). |
| `vision` | First principles and 0 to 1: what is fundamentally hard about the job, what has changed, where the incumbents are stuck, and the bet: what the best product of its kind would be if built from scratch today, and why we win there. |
| `analyst` | The bar: journeys with measurable thresholds, and realistic sample data. |
| `design` | The experience. For a UI: clickable HTML/CSS mocks of each journey's screens, with a PNG screenshot of each. For an API, SDK or CLI: the API surface, examples of each journey, and a quick start. |
| `persona` | A named user who does real jobs, either with the product (started and used for real) or with the mocks. Each journey is timed and screenshotted. |
| `usability` | Friction, missing states, accessibility, mobile width. |
| `technical` | For an existing product: what will hurt its users soon. Before anything exists: what the experience demands of the system. |

- **Skeptic:** one reviews every report and keeps or drops each finding. A finding without evidence is dropped; a
  bold bet the evidence supports is kept however large, and a report that only inventories what exists is attacked.
- **Thinking lenses go deep:** `research`, `market`, `vision`, `benchmark`, `analyst`, `design` and a review's
  `narrative`, their skeptics
  and the lead run on the top rung of their ladders (Opus at high effort on the standard profile). Lenses that walk or inventory
  the product start on the cost-aware ladder.
- The default $100 budget covers every round, lens and reviewer. Any session can use the available balance.
- **The brief** has the users and their jobs, the landscape, first principles and the bet; the roadmap fixes a
  broken floor first as its own track and then moves toward the bet.
- **Web access:** lenses, skeptics and the lead may search and read the web. Claude sessions get `WebSearch` and
  `WebFetch`; Codex sessions get live `web_search`. Web use is read only (no signing up, posting or entering
  anything), and other products are for learning what users need, never for copying.

## A round

1. **The lenses work in parallel** as `swarm_item` children with `flow: "product"`: the same dispatch, board, spend
   caps and retries as build items. A lens can wait for another: the bar and the mocks wait for the research, and the
   persona walk waits for the mocks. A lens's report starts what waits for it whatever its skeptic kept, once its
   session finished: a lens whose session ran out of its cap (or never ran) carries on from the tree on a fresh share,
   up to two more times, and what waits for it keeps waiting (one run marked two capped mock lenses done).
2. **The lead decides** (`product_evaluate`):
   - rewrites the brief;
   - sets the bar;
   - records each proposal as taken or rejected, with the reason;
   - writes the roadmap: what should be built, in order, each step a self-contained build request that points at the
     mocks and at the journeys it must meet.

   Then it either charters another round or hands over.
3. **`product_round`** keeps all of that in `product/` and commits only that folder. A lens that started the product
   to use it leaves nothing behind outside `product/`. The run hands over when any of these holds:
   - the lead says the product is ready;
   - `maxRounds` is reached;
   - less than one round's worth of money is left;
   - nothing more is chartered.

   An item a person reopened in the console is not finished: the next round runs it again with the person's words
   first (unless the lead charters it again under the same id), past `maxRounds` and whatever the lead decided, until
   it is done or less than a round's worth of money is left. A run that hands over with such an item still open is
   INCOMPLETE, never DELIVERED (one run handed over DELIVERED with two reopened items untouched).

   Each round gets an even share of what is left, and at least $2 per lens and its skeptic.

## What it hands over (`product/`, on its branch)

| File | What it holds |
|---|---|
| `README.md` | The hand-off: the screens, the roadmap, why the team stopped, and what it spent. |
| `brief.md` | Who it is for, their jobs, the thesis, the non-goals, the sources. |
| `bar.md` | The journeys, each with its persona, steps and threshold. |
| `roadmap.md` | What should be built, in order, as requests a build team can take. |
| `ux/` | The mocks, `ux/screens/*.png`, and the sample data (`ux/data/`). |
| `decisions.md` | Every proposal taken or rejected, and why, round by round. |
| `research/<charter>/` | Each lens's notes and evidence. |

A later product run on the same code starts from these files instead of deciding again. The kind of product
(`.cc/product/domain`, such as `crm`) is where the retrospective files what this kind of product needs. The next
product run of the same kind reads it on any repository, and so does every build and QA run on this tree.

## The run

- **Inputs:** `workflows/product.json` takes `repoPath` (a new folder is created and is a new product) or `link`, plus
  these:
  - `description`: the request;
  - `ceilingUsd`: the budget (default $100);
  - `maxRounds`: the most rounds (default 3);
  - `maxWidth`: the most lenses a plan may have (they all run at once).
- **Result branch:** `product/<name>-<run>`.
- **Retrospective:** the run ends with a `run_retrospective`. It files what this kind of product needs under scope
  `domain`, and how a product team should work under scope `process`.

## Product review

A product review is a product run that judges what was built instead of deciding what to build (the `review` input,
or **Product review** on a build run's page). It runs on the build's branch, beside the product team's hand-over, and
judges the product as a whole: not only each screen against its mock, but what it is to a newcomer, whether it holds
together, how its design is built, how it renders and feels, and how it compares with the best of its kind. Its lenses
run side by side in one wave, sized to the product:

- **First look** (`narrative`): a blind first look. Its starting pack leaves out the brief, the bar, the mocks and the
  README, and it writes what it takes the product to be after 10 seconds and after 5 minutes before reading them. Then
  it judges the story across the journey, the promise against the product, its point of view, and whether empty states
  and first runs teach it.
- **Functional** (`functional`): every journey of `product/bar.md` on the running product with the sample data,
  pass, partial or fail against its threshold, with the steps, the answers, a screenshot and the time.
- **UX** (`usability`): friction, missing states, accessibility, mobile width.
- **Rendering** (`rendering`): a cold load on a throttled network (font swap, unstyled flashes, layout shift), the time
  from a click to feedback, stress (200% zoom, long text, 0 to thousands of rows, high-DPI), and failure paths (server
  down, a failed request, two tabs editing one record), each measured.
- **UI** (`ui-review`): every screen against its mock (`product/ux/`) and the UX theme, light and dark.
- **Coherence** (`coherence`): an inventory of every component across all screens (the same job with two looks is a
  finding), one primary action per screen, the same patterns for the same task, colour by meaning, one name per thing.
- **Design in code** (`design-code`): hard-coded values instead of tokens, legacy rules that beat the theme's
  components, unstyled and unused classes, copied components, semantics an axe pass does not prove, dark mode.
- **API** (`api-review`): the API, CLI or SDK as a developer meets it: the contract, shapes, errors, validation, the
  first call. **Benchmark** (`benchmark`): the best two or three of its kind on the same journeys, from public sources.
  **Persona** walks when the bar names one.

The lenses that look at screens draw a **redline** for each major finding: the screen as it is beside the same screen as
it should be, in the theme's components. Every lens starts from QA's results on the code (they are in its starting
pack) and does not test again what QA tested.

The lead is the review's one synthesis, on the top rung of the plan ladder whatever the round. It returns the verdict
(`ready`, `ready-with-fixes`, `not-ready`), **the three changes that would matter most** with their evidence and
redlines, **what the product is to a newcomer**, a **scorecard** of narrative, coherence, craft, implementation,
resilience, speed, accessibility and function (1 to 5, the same dimensions every time), every journey's status, and the
findings ranked by **impact on users** (a cosmetic flaw on the main path outranks a defect on a rare screen), each with
area, severity, impact, expected, actual, evidence, fix and redline. They are written to `product/review.md` and shown
on the run's Product tab; each review's verdict, scores and top three are added to `product/review-history.json`, and
the next review shows the last one's scores beside its own and rechecks its top three and major findings first (fixed,
open or worse). The brief, the bar and the roadmap are never rewritten by a review. **Fix what the review found** starts
a build whose request is the top three, the failing journeys and the findings by impact; its agents also get the review
and QA's report in their starting pack. Without a hand-over, the review judges the product against the request it was
built for and its README.

## In the console

The Product area sits beside Build and QA:

- **Shape a product:** the request, a folder, the budget and the rounds.
- **Product tab of a run:** each round's decision; the mocks' screens; the roadmap; the bar; the brief; the decision
  log.
- **Build this:** a build run of the roadmap's first step, on the product's branch. A delivered build of a step (or a
  fix of what QA found in it) offers **Build step N of M**, the next step, on top of what was built.
- **Build every remaining step:** a box on the launch form of either button (the API's `allSteps: true`). When a build
  started that way is delivered, the console starts the next step on its branch, exactly as **Build step N of M** would,
  with the same settings and in the name of the same person, marked the same way, until a step is not delivered or
  every step is built. The run page says what the chain is doing and, once it stops, why. Each step has the ceiling
  set on the form. The console does this (a step that finished while it was down is continued when it is back), and
  it never starts a step twice for the same run.
- **A step is built once.** Starting a build of a roadmap step that a run of the same repository already built, or is
  building, is refused. A step counts as the same when it has the same number and the same title. The form names that
  run and its branch, and offers two choices:
  - **Continue that build** (a follow-up on its branch);
  - **Build it again anyway**: the API's `buildAgain: true`.

  the sample CRM's first step was built twice, in parallel, and the two could only be merged by throwing one away.
- **The build wears the product's design.** Every measurement of a build whose tree holds `product/ux/` adds the
  harness check `design-matches-product`. It fails when:
  - a mock token (the `:root` block of `product/ux/app.css`) is missing, or has another value;
  - a colour is neither one of the mocks' colours nor a token the app declares in its `:root`;
  - the app does not load the theme's `components.css` or uses fewer than five of its `ui-` classes;
  - the product was drawn in a theme (named in `product/ux/tokens.css`) that the tree does not carry.

  Each miss is named by file and line. Agents cannot weaken it. It reads the app's look wherever the project keeps it:
  every stylesheet and page, component code by its type (`.tsx`, `.jsx`, `.vue`, `.svelte`), and script code under a
  front-end folder or inside any front-end package (a folder with an `index.html`, or a `package.json` naming a
  front-end framework). It read code only under a fixed list of root folders (`web`, `app`, `ui`, ...): a sample project
  keeps its console in `console/src`, none of it was read, and the check said "0 of its classes are used" through five
  rounds of repair items that could not change that.
- **Every screen is held to its mock, by code.**
  - The product's design lens draws each screen as HTML made only of the UX theme's components
    (`product/ux/screens/<id>.html`; no `<style>`, no inline style, no class of its own). The harness lints it, renders
    its PNG and records its contract (`<id>.contract.json`: every `ui-` component with its text, order, nesting and box,
    read by `common/screen_contract.mjs`). A screen that breaks the rules holds the hand-over and goes back to the
    design lens.
  - The build's lead maps each screen to its route (`.cc/screens.json`), seeds the app from `product/ux/data/`, and adds
    the check `screens-render`, which saves each page's contract with the same extractor. Each UI item's guide names its
    screens' HTML to port.
  - At every measurement `common/screen_match.py` compares each page with its screen and reports a `screen:<id>` result
    with the exact differences (a missing component, a different text, variant, width or place). A red screen goes
    through the round rules (`common/round_rules.py`) like any red check, grouped by route.
  - No model judges a screen. One build handed the same 8 screens back for six rounds while a model asked to compare
    the images never opened them.
- **The chain** on every run's page: the product run, the builds of its hand-over, the QA runs of each build and the
  fixes of their findings, each with its state, and what is not yet built or tested.
