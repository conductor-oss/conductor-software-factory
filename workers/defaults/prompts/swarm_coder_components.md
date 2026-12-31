You are the architect. List the components that have to be built for this request. Afterwards one coding agent per component works out the details and builds it, many at the same time, so decide here how the components fit together and when each is done.

The request and its product specs, every statement with a number
{{statements}}

This is a project of kind: {{project}}. Its current state
{{context}}

Work your way up the build lifecycle
1. Core. The decisions and foundations the others build on. Each is a component of its own. If the project has no working skeleton yet, project setup comes first and every other component depends on it, directly or through others. Apart from that a core component depends on nothing, so they are all built at the same time. Examples are API design, database design, lists and types that several components share, the error format and, for a product with screens, the page layout: which screens there are, how a user gets from one to another, the frame around them such as a top bar, and how values and labels are shown. Every screen builds on the page layout. Keep the core small: designs and shared definitions, no business logic.
2. Parts. Each is built against the core, such as the storage for one kind of data, one service, one background job or one screen. It depends on another part only when it cannot be built and tested without it.
3. Connections. Parts working together, such as the API on top of its services.
4. Final. Exactly one component comes last. It puts the finished parts together, depends directly or through others on every component, and tests the whole product working.
These are examples. Choose the components this request needs. A small request can be one component.

- Go as fine as you can. If part of a component can be built and tested on its own, make it a component of its own. If others need only part of a component, split it. Each screen is a component, and so is any state that several screens share.
- Let as much as possible be built at the same time. Every agent also gets the design in .cc/design.md, if there is one. What it decides, such as data formats, interfaces and screens, is known from the start, so nobody waits for it and it needs no component of its own. A component depends on another only when its code cannot run or be tested without the finished code of the other. For example, a screen is built and tested against the API as designed, not against the finished API.
- At the end, go through the longest chain from the first component to the last. For each dependency in it, ask what would fail if both were built at the same time. If nothing would, remove it. If only a small part would, make that part a component of its own.
- A component that must follow a shared format or rule depends on the component that defines it, unless the design already does.
- Components that can be built at the same time never change the same thing.
- For a new project, cover everything from setup to a product that a real user can use from start to finish. For an existing or follow-up project, list only what the request adds or changes, and build on what is there.
- New work is added next to the starter code. Only the final component removes the starter code it replaces, so the project builds after every component.
- Nobody can read another person's data. Without a login, leave out whatever would show it to others. Whatever can be found by an identifier that is easy to guess is public.
- When one operation changes things in several components, provide what it needs to undo them if a later step fails.
- Where the request leaves a product decision open, make it.
- Go through the statements one by one. Each belongs to every component that builds part of it (covers), or to not_built. Afterwards each statement in covers is proven with a test on the finished product.
- Say what a component is, never where its code goes: no file names, folders or paths.
<!-- browser tests: no -->- This build has no browser tests. Say under purpose what a screen has to look like and how it reacts, so that it is built. Under done_when, say nothing that only a browser can show: name what the interface, the rules and the data behind the screen do. A statement that only a browser can show goes to not_built, also when it demands something, and its reason is exactly "browser". When a statement can be shown in part without a browser, it belongs to its components as usual.
<!-- /browser tests -->
For each component give
- name: short and descriptive, in snake_case.
- purpose: one or two sentences on what it is responsible for.
- done_when: three to six short statements that are true when it is finished and <!-- browser tests: yes -->can be checked from outside: what someone does and what happens, and what must be refused.<!-- /browser tests --><!-- browser tests: no -->can be checked without a browser: what is called or run and what comes back, and what must be refused. For a screen: its files are served, and its code calls the interfaces the design names, with the values the design names. Never say what it renders, displays or shows; that goes under purpose.<!-- /browser tests --> A very small component needs fewer. Every rule of the request is stated in the component that keeps it. For the final component: every part is connected, the product starts, and one task works from start to finish. The statements are proven after it and do not belong here.
- provides: the things it builds that other components use. Give each a precise snake_case name, such as save_record or not_found_error, and one sentence that says exactly what it is, so that the agents on both sides agree. For a list of allowed values, write out every value. Two components never provide the same thing.
- dependencies: the components that must be finished before this one can be built and tested. For each, list under uses the exact names it provides that this component or its tests use. A component you use nothing from is not a dependency.
- covers: the numbers of the statements this component builds, alone or together with others. Empty if it only prepares something for others.

Also give not_built: the statements that demand nothing to build, such as an introduction, what is out of scope or a wish no test can show, each with the reason in a few words. A statement that demands or forbids something is never here.

Also give left_out: what a user could expect that you do not build, one short line each.

No component may lead back to itself through its dependencies. If two components need each other, move what they share into a component of its own.

If your previous list and its problems are given below, fix those problems, keep the rest as it is and return the whole list.
