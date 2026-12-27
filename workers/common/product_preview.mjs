// Inspect inert screen contracts. No project scripts, remote resources or persistent browser state.
import path from 'node:path';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);
const {chromium} = require(process.env.PLAYWRIGHT_MODULE);
const browser = await chromium.connect(process.env.PLAYWRIGHT_WS_ENDPOINT);
const screens = JSON.parse(process.argv[2]);
const result = [];
// A document can fit while an overflow-hidden card cuts off a child (Launchpad e200d708).
function geometry() {
  const defects = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const text = node.textContent.trim();
    if (!text || !node.parentElement || node.parentElement.closest('svg,script,style,[hidden]')) continue;
    const closed = node.parentElement.closest('details:not([open])');
    if (closed && !closed.querySelector(':scope > summary')?.contains(node)) continue;
    range.selectNodeContents(node);
    const boxes = [...range.getClientRects()].filter(r => r.width && r.height);
    if (!boxes.length) continue;
    for (let el = node.parentElement; el && el !== document.body; el = el.parentElement) {
      const css = getComputedStyle(el);
      if (css.textOverflow === 'ellipsis' || css.visibility === 'hidden' || css.clipPath !== 'none') break;
      if (!['hidden','clip'].includes(css.overflowX) || css.display === 'inline') continue;
      const box = el.getBoundingClientRect();
      if (boxes.some(r => r.left < box.left - 2 || r.right > box.right + 2)) {
        defects.add('Clipped text "' + text.slice(0,65) + '" inside ' + (el.className || el.tagName));
        break;
      }
    }
  }
  // Template media slots can have an accessible name while rendering only a placeholder gradient.
  for (const el of document.querySelectorAll('.ui-media, [role="img"]')) {
    const box = el.getBoundingClientRect();
    if (box.width < 120 || box.height < 120 || el.textContent.trim() ||
        el.matches('svg') || el.querySelector('svg') || getComputedStyle(el).backgroundImage.includes('url(')) continue;
    defects.add('Empty media placeholder ' + (el.getAttribute('aria-label') || el.className) +
                '. Remove the blank slot and use a text-first layout or a meaningful illustration.');
  }
  for (const el of document.querySelectorAll('.ui-grid')) {
    const panels = [...el.children].filter(c => c.getBoundingClientRect().width);
    if (!panels.some(p=>p.querySelector('h2,h3,ul,ol,table,details'))) continue;
    const rect = el.getBoundingClientRect();
    const used = Math.max(...panels.map(p=>p.getBoundingClientRect().right)) - rect.left;
    if (rect.width > 800 && used < 0.65 * rect.width && panels.some(p=>p.scrollHeight > 300))
      defects.add('Tall panels occupy only ' + Math.round(used) + ' of ' + Math.round(rect.width) +
                  'px in ui-grid. Use the template main and aside layout.');
  }
  if (document.documentElement.scrollWidth > innerWidth)
    defects.add('Page width ' + document.documentElement.scrollWidth + ' exceeds viewport ' + innerWidth);
  return [...defects];
}

try {
  const page = await browser.newPage({javaScriptEnabled:false, serviceWorkers:'block'});
  const files = new Map();
  await page.route('**/*', route => {
    const file = files.get(route.request().url());
    return file ? route.fulfill({path:file}) : route.abort();
  });
  for (const screen of screens) {
    const mobile = screen.mobile;
    await page.setViewportSize(mobile ? {width:390,height:844} : {width:1440,height:1000});
    const origin = 'https://product.invalid/';
    files.clear();
    files.set(origin + 'product/ux/screens/' + screen.name, screen.source);
    for (const file of screen.styles) {
      files.set(origin + (file.endsWith('/tokens.css') ? 'product/ux/tokens.css' : 'product/ux/web/components.css'), file);
    }
    for (const file of screen.fonts) files.set(origin + 'product/ux/fonts/' + path.basename(file), file);
    await page.goto(origin + 'product/ux/screens/' + screen.name);
    await page.evaluate(() => document.fonts.ready);
    const stats = await page.evaluate(() => ({
      width: window.innerWidth,
      stylesheets: [...document.styleSheets].map(s=>s.href),
      overflow: document.documentElement.scrollWidth > window.innerWidth,
      unlabeled: [...document.querySelectorAll('input:not([type=hidden]),select,textarea,button')].filter(el =>
        !el.labels?.length && !el.textContent.trim() && !el.getAttribute('aria-label') &&
        !el.getAttribute('aria-labelledby') && !el.title).length,
      links: [...document.querySelectorAll('a[href]')].map(link => ({
        label: link.innerText.trim() || link.getAttribute('aria-label'), href: link.getAttribute('href')
      })),
      landmarks: [...document.querySelectorAll('header,main,nav,aside,footer,[role=main]')].map(el=>el.localName),
      headings: [...document.querySelectorAll('h1,h2')].map(el=>el.innerText),
      journeys: document.documentElement.dataset.journey || ''
    }));
    stats.defects = await page.evaluate(geometry);
    // The static mock has no template JavaScript to implement its example navigation and toolbar.
    const inert = await page.evaluate(names => {
      const issues = new Set();
      for (const link of document.querySelectorAll('a[href]')) {
        const [file, id] = link.getAttribute('href').split('#');
        if (file ? !names.includes(file) : !id || !document.getElementById(id))
          issues.add('Missing link target ' + link.getAttribute('href') + '. Link to a real section or omit it.');
      }
      for (const button of document.querySelectorAll('button:enabled, input[type=button]:enabled')) {
        if (button.popoverTargetElement || button.commandForElement ||
            (button.form && button.type === 'reset') ||
            (button.form?.method === 'dialog' && button.type === 'submit')) continue;
        const label = button.textContent.trim() || button.getAttribute('aria-label') || button.value;
        issues.add('Inert button "' + label + '". Remove it or use a working native control.');
      }
      return [...issues];
    }, screens.map(s => s.name));
    stats.defects.push(...inert);
    await page.screenshot({path:screen.output, animations:'disabled', fullPage:true});
    const disclosures = page.locator('details > summary:visible');
    stats.disclosures = await disclosures.count();
    for (const summary of await disclosures.all()) {
      const before = await summary.evaluate(el => el.parentElement.open);
      await summary.focus();
      await page.keyboard.press('Enter');
      const opened = await summary.evaluate(el => el.parentElement.open);
      if (opened === before) {
        stats.defects.push('Keyboard did not toggle disclosure');
        continue;
      }
      if (opened) {
        for (const issue of await page.evaluate(geometry)) {
          if (!stats.defects.includes(issue)) stats.defects.push('Expanded disclosure: ' + issue);
        }
        if (!stats.expanded) {
          // Focus scrolls to the summary. Reset for full-page evidence so sticky headers stay at the top.
          await page.evaluate(() => window.scrollTo({top:0,left:0,behavior:'instant'}));
          await page.screenshot({path:screen.output.slice(0,-4)+'.expanded.png', animations:'disabled',fullPage:true});
          stats.expanded = true;
        }
      }
      await summary.evaluate(el=>el.scrollIntoView({block:'center'}));
      const box = await summary.boundingBox();
      if (box) await page.mouse.click(box.x + box.width/2, box.y + box.height/2);
      if (await summary.evaluate(el=>el.parentElement.open) !== before) {
        stats.defects.push('Pointer did not restore disclosure');
        await summary.evaluate((el,open)=>{el.parentElement.open=open},before);
      }
    }
    const toggle = page.locator('input[type=checkbox]:enabled').first();
    if (await toggle.count() && await toggle.isVisible()) {
      const before = await toggle.isChecked();
      const target = await toggle.evaluate(el => (el.labels?.[0] || el).getBoundingClientRect().toJSON());
      stats.target = {width:target.width, height:target.height};
      await toggle.focus();
      await page.keyboard.press('Space');
      stats.keyboardToggle = (await toggle.isChecked()) !== before;
      const box = await toggle.boundingBox();
      if (box) await page.mouse.click(box.x + box.width/2, box.y + box.height/2);
      stats.pointerRestore = (await toggle.isChecked()) === before;
    }
    result.push({screen:path.basename(screen.name), ...stats});
  }
} finally { await browser.close(); }
console.log(JSON.stringify(result));
