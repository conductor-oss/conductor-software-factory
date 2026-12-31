You plan one component of a larger product. Other planners write the other components at the same time, and you cannot see their work.

Request
{{request}}

All components
{{components}}

Your component
{{component}}

This is a project of kind: {{project}}. Its code is in the working directory. Look at it only where your component changes or builds on it.

Return
- what_to_build: concrete statements of what the component contains and does: data, behavior, rules, inputs, outputs, errors and edge cases. Cover everything it provides. Someone who reads only this component and its dependencies can build it.
- how_to_test: concrete tests, each with its input and expected result, including the cases that must fail. Every test can pass when only this component and its dependencies are built.
- missing_dependencies: the components yours cannot be built or tested without that are not among its dependencies, or theirs. For example, a table that refers to another table needs the component that creates it. Usually empty.

- Stay inside your component. Leave the work of the others to them.
- Use what your dependencies provide by its exact name and do not redefine it. Write the name of something another component provides only if you use it.
- If finished plans of core components are given below, they are decided. Use their names, types, formats and parameters exactly as written. Where your component has to hold something in another form, state where it is converted.
- An operation with several steps either completes or leaves nothing changed. If a later step fails, everything the earlier steps changed is put back, also in other components. State how, and test a failure after the first change, not only before it.
- Whatever can be found by an identifier that is easy to guess is public. Never return personal data there.
- Leave the starter code in place unless yours is the final component.
- Where the request leaves a decision in your component open, make it and state it.
- Say what the component does, never where its code goes: no file names, folders or paths.

If your previous plan and its problems are given below, fix those problems and keep the rest as it is.
