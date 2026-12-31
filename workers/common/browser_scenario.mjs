// One browser scenario on the harness's shared browser (common/browser_service), installed next to
// Playwright and handed to every session and check run as PLAYWRIGHT_SCENARIO.
//
//   const { scenario } = await import(process.env.PLAYWRIGHT_SCENARIO);
//   await scenario(async ({ page }) => { /* drive and assert */ }, {
//     start: ['bash', 'start.sh'], ports: ['BACKEND_PORT', 'FRONTEND_PORT'],
//     url: 'http://127.0.0.1:{FRONTEND_PORT}', viewport: { width: 1280, height: 800 } });
//
// The harness owns the parts every scenario needs and that went wrong when each script wrote its own:
// - the connection: it connects, opens a context and page, and always closes the connection. A script
//   that closed only its context kept Node alive after it PASSED, and the delivery audit waited on it
//   for 8 hours (run R144).
// - the app: `start` may launch background services. Readiness is an HTTP answer from `url`
//   (never text on the page). The scenario stops its group. Use the project stop script for detached
//   services in other groups. A script that waited for a heading's
//   text swallowed Playwright's "matched 2 elements" error in its retry loop, reported "application
//   was not ready", and the team rebuilt a working launcher for three hours (run R067).
// - the ports: every name in `ports` gets a free port for THIS run, passed to the app in its
//   environment and substituted for `{NAME}` in `url`. Fixed ports collided whenever two sessions,
//   an evaluation or another run started the app at once, and the loser's "port in use" sent agents
//   to write port-reuse logic into the launcher (run R067).
// - the verdict: a thrown error prints one line (plus the app's log tail when the app never answered)
//   and rejects the caller's await. A caller must never continue into its success path.
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { waitForApp, launch, dispose } from './readiness.mjs';
import { spawn } from 'node:child_process';


const { chromium } = await import(process.env.PLAYWRIGHT_MODULE + '/index.mjs');

function startApp(start, env) {
  const log = [];
  const child = spawn(start[0], start.slice(1), {
    cwd: process.cwd(), detached: true, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, PORT: undefined, ...(env || {}) },
  });
  for (const s of [child.stdout, child.stderr]) s.on('data', c => { log.push(String(c)); if (log.length > 400) log.shift(); });
  child.on('error', error => { child.spawnError = error; });
  return { child, tail: () => log.join('').slice(-1500) };
}

// A text box can fit the rectangle but cross a curved outline (R095). Look at
// rendered line fragments. These are leads for the reviewer, never pass/fail rules.
function layoutEvidence() {
  const height = document.documentElement.scrollHeight;
  const controls = [...document.querySelectorAll('button, [role=button], a[href]')]
    .filter(el => el.getClientRects().length && el.getBoundingClientRect().top >= innerHeight);
  const notes = [];
  let detail;
  if (controls.length) {
    const names = controls.slice(0, 4).map(el => (el.getAttribute('aria-label') || el.innerText || '').trim().slice(0, 50));
    notes.push(height + 'px document, ' + innerHeight + 'px viewport. Controls below the fold: ' + names.join(', '));
    // A horizontal-overflow check missed a reader that took four screens to turn a page (R095).
    const tallest = [...document.querySelectorAll('img, video, canvas, svg')]
      .reduce((max, el) => Math.max(max, el.getBoundingClientRect().height), 0);
    if (tallest > innerHeight) notes.push('Media is ' + Math.ceil(tallest) +
      'px tall and cannot be viewed whole at this size.');
    if (height > 2 * innerHeight) notes.push('Content spans ' + (height / innerHeight).toFixed(1) +
      ' viewports. For discrete media with page controls this splits one composition across screens. ' +
      'Fit the whole page and its controls; retain scrolling for intentionally continuous content.');
  }
  const px = (value, size) => parseFloat(value) * (value.endsWith('%') ? size / 100 : 1);
  const range = document.createRange();
  for (const el of document.querySelectorAll('body *')) {
    if (!el.firstChild || !el.getClientRects().length) continue;
    const style = getComputedStyle(el);
    if (!parseFloat(style.borderTopWidth) || style.transform !== 'none') continue;
    const box = el.getBoundingClientRect();
    const corners = ['TopLeft', 'TopRight', 'BottomRight', 'BottomLeft'].map(corner => {
      const [x, y = x] = style['border' + corner + 'Radius'].split(' ');
      return [px(x, box.width), px(y, box.height)];
    });
    if (!corners.some(([x, y]) => x > 0 && y > 0)) continue;
    // CSS scales overlapping radii down by a common factor (e.g. pill buttons).
    const [[a,b],[c,d],[e,f],[g,h]] = corners;
    const scale = Math.min(1, box.width/(a+c), box.width/(e+g), box.height/(b+h), box.height/(d+f));
    const nodes = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = nodes.nextNode(); node; node = nodes.nextNode()) {
      if (!node.data.trim()) continue;
      range.selectNodeContents(node);
      const outside = [...range.getClientRects()].some(line => {
        if (line.width < 4 || line.height < 4) return false;
        const left = line.left - box.left + 2, right = box.right - line.right + 2;
        const top = line.top - box.top + line.height * .2, bottom = box.bottom - line.bottom + line.height * .2;
        return [[left,top],[right,top],[right,bottom],[left,bottom]].some(([x,y], index) => {
          const [rx, ry] = corners[index].map(r => r * scale);
          return x < rx && y < ry && rx > 0 && ry > 0 && (1-x/rx)**2 + (1-y/ry)**2 > 1;
        });
      });
      if (outside) {
        notes.push('Text may cross the curved border of ' + el.tagName + ' at y=' +
          Math.round(box.top + scrollY) + ': ' + node.data.trim().slice(0, 75));
        // R200 fixed the label but the last line still crossed the border. Show the whole
        // region at reading size and report every offending line, including after an edit.
        detail ??= Math.max(0, Math.min(height - innerHeight, Math.floor(box.top + scrollY - 60)));
        if (notes.length >= 10) break;
      }
    }
    if (notes.length >= 10) break;
  }
  if (detail !== undefined) notes.unshift('Inspect border collisions at native size. If confirmed, use a ' +
    'content-sized shape with bounded corner radii or a wider text inset. Check that any pointer joins ' +
    'the outline. Reinspect every affected line after edits, including wrapped text.');
  return { height, notes, detail };
}

// R095 checked horizontal overflow but never saw the clipped labels. Capture the
// actual state (including client-side data) before closing it, without another launch.
async function captureView(page, label) {
  const dir = process.env.FACTORY_RENDER_DIR;
  if (!dir || page.isClosed()) return;
  const original = page.viewportSize();
  const name = String(label).replace(/[^a-z0-9_-]+/gi, '-').slice(0, 80);
  try {
    await mkdir(dir, { recursive: true });
    // One page owns this state. Resizing it preserves cookies, in-memory navigation and fixtures.
    for (const size of [{ width: 1366, height: 768 }, { width: 390, height: 844 }]) {
      await page.setViewportSize(size);
      await page.evaluate(async () => {
        await document.fonts.ready;
        await Promise.all([...document.images].filter(i => i.complete && i.naturalWidth).map(i => i.decode().catch(() => {})));
      });
      // R029 approved the first viewport. Its broken dialogue and navigation were three screens down.
      const { height, notes, detail } = await page.evaluate(layoutEvidence);
      const stem = name + '-' + size.width + 'x' + size.height + '-page' + height;
      if (notes.length) await writeFile(join(dir, stem + '.txt'), notes.join('\n'));
      const shot = { quality: 88, scale: 'css', animations: 'disabled', type: 'jpeg', timeout: 30_000 };
      if (detail !== undefined && height > size.height) {
        await page.screenshot({ ...shot, path: join(dir, stem + '-detail.jpg'), fullPage: true,
          clip: { x: 0, y: detail, width: size.width, height: size.height } });
      }
      // Bound the image allocation on very long feeds. Include the end, where navigation often lives.
      if (height > 5 * size.height) {
        await page.screenshot({ ...shot, path: join(dir, stem + '-top.jpg') });
        await page.screenshot({ ...shot, path: join(dir, stem + '-end.jpg'), fullPage: true,
          clip: { x: 0, y: height - size.height, width: size.width, height: size.height } });
      } else {
        await page.screenshot({ ...shot, path: join(dir, stem + '.jpg'), fullPage: true,
          clip: { x: 0, y: 0, width: size.width, height } });
      }
    }
  } catch (error) {
    console.warn('Render unavailable. Inspect this view live: ' + error.message);
  } finally {
    if (original && !page.isClosed()) await page.setViewportSize(original).catch(() => {});
  }
}

export async function scenario(body, { viewport, context: contextOptions, setup, start, env, url, ports } = {}) {
  let browser, app, state;
  try {
    if (start) {
      state = await launch({ start, env, url, ports }, process.cwd(), {}, false, async attempt => {
        app = startApp(attempt.cfg.start.map(attempt.fill), attempt.env);
        url = attempt.url;
        if (url) await waitForApp(url, app.child, app.tail, fetch, attempt);
      }, attempt => dispose(attempt, app?.child));
    } else if (url) await waitForApp(url, null, () => '', fetch);
    const given = state?.ports || {};
    browser = await chromium.connect(process.env.PLAYWRIGHT_WS_ENDPOINT);
    // A script that waits for something that never appears fails after 10 seconds instead of Playwright's 30, also in
    // the contexts it opens itself. Loading a page keeps its 30, and a script can set a longer wait where it needs one.
    const open = browser.newContext.bind(browser);
    browser.newContext = async options => {
      const opened = await open(options);
      opened.setDefaultTimeout(10_000);
      opened.setDefaultNavigationTimeout(30_000);
      return opened;
    };
    // `context`: Playwright's context options, e.g. { geolocation: { latitude, longitude }, permissions: ['geolocation'],
    // timezoneId, colorScheme, locale }. Granting them here is what a real browser does; a script that replaced
    // navigator.geolocation instead raced the app's first load (run R271).
    const context = await browser.newContext({ ...(contextOptions || {}), ...(viewport ? { viewport } : {}) });
    const page = await context.newPage();
    // `setup({ page, context })` runs BEFORE the page opens: fakes (page.addInitScript, page.route) installed in the
    // body come after the first load and never reach it (run R271's checks failed on exactly that).
    if (setup) await setup({ page, context });
    if (url) await page.goto(url);
    let captured = false;
    const capture = async label => {
      captured = true;
      await captureView(page, label);
    };
    const inspect = () => page.evaluate(layoutEvidence);
    await body({ page, context, browser, url, ports: given, capture, inspect });
    if (!captured) await captureView(page, 'smoke');
    if (process.exitCode) throw new Error('scenario set exit code ' + process.exitCode);
  } catch (error) {
    console.error(`scenario failed: ${error?.message ?? error}`);
    process.exitCode ||= 1;
    throw error;
  } finally {
    if (browser) await browser.close().catch(() => {});
    dispose(state, app?.child);
  }
}
