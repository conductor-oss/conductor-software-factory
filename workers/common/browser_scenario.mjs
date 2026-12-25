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
//   for 8 hours (run 8064c234).
// - the app: `start` runs in the foreground of the scenario, readiness is an HTTP answer from `url`
//   (never text on the page), and the app is stopped afterwards. A script that waited for a heading's
//   text swallowed Playwright's "matched 2 elements" error in its retry loop, reported "application
//   was not ready", and the team rebuilt a working launcher for three hours (run 3e3991fc).
// - the ports: every name in `ports` gets a free port for THIS run, passed to the app in its
//   environment and substituted for `{NAME}` in `url`. Fixed ports collided whenever two sessions,
//   an evaluation or another run started the app at once, and the loser's "port in use" sent agents
//   to write port-reuse logic into the launcher (run 3e3991fc).
// - the verdict: a thrown error prints one line (plus the app's log tail when the app never answered)
//   and sets exit code 1; the body may also set process.exitCode itself.
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { spawn } from 'node:child_process';
import { createServer } from 'node:net';

const { chromium } = await import(process.env.PLAYWRIGHT_MODULE + '/index.mjs');
const READY_ATTEMPTS = 240; // x 0.5 s: a cold Maven or npm start included

function startApp(start, env) {
  const log = [];
  const child = spawn(start[0], start.slice(1), {
    cwd: process.cwd(), detached: true, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, ...(env || {}) },
  });
  for (const s of [child.stdout, child.stderr]) s.on('data', c => { log.push(String(c)); if (log.length > 400) log.shift(); });
  child.on('error', e => log.push(`could not start ${start.join(' ')}: ${e.message}\n`));
  return { child, tail: () => log.join('').slice(-1500) };
}

function stopApp(app) {
  if (!app) return;
  try { process.kill(-app.child.pid, 'SIGTERM'); } catch {}
  app.child.stdout?.destroy(); app.child.stderr?.destroy(); app.child.unref();
}

async function waitForApp(url, app) {
  let last = '';
  for (let i = 0; i < READY_ATTEMPTS; i += 1) {
    if (app && app.child.exitCode !== null) {
      throw new Error(`the app exited (code ${app.child.exitCode}) before ${url} answered:\n${app.tail()}`);
    }
    try {
      const r = await fetch(url);
      if (r.status < 500) return;
      last = `HTTP ${r.status}`;
    } catch (e) { last = e.cause?.code || e.message; }
    await new Promise(r => setTimeout(r, 500));
  }
  throw new Error(`${url} never answered (${last})${app ? `; app log:\n${app.tail()}` : ''}`);
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => { const { port } = server.address(); server.close(() => resolve(port)); });
  });
}

// A text box can fit the rectangle but cross a curved outline (57809eb8). Look at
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
    // A horizontal-overflow check missed a reader that took four screens to turn a page (57809eb8).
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
        // b4a0588c fixed the label but the last line still crossed the border. Show the whole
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

// 57809eb8 checked horizontal overflow but never saw the clipped labels. Capture the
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
      // 17dd2b5b approved the first viewport. Its broken dialogue and navigation were three screens down.
      const { height, notes, detail } = await page.evaluate(layoutEvidence);
      const stem = name + '-' + size.width + 'x' + size.height + '-page' + height;
      if (notes.length) await writeFile(join(dir, stem + '.txt'), notes.join('\n'));
      const shot = { quality: 88, scale: 'css', animations: 'disabled', type: 'jpeg' };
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
  let browser, app;
  try {
    const given = {};
    for (const name of ports || []) given[name] = String(await freePort());
    if (url) url = url.replace(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (m, name) => given[name] ?? m);
    if (start) app = startApp(start, { ...(env || {}), ...given });
    if (url) await waitForApp(url, app);
    browser = await chromium.connect(process.env.PLAYWRIGHT_WS_ENDPOINT);
    // `context`: Playwright's context options, e.g. { geolocation: { latitude, longitude }, permissions: ['geolocation'],
    // timezoneId, colorScheme, locale }. Granting them here is what a real browser does; a script that replaced
    // navigator.geolocation instead raced the app's first load (run f1115a84).
    const context = await browser.newContext({ ...(contextOptions || {}), ...(viewport ? { viewport } : {}) });
    const page = await context.newPage();
    // `setup({ page, context })` runs BEFORE the page opens: fakes (page.addInitScript, page.route) installed in the
    // body come after the first load and never reach it (run f1115a84's checks failed on exactly that).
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
    if (process.exitCode === undefined) process.exitCode = 0;
  } catch (error) {
    console.error(`scenario failed: ${error?.message ?? error}`);
    process.exitCode = 1;
  } finally {
    if (browser) await browser.close().catch(() => {});
    stopApp(app);
  }
}
