// R15: usable at 390 pixels wide: nothing is clipped and nothing scrolls sideways.
const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp((app) => qa.withPage(app, async ({ page }) => {
  const m = await page.evaluate(() => {
    const h = document.querySelector('header');
    return { page: document.documentElement.scrollWidth, view: window.innerWidth, header: h.scrollWidth, headerBox: h.clientWidth };
  });
  qa.assert(m.page <= m.view, `the page is ${m.page}px wide in a ${m.view}px viewport: it scrolls sideways`);
  qa.assert(m.header <= m.headerBox, `the header's text is ${m.header}px in a ${m.headerBox}px box: it is clipped`);
}, { viewport: { width: 390, height: 800 } })));
