// R15: the page meets WCAG 2.1 AA.
const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp((app) => qa.withPage(app, async ({ page }) => {
  const violations = await qa.a11y(page);
  qa.assert(violations.length === 0, `axe: ${violations.map((v) => `${v.id} (${v.nodes.join(', ')})`).join('; ')}`);
})));
