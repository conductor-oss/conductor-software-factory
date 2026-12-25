// A screen's contract: every element that carries a UX theme component class (`ui-…`), in document order, with its
// classes, tag, role, text, nesting and box. The SAME code reads the product team's mock HTML (product release) and
// the live app (the build's `screens-render` check), so the two can be compared by code, not by eye or by a model
// (workers/common/screen_match.py). A build was delivered with a UI that matched no mock, and a model asked to
// compare the images never opened them (UI template RCA, 2026-11-30).
//
// In a check:   const { snapshot } = await import(process.env.SCREEN_CONTRACT); await snapshot(page, '.cc-cache/screens/01-queue');
//               writes 01-queue.json (the contract) and 01-queue.png (the screenshot).
// From a mock:  node screen_contract.mjs mock <file.html> <out-base> <width> <height>
//               renders the mock in the shared browser (PLAYWRIGHT_MODULE, PLAYWRIGHT_WS_ENDPOINT) and writes
//               <out-base>.png and <out-base>.contract.json.
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

// Runs inside the page. Boxes are in units of the viewport's width, so a tall page and a short one compare the same.
function readScreen() {
  const W = document.documentElement.clientWidth || window.innerWidth || 1;
  const ui = (el) => [...el.classList].filter((c) => c.startsWith('ui-')).sort();
  const nodes = [...document.querySelectorAll('[class*="ui-"]')].filter((el) => ui(el).length);
  const index = new Map(nodes.map((el, i) => [el, i]));
  const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const parents = nodes.map((el) => {
    let p = el.parentElement;
    while (p && !index.has(p)) p = p.parentElement;
    return p ? index.get(p) : -1;
  });
  const depths = [];
  parents.forEach((p, i) => { depths[i] = p < 0 ? 0 : depths[p] + 1; });  // a parent comes before its children
  const elements = nodes.map((el, i) => {
    const parent = parents[i];
    const depth = depths[i];
    const dynamic = Boolean(el.closest('[data-dynamic]'));
    const leaf = !el.querySelector('[class*="ui-"]');
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const visible = r.width > 0 && r.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
    return {
      classes: ui(el),
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role') || '',
      text: dynamic || !leaf ? null : norm(el.textContent).slice(0, 160),
      dynamic,
      parent,
      depth,
      visible,
      box: [r.left / W, (r.top + window.scrollY) / W, r.width / W, r.height / W].map((v) => Math.round(v * 1000) / 1000),
    };
  });
  return { viewport: { width: W, height: window.innerHeight }, pageHeight: document.documentElement.scrollHeight / W, elements };
}

export async function extract(page) {
  return page.evaluate(readScreen);
}

export async function snapshot(page, outBase, { json = `${outBase}.json` } = {}) {
  await page.evaluate(() => document.fonts?.ready).catch(() => {});
  const contract = await extract(page);
  fs.mkdirSync(path.dirname(outBase), { recursive: true });
  fs.writeFileSync(json, JSON.stringify(contract, null, 1));
  await page.screenshot({ path: `${outBase}.png`, fullPage: true, animations: 'disabled', caret: 'hide' });
  return contract;
}

async function mock(file, outBase, width, height) {
  const require = createRequire(path.join(process.env.PLAYWRIGHT_MODULE, 'index.js'));
  const { chromium } = require(process.env.PLAYWRIGHT_MODULE);
  const browser = process.env.PLAYWRIGHT_WS_ENDPOINT
    ? await chromium.connect(process.env.PLAYWRIGHT_WS_ENDPOINT) : await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
    await page.goto(pathToFileURL(path.resolve(file)).href, { waitUntil: 'load' });
    const c = await snapshot(page, outBase, { json: `${outBase}.contract.json` });  // the mock's PNG beside its HTML
    console.log(`screen-contract: ${path.basename(file)}: ${c.elements.length} theme element(s)`);
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(new URL(import.meta.url).pathname) && process.argv[2] === 'mock') {
  const [, , , file, outBase, w, h] = process.argv;
  mock(file, outBase, Number(w) || 1440, Number(h) || 1000).catch((e) => { console.error(`screen-contract: ${e.message}`); process.exit(1); });
}
