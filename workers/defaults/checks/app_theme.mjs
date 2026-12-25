// app_theme.mjs <url>: the page at <url> renders in the app's theme, as a person sees it (called by app_starts.py).
// Added and kept up to date by the harness; do not edit it.
//
// The design check reads the code (tokens declared, classes named); it passed on apps whose page never loaded the
// theme's stylesheet, or loaded it and then painted over it (2026-12-04, the person: "the styles are hit or miss").
// This looks at the rendered page in the harness's browser:
// 1. the theme's tokens are on the page with the theme's values (its tokens.css is loaded, not a copy that drifted);
// 2. the body is set in the theme's typeface;
// 3. the page is built from the theme's components (at least MIN_COMPONENTS elements use its classes);
// 4. every colour a visible element is painted in is one of the page's own tokens (the theme's, the product's, or
//    one the app declares as a token): no colour from nowhere.
import fs from 'node:fs';
import path from 'node:path';

const MIN_COMPONENTS = 5, MAX_OFF_PALETTE = 3, MIN_TOKEN_SHARE = 0.9;
const url = process.argv[2];
const localTls = process.env.FACTORY_THEME_LOCAL_TLS === url && new URL(url).hostname === 'localhost';
const root = process.cwd();
const read = p => { try { return fs.readFileSync(path.join(root, p), 'utf8'); } catch { return ''; } };
const tokensOf = css => {
  const out = {};
  for (const block of css.matchAll(/:root\s*\{([^}]*)\}/g))
    for (const m of block[1].matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[m[1]] = m[2].trim();
  return out;
};
// A product team's tokens are the contract when there is a hand-over (common/design_check.py); else the theme's.
const themeCss = read('product/ux/tokens.css') || read('.ux-theme/web/tokens.css');
const componentsCss = read('.ux-theme/web/components.css') || read('product/ux/components.css');
const tokens = tokensOf(themeCss);
const classes = [...new Set([...componentsCss.matchAll(/\.([a-zA-Z][\w-]*)/g)].map(m => m[1]))];
if (!Object.keys(tokens).length) { console.log('note: the theme declares no tokens; nothing to compare'); process.exit(0); }

const { scenario } = await import(process.env.PLAYWRIGHT_SCENARIO);
let problems = [];
// A Flutter web app paints on a canvas: there is no DOM to read, so its screen is judged by its pixels. The colours
// that cover most of the screen must be the theme's (within a small distance: anti-aliasing, elevation tints).
const FLUTTER = 'flutter-view, flt-glass-pane, flt-scene-host';
const COVER = 0.9, NEAR = 24, MAX_OFF_SHARE = 0.08;
async function flutterScreen(page) {
  for (let i = 0; i < 60; i++) {   // the first frame: Flutter builds its scene after the engine boots (x 0.5 s)
    if (await page.evaluate(sel => { const v = document.querySelector(sel); return !!v && !!(v.shadowRoot || v).querySelector('canvas, flt-scene, flt-canvas-container'); }, FLUTTER)) break;
    await page.waitForTimeout(500);
  }
  await page.waitForTimeout(1000);
  const png = (await page.screenshot()).toString('base64');
  return page.evaluate(async ({ png, tokens, COVER, NEAR }) => {
    const probe = document.createElement('i'); probe.style.display = 'none'; document.body.appendChild(probe);
    for (const [k, v] of Object.entries(tokens)) probe.style.setProperty(k, v);
    const rgb = name => { probe.style.color = ''; probe.style.color = `var(${name})`; const m = getComputedStyle(probe).color.match(/\d+(\.\d+)?/g); return m ? m.slice(0, 3).map(Number) : null; };
    const palette = Object.keys(tokens).map(rgb).filter(Boolean);
    const img = await createImageBitmap(await (await fetch(`data:image/png;base64,${png}`)).blob());
    const c = document.createElement('canvas'); c.width = img.width; c.height = img.height;
    const ctx = c.getContext('2d'); ctx.drawImage(img, 0, 0);
    const d = ctx.getImageData(0, 0, c.width, c.height).data, buckets = new Map();
    for (let i = 0; i < d.length; i += 4) {
      const key = (d[i] >> 3) << 10 | (d[i + 1] >> 3) << 5 | (d[i + 2] >> 3);
      const b = buckets.get(key) || { n: 0, r: 0, g: 0, b: 0 }; b.n++; b.r += d[i]; b.g += d[i + 1]; b.b += d[i + 2]; buckets.set(key, b);
    }
    const total = d.length / 4, sorted = [...buckets.values()].sort((a, b) => b.n - a.n);
    let covered = 0, off = 0; const offColours = [];
    for (const b of sorted) {
      if (covered / total >= COVER) break;
      covered += b.n;
      const col = [b.r / b.n, b.g / b.n, b.b / b.n].map(Math.round);
      const near = Math.min(...palette.map(p => Math.hypot(p[0] - col[0], p[1] - col[1], p[2] - col[2])));
      if (near > NEAR) { off += b.n; offColours.push(`rgb(${col.join(', ')}) on ${(100 * b.n / total).toFixed(1)}% of the screen`); }
    }
    probe.remove();
    return { palette: palette.length, off: off / total, offColours: offColours.slice(0, 8), colours: sorted.length };
  }, { png, tokens, COVER, NEAR });
}
await scenario(async ({ page }) => {
  await page.waitForLoadState('networkidle').catch(() => {});
  if (await page.$(FLUTTER)) {
    const r = await flutterScreen(page);
    if (r.off > MAX_OFF_SHARE)
      problems.push(`${(100 * r.off).toFixed(1)}% of the screen is painted in colours that are none of the theme's `
                    + `${r.palette} tokens: ${r.offColours.join('; ')} — build the screen from lib/theme`);
    console.log(`theme at ${url} (a Flutter canvas, judged by its pixels): ${(100 * (1 - r.off)).toFixed(1)}% of the `
                + `screen's main colours are the theme's tokens`);
    return;
  }
  const r = await page.evaluate(({ tokens, classes, MIN_COMPONENTS }) => {
    const cs = getComputedStyle(document.documentElement);
    // A colour in its computed form, as the page paints it: a probe element resolves var(), color-mix(), oklch().
    const probe = document.createElement('i'); probe.style.display = 'none'; document.body.appendChild(probe);
    const paint = v => { probe.style.color = ''; probe.style.color = v; return probe.style.color ? getComputedStyle(probe).color : ''; };
    const isColour = v => /^(#|rgb|hsl|oklch|oklab|lab|lch|color\(|color-mix)/i.test(v.trim());
    const colourTokens = Object.entries(tokens).filter(([, v]) => isColour(v) || /^var\(/.test(v));
    const mismatched = [];
    for (const [name, value] of colourTokens) {
      const onPage = cs.getPropertyValue(name).trim();
      if (!onPage) { mismatched.push(`${name} is not on the page`); continue; }
      const a = paint(onPage), b = paint(value.includes('var(') ? onPage : value);
      if (a && b && a !== b) mismatched.push(`${name} is ${onPage} on the page, ${value} in the theme`);
    }
    // Every colour token the page defines (theme, product, the app's own), resolved.
    const palette = new Set(['rgba(0, 0, 0, 0)']);
    for (const sheet of document.styleSheets) {
      let rules; try { rules = sheet.cssRules; } catch { continue; }
      for (const rule of rules) {
        if (!rule.style) continue;
        for (const prop of rule.style) if (prop.startsWith('--')) { const c = paint(`var(${prop})`); if (c) palette.add(c); }
      }
    }
    for (const n of Array.from(cs).filter(p => p.startsWith('--'))) { const c = paint(`var(${n})`); if (c) palette.add(c); }
    const fontToken = tokens['--font-sans'] || tokens['--font-body'] || tokens['--font'] || '';
    const want = fontToken.split(',')[0].replace(/["']/g, '').trim();
    const bodyFont = getComputedStyle(document.body).fontFamily;
    const used = new Set(classes);
    const components = Array.from(document.querySelectorAll('[class]')).filter(el => Array.from(el.classList).some(c => used.has(c)));
    const off = [];
    const transparent = c => /rgba\(.*,\s*0\)$/.test(c) || c === 'transparent';
    for (const el of document.querySelectorAll('body *')) {
      const s = getComputedStyle(el), box = el.getBoundingClientRect();
      if (s.display === 'none' || s.visibility === 'hidden' || box.width === 0 || box.height === 0 || el === probe) continue;
      const paints = [['color', el.childNodes.length && el.innerText && el.innerText.trim() ? s.color : ''],
                      ['background-color', s.backgroundColor],
                      ['border-color', parseFloat(s.borderTopWidth) > 0 ? s.borderTopColor : '']];
      for (const [prop, c] of paints) {
        if (!c || transparent(c)) continue;
        const solid = c.replace(/^rgba\((\d+), (\d+), (\d+), 1\)$/, 'rgb($1, $2, $3)');
        if (!palette.has(c) && !palette.has(solid)) {
          const tag = el.tagName.toLowerCase() + (el.id ? `#${el.id}` : '') + (el.classList.length ? '.' + Array.from(el.classList).slice(0, 2).join('.') : '');
          off.push(`${tag} ${prop} ${c}`);
        }
      }
    }
    probe.remove();
    return { colourTokens: colourTokens.length, mismatched, want, bodyFont, components: components.length,
             off: [...new Set(off)], paletteSize: palette.size, MIN_COMPONENTS };
  }, { tokens, classes, MIN_COMPONENTS });
  const share = r.colourTokens ? 1 - r.mismatched.length / r.colourTokens : 1;
  if (share < MIN_TOKEN_SHARE)
    problems.push(`the theme's tokens are not what the page uses (${r.mismatched.length} of ${r.colourTokens} off): `
                  + r.mismatched.slice(0, 8).join('; ') + ' — load the theme\'s tokens.css as it is, before the app\'s own CSS');
  if (r.want && !r.bodyFont.toLowerCase().includes(r.want.toLowerCase()))
    problems.push(`the body is set in ${r.bodyFont}, not the theme's ${r.want}`);
  if (classes.length && r.components < MIN_COMPONENTS)
    problems.push(`only ${r.components} element(s) use the theme's components (at least ${MIN_COMPONENTS}): build the `
                  + 'screen from the classes in .ux-theme/web/components.css, not from styles of its own');
  if (r.off.length > MAX_OFF_PALETTE)
    problems.push(`${r.off.length} element(s) are painted in colours that are no token of the page: `
                  + r.off.slice(0, 8).join('; ') + ' — use the theme\'s tokens, or declare a new colour as a token');
  console.log(`theme at ${url}: ${r.colourTokens - r.mismatched.length}/${r.colourTokens} colour tokens as the theme has `
              + `them; body font ${r.bodyFont}; ${r.components} elements on its components; ${r.off.length} off-palette paint(s)`);
}, { url, viewport: { width: 1280, height: 800 }, ...(localTls ? {
  setup: async ({ context }) => context.route('**/*', async route => {
    const target = route.request().url();
    if (new URL(target).origin !== new URL(url).origin) return route.abort();
    const res = await fetch(target, { redirect: 'manual' });
    await route.fulfill({status: res.status, contentType: res.headers.get('content-type') || 'application/octet-stream',
      ...(res.headers.has('location') ? {headers: {location: res.headers.get('location')}} : {}), body: Buffer.from(await res.arrayBuffer())});
  })} : {}) });
if (problems.length) { for (const p of problems) console.log(`FAIL: ${p}`); process.exit(1); }
console.log('PASS: the page renders in the theme');
