// The QA kit (workers/common/qa.py, docs/QA.md): what every QA test uses, the same on every backend.
//
//   const qa = await import(process.env.QA_KIT);
//   await qa.main(async () => {
//     await qa.withApp(async (app) => {
//       const ledger = qa.ledger();
//       await qa.race(8, async (i) => { /* write */ ledger.wrote(key, value); }, { rounds: 20 });
//       await ledger.verify(async (key) => readBack(app, key));
//     });
//   });
//
// A test is run by `.cc-cache/bin/qa-run` in a fresh copy of the code under test (common/qa_run.py), so
// `withApp` starts the app from the current directory: its own state, its own ports. The kit owns what went
// wrong when every script wrote its own: the app's life cycle and its ports, counted waits that print (a
// silent wait looks stalled to the harness), faults that can only ever hit the app the kit itself started,
// and what a test's assertions do not look at: errors in the app's log, memory and open files, processes
// and ports left behind. Those are written to $QA_SIGNALS and reach the QA lead.
import { waitForApp, launch, dispose } from './readiness.mjs';
import { spawn, spawnSync } from 'node:child_process';
import net from 'node:net';
import http from 'node:http';
import https from 'node:https';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const challenge = process.env.QA_CHALLENGE;
const resultPath = process.env.QA_RESULT;
const attempt = process.env.QA_ATTEMPT;
delete process.env.QA_CHALLENGE;
delete process.env.QA_RESULT;
const writeResult = fs.writeFileSync.bind(fs);
let comparisons = 0;
const RUN_DIR = process.env.QA_RUN_DIR || process.cwd();
export const TARGET = process.env.QA_TARGET_URL || '';
export const SECONDS = Number(process.env.QA_SECONDS || 30);
export const NOT_RUN = 69; // the exit code of a test that could not run (qa.NOT_RUN_CODES)
const LOOPBACK = new Set(['127.0.0.1', 'localhost', '::1']);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return fallback; }
}
export const config = readJson(path.join(RUN_DIR, '.cc', 'qa', 'app.json'), {});

const requireFrom = createRequire(path.join(process.env.QA_MODULES || RUN_DIR, 'noop.js'));
// A module the harness installed, as what it exports. An ES-module-only package (pixelmatch) arrives as a
// namespace whose `default` is the function, whether Node loaded it through require or through import: used as
// the namespace, `pixelmatch(...)` is "not a function" (QA run R007's visual charter died on exactly that).
async function mod(name) {
  let loaded;
  try { loaded = requireFrom(name); } catch (e) {
    if (e.code !== 'ERR_REQUIRE_ESM') throw new Error(`the QA kit needs ${name}, which the harness installs in ${process.env.QA_MODULES}: ${e.message}`);
    loaded = await import(pathToFileURL(requireFrom.resolve(name)).href);
  }
  return loaded && typeof loaded !== 'function' && loaded.default !== undefined ? loaded.default : loaded;
}

// ── running a test ────────────────────────────────────────────────────────────────────────────
// `main` gives a test its verdict: exit 0, or one line saying what broke and exit 1. It always lets the
// process end (an open handle kept a passing scenario alive for hours, run R144).
class QAAssertion extends Error {}
export async function main(body) {
  let code = 0;
  let kind = 'pass';
  try { await body(); } catch (error) {
    // A test whose app never came up has tested nothing: it says so with its own exit code (NOT_RUN), and the
    // harness reports it as not run, never as a finding. Every "failure" of QA run R007 was a database
    // that would not start, reported by its testers as a failed requirement.
    console.error(`${error?.notRun ? 'NOT RUN' : 'FAILED'}: ${error?.message ?? error}`);
    code = error?.notRun ? NOT_RUN : 1;
    kind = error?.notRun ? 'blocked'
      : error instanceof QAAssertion || error?.code === 'ERR_ASSERTION' ? 'assertion' : 'unknown';
  }
  process.exitCode = process.exitCode || code;
  if (resultPath) {
    if (kind === 'pass' && !comparisons) kind = 'unknown';
    writeResult(resultPath, JSON.stringify({attempt, challenge, kind}), {flag:'wx'});
  }
  setImmediate(() => process.exit(process.exitCode));
}

export function assert(condition, message) {
  comparisons++;
  if (!condition) throw new QAAssertion(message || 'assertion failed');
}

// A counted wait that prints each attempt: never an unbounded loop, never silent.
export async function eventually(check, { attempts = 40, delayMs = 250, what = 'the condition' } = {}) {
  let last;
  for (let i = 1; i <= attempts; i += 1) {
    try {
      const value = await check();
      if (value) { comparisons++; return value; }
      last = 'not yet';
    } catch (e) { last = e?.message ?? String(e); }
    console.log(`waiting for ${what}: attempt ${i} of ${attempts} (${last})`);
    await sleep(delayMs);
  }
  throw new Error(`${what} did not happen in ${attempts} attempts (${last})`);
}

export function evidence(name) {
  const dir = process.env.QA_EVIDENCE || path.join(RUN_DIR, '.cc', 'qa', 'evidence');
  fs.mkdirSync(dir, { recursive: true });
  return path.join(dir, name);
}

function signal(record) {
  const file = process.env.QA_SIGNALS;
  if (!file) return;
  try { fs.appendFileSync(file, JSON.stringify(record) + '\n'); } catch {}
}

// ── the app ───────────────────────────────────────────────────────────────────────────────────


function argv(command) {
  if (Array.isArray(command)) return command;
  const out = [];
  String(command || '').replace(/"([^"]*)"|'([^']*)'|(\S+)/g, (_m, a, b, c) => { out.push(a ?? b ?? c); return ''; });
  return out;
}

function groupPids(pgid) {
  const r = spawnSync('ps', ['-axo', 'pid=,pgid=,rss='], { encoding: 'utf8' });
  return String(r.stdout || '').split('\n').map((l) => l.trim().split(/\s+/).map(Number))
    .filter((p) => p.length === 3 && p[1] === pgid).map(([pid, , rss]) => ({ pid, rss }));
}

// A sandbox may deny ps. Probe our detached process group directly so
// restart and teardown never mistake unavailable resource stats for exit.
function alive(pgid) {
  if (!Number.isSafeInteger(pgid) || pgid <= 1) return false;
  try { process.kill(-pgid, 0); return true; }
  catch (error) { return error.code === 'EPERM'; }
}

const ERROR_LINE = /(uncaught|unhandled|traceback \(most recent|panic:|fatal|segmentation fault|\bError: |exception in thread)/i;

class App {
  constructor(cfg) {
    this.cfg = cfg;
    this.ports = {};
    this.proxies = [];
    this.lines = [];
    this.child = null;
    this.first = null;
  }

  // `{PORT}` in a command is the port the kit chose for that variable, as in the ready URL. A lead wrote
  // `vite --port {PORT}`: the URL was filled and the command was not, so Vite listened on a port of its own and the
  // probe waited on another; every suite of QA run R117 was reported "the app did not start".
  _fill(text) { return this.state.fill(text); }

  async _spawn() {
    const cfg = this.cfg;
    const start = argv(cfg.start).map((a) => this._fill(a));
    if (!start.length) return;
    const env = { ...process.env, PORT: undefined, ...this.state.env };
    if (cfg.coverage === 'node' && process.env.QA_COVERAGE) {
      // Node writes coverage only on a normal exit, and the kit stops apps with a signal: a preload writes it on
      // SIGUSR2, which the kit sends before it stops the app.
      fs.mkdirSync(process.env.QA_COVERAGE, { recursive: true });
      const preload = path.join(RUN_DIR, '.cc-cache', 'qa-coverage-preload.cjs');
      fs.mkdirSync(path.dirname(preload), { recursive: true });
      fs.writeFileSync(preload, "process.on('SIGUSR2', () => { try { require('node:v8').takeCoverage(); } catch {} });\n");
      env.NODE_V8_COVERAGE = process.env.QA_COVERAGE;
      env.NODE_OPTIONS = `${env.NODE_OPTIONS || ''} --require ${preload}`.trim();
    }
    const child = spawn(start[0], start.slice(1), { cwd: RUN_DIR, detached: true, stdio: ['ignore', 'pipe', 'pipe'], env });
    for (const s of [child.stdout, child.stderr]) {
      s.on('data', (c) => { for (const l of String(c).split('\n')) if (l) this.lines.push(l); if (this.lines.length > 2000) this.lines.splice(0, 500); });
    }
    child.on('error', error => { child.spawnError = error; });
    this.child = child;
    // The runner reads this when the test ends: an app whose test was cut off before it could stop it is not
    // left running (qa_run.py).
    try { fs.appendFileSync(path.join(RUN_DIR, '.cc-cache', 'qa-app-groups'), JSON.stringify({ group: child.pid, token: this.state.token, ports: this.ports }) + "\n"); } catch {}
    if (this.readyUrl) await this._ready();
    if (!this.first) this.first = this.resources();
  }

  async _ready() {
    const response = await waitForApp(this.readyUrl, this.child, () => this.log(), answers, this.state);
    this.selfSigned = response.selfSigned;
  }

  log(chars = 1500) { return this.lines.join('\n').slice(-chars); }

  get pid() { return this.child?.pid; }

  // Memory, open files and processes of everything the app started: the numbers a leak shows up in.
  resources() {
    if (!this.child) return { rssKb: 0, fds: 0, processes: 0 };
    const pids = groupPids(this.child.pid);
    let fds = 0;
    if (pids.length) {
      const r = spawnSync('lsof', ['-n', '-P', '-p', pids.map((p) => p.pid).join(',')], { encoding: 'utf8' });
      fds = Math.max(String(r.stdout || '').split('\n').filter(Boolean).length - 1, 0);
    }
    return { rssKb: pids.reduce((n, p) => n + p.rss, 0), fds, processes: pids.length };
  }

  async _gone(what) {
    for (let i = 1; i <= 60; i += 1) {
      if (!alive(this.child.pid)) return;
      if (i % 10 === 0) console.log(`waiting for the app to ${what}: attempt ${i} of 60`);
      await sleep(100);
    }
    try { process.kill(-this.child.pid, 'SIGKILL'); } catch {}
    await sleep(200);
  }

  // As if the machine died: no shutdown handler runs, nothing buffered is written.
  async kill() {
    console.log('fault: killing the app (SIGKILL)');
    try { process.kill(-this.child.pid, 'SIGKILL'); } catch {}
    await this._gone('die');
  }

  // Frozen and resumed: a pause as long as a garbage collection or a suspended machine.
  async stop() { console.log('fault: pausing the app (SIGSTOP)'); try { process.kill(-this.child.pid, 'SIGSTOP'); } catch {} }
  async cont() { console.log('fault: resuming the app (SIGCONT)'); try { process.kill(-this.child.pid, 'SIGCONT'); } catch {} }

  // Start it again in the same folder, on the same ports: the state it left on disk is what it finds.
  async restart() {
    if (this.child && alive(this.child.pid)) {
      try { process.kill(-this.child.pid, 'SIGTERM'); } catch {}
      await this._gone('stop');
    }
    console.log('restarting the app');
    await this._spawn();
  }

  // A fault proxy in front of one of the app's ports (default: its first): point a client at `proxy.port`.
  async proxy(port) {
    const upstream = Number(port || Object.values(this.ports)[0]);
    const p = await faultProxy(upstream);
    this.proxies.push(p);
    return p;
  }

  async _teardown() {
    for (const p of this.proxies) await p.close();
    const notes = [];
    let last = { rssKb: 0, fds: 0, processes: 0 };
    if (this.child) {
      last = alive(this.child.pid) ? this.resources() : last;
      if (alive(this.child.pid)) {
        if (this.cfg.coverage === 'node') { try { process.kill(-this.child.pid, 'SIGUSR2'); } catch {} await sleep(150); }
        try { process.kill(-this.child.pid, 'SIGCONT'); process.kill(-this.child.pid, 'SIGTERM'); } catch {}
        await this._gone('stop');
      }
      this.child.stdout?.destroy(); this.child.stderr?.destroy(); this.child.unref();
    }
    const stop = argv(this.cfg.stop).map((a) => this._fill(a));
    if (stop.length) spawnSync(stop[0], stop.slice(1), { cwd: RUN_DIR, stdio: 'ignore', timeout: 30000, env: { ...process.env, PORT: undefined, ...this.state.env } });
    const errors = this.lines.filter((l) => ERROR_LINE.test(l));
    if (errors.length) notes.push(`${errors.length} error line(s) in the app's log, e.g. "${errors[0].slice(0, 200)}"`);
    for (const [name, port] of Object.entries(this.ports)) {
      if (await bound(Number(port))) notes.push(`port ${name}=${port} was still bound after the app was stopped`);
    }
    if (this.first && last.fds && last.fds - this.first.fds >= 50) {
      notes.push(`open files grew from ${this.first.fds} to ${last.fds} while the test ran`);
    }
    if (this.first && this.first.rssKb && last.rssKb > this.first.rssKb * 3 && last.rssKb - this.first.rssKb > 200 * 1024) {
      notes.push(`memory grew from ${Math.round(this.first.rssKb / 1024)} MB to ${Math.round(last.rssKb / 1024)} MB while the test ran`);
    }
    signal({ kind: 'app', notes, errors: errors.slice(0, 5), first: this.first, last });
  }
}

function bound(port) {
  return new Promise((resolve) => {
    const s = net.connect({ port, host: '127.0.0.1' });
    s.setTimeout(2000, () => { s.destroy(); resolve(false); });
    s.once('connect', () => { s.destroy(); resolve(true); });
    s.once('error', () => resolve(false));
  });
}

// An app on this machine that signed its own certificate is trusted: nothing else could have signed it. An app
// serving HTTPS with a self-signed certificate never answered `fetch`, which verifies it, so the harness's probe found
// no app and the browser and visual suites were reported blocked, while the testers' own helpers reached it (QA run
// R239). Any other certificate error, and any certificate on another host, is still refused.
export function loopback(url) {
  try { return ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(new URL(url).hostname); } catch { return false; }
}

const SELF_SIGNED = new Set(['DEPTH_ZERO_SELF_SIGNED_CERT', 'SELF_SIGNED_CERT_IN_CHAIN']);

// `{ status, selfSigned }` of a GET to `url`.
function answers(url, { signal = AbortSignal.timeout(2000) } = {}) {
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const req = (u.protocol === 'https:' ? https : http).get(u, { signal, rejectUnauthorized: !loopback(url) }, (res) => {
      res.resume();
      const why = res.socket?.authorizationError;
      const code = why ? String(why.code || why) : '';
      if (code && !SELF_SIGNED.has(code)) {
        reject(Object.assign(new Error(`certificate refused: ${code}`), { code }));
        return;
      }
      resolve({ status: res.statusCode, selfSigned: Boolean(code) });
    });
    req.on('error', reject);
  });
}

// Start the app the way `.cc/qa/app.json` says (options override it), run `body(app)`, stop the app.
// Against a deployed target nothing is started and the fault functions do not exist.
export async function withApp(body, options = {}) {
  const cfg = { ...config, ...options };
  if (TARGET) {
    const refuse = () => { throw new Error('this test runs against an app it did not start (a deployed target, or the shared instance of this run): to kill, restart or fault the app, run the test without --shared'); };
    // The run's shared instance is on this machine; a deployed target never is, so its certificate is always checked.
    const selfSigned = loopback(TARGET) ? await answers(TARGET).then((r) => r.selfSigned, () => false) : false;
    const target = { url: TARGET.replace(/\/+$/, ''), ports: {}, target: true, selfSigned, log: () => '', resources: () => ({ rssKb: 0, fds: 0, processes: 0 }),
      kill: refuse, stop: refuse, cont: refuse, restart: refuse, proxy: refuse };
    return body(target);
  }
  let app;
  const services = JSON.parse(process.env.QA_SERVICE_PORTS || '{}');
  try {
    await launch(cfg, RUN_DIR, services, Boolean(process.env.QA_RUN_DIR), async state => {
      app = new App(state.cfg);
      app.state = state;
      app.ports = state.ports;
      app.readyUrl = state.url;
      app.url = state.url ? new URL(state.url).origin : '';
      await app._spawn();
    }, async state => {
      try { await app?._teardown(); } finally { dispose(state, app?.child); }
    });
  } catch (error) {
    throw Object.assign(new Error(`the app did not start, so nothing was tested: ${error.message}`), { notRun: true });
  }
  // Faults, explicit restarts and assertions are outside automatic startup recovery.
  try { return await body(app); }
  finally {
    try { await app._teardown(); } finally { dispose(app.state, app.child); }
  }
}

// ── faults ────────────────────────────────────────────────────────────────────────────────────
// A TCP proxy to a port on THIS machine, whose behaviour a test switches: pass, delay, drop (close at once),
// reset, blackhole (accept and never answer). It refuses any upstream that is not loopback: a fault can only
// ever be injected between things the test itself started.
export async function faultProxy(upstreamPort, { host = '127.0.0.1' } = {}) {
  if (TARGET) throw new Error('this test runs against an app it did not start (a deployed target, or the shared instance of this run): to kill, restart or fault the app, run the test without --shared');
  if (!LOOPBACK.has(host)) throw new Error(`the fault proxy forwards only to this machine, not to ${host}`);
  let mode = 'pass', delayMs = 0;
  const sockets = new Set();
  const server = net.createServer((client) => {
    sockets.add(client);
    client.on('close', () => sockets.delete(client));
    client.on('error', () => {});
    if (mode === 'drop') { client.destroy(); return; }
    if (mode === 'reset') { client.resetAndDestroy?.() ?? client.destroy(); return; }
    if (mode === 'blackhole') { client.resume(); return; }
    const up = net.connect({ port: upstreamPort, host });
    sockets.add(up);
    up.on('close', () => { sockets.delete(up); client.destroy(); });
    up.on('error', () => client.destroy());
    client.on('close', () => up.destroy());
    const forward = (from, to) => from.on('data', (chunk) => {
      if (mode === 'blackhole') return;
      if (mode === 'delay' && delayMs) setTimeout(() => { if (!to.destroyed) to.write(chunk); }, delayMs);
      else to.write(chunk);
    });
    forward(client, up);
    forward(up, client);
  });
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
  const set = (next, text) => { mode = next; console.log(`fault: the proxy now ${text}`); };
  return {
    port: server.address().port,
    delay(ms) { delayMs = ms; set('delay', `delays every chunk by ${ms} ms`); },
    drop() { set('drop', 'closes every new connection'); for (const s of sockets) s.destroy(); },
    reset() { set('reset', 'resets every connection'); for (const s of sockets) (s.resetAndDestroy?.() ?? s.destroy()); },
    blackhole() { set('blackhole', 'accepts and never answers'); },
    heal() { delayMs = 0; set('pass', 'passes traffic again'); },
    close() { for (const s of sockets) s.destroy(); return new Promise((r) => server.close(() => r())); },
  };
}

// ── what was written ──────────────────────────────────────────────────────────────────────────
// Record every write the app ACKNOWLEDGED; after a fault or a race, read each one back.
export function ledger() {
  const written = new Map();
  return {
    wrote(key, value) { written.set(String(key), value); },
    get size() { return written.size; },
    async verify(read) {
      const problems = [];
      for (const [key, value] of written) {
        let got;
        try { got = await read(key); } catch (e) { problems.push(`${key}: reading it back failed (${e?.message ?? e})`); continue; }
        if (got === undefined || got === null) problems.push(`${key}: acknowledged and now missing`);
        else if (JSON.stringify(got) !== JSON.stringify(value)) problems.push(`${key}: wrote ${JSON.stringify(value)} and read back ${JSON.stringify(got)}`);
      }
      console.log(`ledger: ${written.size} acknowledged write(s) read back, ${problems.length} wrong`);
      if (problems.length) throw new QAAssertion(`${problems.length} of ${written.size} acknowledged writes are lost or changed: ${problems.slice(0, 5).join('; ')}`);
    },
  };
}

// ── techniques ────────────────────────────────────────────────────────────────────────────────
// n clients released at the same instant, repeated: what two users do at once to the same thing.
export async function race(n, client, { rounds = 20 } = {}) {
  const all = [];
  for (let round = 0; round < rounds; round += 1) {
    let release;
    const gate = new Promise((r) => { release = r; });
    const runs = Array.from({ length: n }, (_x, i) => gate.then(() => client(i, round)));
    release();
    all.push(await Promise.allSettled(runs));
    if ((round + 1) % 5 === 0 || round + 1 === rounds) console.log(`race: round ${round + 1} of ${rounds}, ${n} clients each`);
  }
  return all;
}

export const fc = await mod('fast-check').catch(() => null);

// Generated inputs; a failure is shrunk to the smallest case and printed with its seed.
export async function property(arbitrary, check, { runs = 200, seed } = {}) {
  if (!fc) throw new Error('fast-check is not installed in the harness cache');
  comparisons++;
  await fc.assert(fc.asyncProperty(arbitrary, async (value) => { await check(value); }), { numRuns: runs, seed, verbose: 1 });
  console.log(`property: held for ${runs} generated case(s)`);
}

// Random sequences of operations checked against a simple model (fast-check commands); `setup()` returns
// `{ model, real }` for each sequence.
export async function stateful(commands, setup, { runs = 100, maxCommands = 30, seed } = {}) {
  if (!fc) throw new Error('fast-check is not installed in the harness cache');
  comparisons++;
  await fc.assert(fc.asyncProperty(fc.commands(commands, { maxCommands }), async (sequence) => {
    await fc.asyncModelRun(setup, sequence);
  }), { numRuns: runs, seed, verbose: 1 });
  console.log(`stateful: ${runs} random sequence(s) of up to ${maxCommands} operations agreed with the model`);
}

export const boundaries = {
  // 0, 1, and one below, at and above every power of two up to 1 MiB: where buffers and limits live.
  sizes(maxPower = 20) {
    const out = new Set([0, 1, 2, 3]);
    for (let k = 2; k <= maxPower; k += 1) for (const d of [-1, 0, 1]) out.add(2 ** k + d);
    return [...out].sort((a, b) => a - b);
  },
  strings() {
    return ['', ' ', 'a', 'A'.repeat(255), 'A'.repeat(256), 'A'.repeat(65536), 'é', '日本語', '😀', 'é', '‮abc',
      'a\u0000b', 'line\nbreak', '\t', '"quoted"', "it's", '<script>alert(1)</script>', "'; DROP TABLE x;--", '../../etc/passwd',
      '%00', '{{7*7}}', 'null', 'undefined', 'true', '0', '-1', '1e309', ' leading', 'trailing '];
  },
  numbers() {
    return [0, -0, 1, -1, 2 ** 31 - 1, 2 ** 31, -(2 ** 31), 2 ** 32, 2 ** 53 - 1, 2 ** 53, -(2 ** 53), 0.1 + 0.2, 1e-9, 1e21, NaN, Infinity, -Infinity];
  },
};

// Run every value; report each one that fails (a throw, or a false return) rather than stopping at the first.
export async function sweep(values, check) {
  const failed = [];
  for (const value of values) {
    try { if ((await check(value)) === false) failed.push({ value, why: 'returned false' }); }
    catch (e) { failed.push({ value, why: e?.message ?? String(e) }); }
  }
  console.log(`sweep: ${values.length} value(s), ${failed.length} failed`);
  if (failed.length) {
    const show = (v) => { const s = typeof v === 'string' ? JSON.stringify(v) : String(v); return s.length > 60 ? `${s.slice(0, 60)}… (${s.length} chars)` : s; };
    throw new QAAssertion(`${failed.length} of ${values.length} values fail: ` + failed.slice(0, 10).map((f) => `${show(f.value)} (${f.why})`).join('; '));
  }
}

// ── browser ───────────────────────────────────────────────────────────────────────────────────
async function playwright() {
  if (!process.env.PLAYWRIGHT_MODULE) throw new Error('no shared browser on this host (PLAYWRIGHT_MODULE is not set)');
  return import(pathToFileURL(path.join(process.env.PLAYWRIGHT_MODULE, 'index.mjs')).href);
}

// A page on the harness's shared browser, opened at `app.url + path`. Console errors, uncaught page errors
// and failed requests are collected: `page.qaErrors()`.
export async function withPage(app, body, { viewport, context: contextOptions, setup, path: at = '/' } = {}) {
  const { chromium } = await playwright();
  const browser = await chromium.connect(process.env.PLAYWRIGHT_WS_ENDPOINT);
  let page;
  try {
    const context = await browser.newContext({ deviceScaleFactor: 1, reducedMotion: 'reduce', ignoreHTTPSErrors: Boolean(app.selfSigned), ...(contextOptions || {}), ...(viewport ? { viewport } : {}) });
    page = await context.newPage();
    const errors = [];
    page.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text()}`); });
    page.on('pageerror', (e) => errors.push(`uncaught: ${e.message}`));
    // A request the page itself cancelled (an AbortController, a navigation, a newer fetch replacing an older one)
    // ends net::ERR_ABORTED: that is the page's own choice, not a failure. Counted as an error, it failed a correct
    // page whose list restarts its paging when a note is deleted, and a fix run went round three times on it
    // (runs R285, R275).
    page.on('requestfailed', (r) => { const why = r.failure()?.errorText || '';
      if (!/ERR_ABORTED|NS_BINDING_ABORTED/.test(why)) errors.push(`request failed: ${r.method()} ${r.url()} (${why})`); });
    page.on('response', (r) => { if (r.status() >= 500) errors.push(`HTTP ${r.status()}: ${r.request().method()} ${r.url()}`); });
    page.qaErrors = () => errors.slice();
    if (setup) await setup({ page, context });
    if (app?.url) await page.goto(app.url + at);
    const result = await body({ page, context, browser });
    if (errors.length) signal({ kind: 'page', notes: [`${errors.length} error(s) in the page, e.g. "${errors[0].slice(0, 200)}"`] });
    return result;
  } catch (error) {
    const visiblePage = page?.context().pages().filter(tab => !tab.isClosed()).at(-1);
    if (visiblePage) {
      try { await visiblePage.screenshot({ path: evidence('browser-failure.png'), animations: 'disabled' }); }
      catch (captureError) { console.error(`Could not capture failure screenshot: ${captureError.message}`); }
    }
    throw error;
  } finally {
    await browser.close().catch(() => {});
  }
}

// axe on the page as it is now: the WCAG A and AA rules it breaks, each with the elements that break it.
export async function a11y(page, { tags = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] } = {}) {
  const axe = await mod('axe-core');
  await page.evaluate(axe.source);
  const result = await page.evaluate(async (values) => window.axe.run(document, { runOnly: { type: 'tag', values } }), tags);
  return result.violations.map((v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.map((n) => n.target.join(' ')) }));
}

const STILL = '*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important;scroll-behavior:auto!important}';

// A screenshot compared with the committed baseline (`.cc/qa/baselines/visual/`). With no baseline, or when
// the run accepts the current look ($QA_BASELINES=update), the capture is recorded as the new one. Returns
// `{ baseline: 'recorded' | 'compared' | 'no comparison', changed, diffPixels }`.
export async function snapshot(page, name, { mask = [], fullPage = false, maxDiffPixels = 0 } = {}) {
  await page.addStyleTag({ content: STILL }).catch(() => {});
  await page.evaluate(() => document.fonts?.ready).catch(() => {});
  const shoot = () => page.screenshot({ fullPage, animations: 'disabled', caret: 'hide', mask: mask.map((m) => (typeof m === 'string' ? page.locator(m) : m)) });
  comparisons++;
  let shot = await shoot();
  for (let i = 1; i <= 5; i += 1) {   // two captures in a row that agree: the page has stopped moving
    const again = await shoot();
    if (Buffer.compare(shot, again) === 0) break;
    console.log(`snapshot ${name}: the page is still changing, capture ${i + 1} of 6`);
    shot = again;
  }
  const size = page.viewportSize() || { width: 0, height: 0 };
  const file = `${name.replace(/[^A-Za-z0-9_.-]+/g, '-')}-${size.width}x${size.height}.png`;
  const baselineDir = path.join(RUN_DIR, '.cc', 'qa', 'baselines', 'visual');
  const recordDir = path.join(RUN_DIR, '.cc', 'qa', 'baselines-new', 'visual');
  const meta = { platform: process.platform, browser: page.context().browser()?.version() || '' };
  const kept = readJson(path.join(baselineDir, 'meta.json'), null);
  const record = (why) => {
    fs.mkdirSync(recordDir, { recursive: true });
    fs.writeFileSync(path.join(recordDir, file), shot);
    fs.writeFileSync(path.join(recordDir, 'meta.json'), JSON.stringify(meta));
    console.log(`snapshot ${name}: baseline recorded (${why})`);
  };
  const baselineFile = path.join(baselineDir, file);
  if (!fs.existsSync(baselineFile)) { record('there was none'); return { baseline: 'recorded', changed: false, diffPixels: 0 }; }
  if (process.env.QA_BASELINES === 'update') { record('the run accepts the current look'); return { baseline: 'recorded', changed: false, diffPixels: 0 }; }
  if (kept && (kept.platform !== meta.platform || kept.browser !== meta.browser)) {
    record(`the baseline is from ${kept.platform} ${kept.browser}, this is ${meta.platform} ${meta.browser}`);
    return { baseline: 'no comparison', changed: false, diffPixels: 0 };
  }
  const { PNG } = await mod('pngjs');
  const pixelmatch = await mod('pixelmatch');
  const a = PNG.sync.read(fs.readFileSync(baselineFile)), b = PNG.sync.read(shot);
  if (a.width !== b.width || a.height !== b.height) {
    fs.writeFileSync(evidence(`${file}.actual.png`), shot);
    return { baseline: 'compared', changed: true, diffPixels: Math.abs(a.width * a.height - b.width * b.height), why: `size ${b.width}x${b.height}, baseline ${a.width}x${a.height}` };
  }
  const diff = new PNG({ width: a.width, height: a.height });
  const diffPixels = pixelmatch(a.data, b.data, diff.data, a.width, a.height, { threshold: 0.1 });
  const changed = diffPixels > maxDiffPixels;
  if (changed) {
    fs.writeFileSync(evidence(`${file}.actual.png`), shot);
    fs.writeFileSync(evidence(`${file}.diff.png`), PNG.sync.write(diff));
    fs.copyFileSync(baselineFile, evidence(`${file}.baseline.png`));
  }
  console.log(`snapshot ${name}: ${diffPixels} pixel(s) differ from the baseline`);
  return { baseline: 'compared', changed, diffPixels };
}

// What a hurried or unlucky person does to a page.
export async function rapidClick(locator, times = 10) {
  await Promise.all(Array.from({ length: times }, () => locator.click({ noWaitAfter: true, force: true }).catch(() => {})));
}
export async function backForward(page, times = 3) {
  for (let i = 0; i < times; i += 1) { await page.goBack().catch(() => {}); await page.goForward().catch(() => {}); }
}
export async function reloadDuring(page, action) {
  const started = action().catch(() => {});
  await page.reload();
  await started;
}
export async function offline(context, body) {
  await context.setOffline(true);
  try { return await body(); } finally { await context.setOffline(false); }
}
export async function slow(page, { latencyMs = 400, downKbps = 400, upKbps = 400 } = {}, body) {
  const cdp = await page.context().newCDPSession(page);
  const set = (latency, down, up) => cdp.send('Network.emulateNetworkConditions', { offline: false, latency, downloadThroughput: down, uploadThroughput: up });
  await set(latencyMs, (downKbps * 1024) / 8, (upKbps * 1024) / 8);
  try { return await body(); } finally { await set(0, -1, -1); }
}
export async function twoTabs(context, url, body) {
  const [first, second] = [await context.newPage(), await context.newPage()];
  await Promise.all([first.goto(url), second.goto(url)]);
  return body(first, second);
}
export async function keyboardOnly(page, keys) {
  for (const key of keys) await page.keyboard.press(key);
  return page.evaluate(() => ({ tag: document.activeElement?.tagName, label: document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent?.trim().slice(0, 60) }));
}

// ── load and soak ─────────────────────────────────────────────────────────────────────────────
// Load one address for $QA_SECONDS (30 when a tester tries it; the planned time when the harness measures)
// and return `{ tool, rps, p50, p95, p99, errorRate }`. The harness decides from its own runs whether the
// numbers are a finding; the numbers are written to $QA_PERF for it.
export async function load({ url, method = 'GET', body, headers = {}, connections = 10, seconds = SECONDS } = {}) {
  let numbers;
  if (process.env.QA_K6) numbers = k6Load({ url, method, body, headers, connections, seconds });
  else {
    const autocannon = await mod('autocannon');
    const r = await autocannon({ url, method, body, headers, connections, duration: seconds });
    const total = r.requests.total || 0;
    const bad = (r.errors || 0) + (r.timeouts || 0) + (r.non2xx || 0);
    // autocannon reports the 97.5th percentile, not the 95th: it is given as p95, the stricter number.
    numbers = { tool: 'autocannon', rps: r.requests.average, p50: r.latency.p50, p95: r.latency.p97_5, p99: r.latency.p99, errorRate: total ? bad / total : 0 };
  }
  if (numbers.rps > 0) comparisons++;
  numbers = { ...numbers, seconds, connections };
  console.log(`load: ${JSON.stringify(numbers)}`);
  if (process.env.QA_PERF) fs.writeFileSync(process.env.QA_PERF, JSON.stringify(numbers));
  return numbers;
}

function k6Load({ url, method, body, headers, connections, seconds }) {
  const dir = path.join(RUN_DIR, '.cc-cache');
  fs.mkdirSync(dir, { recursive: true });
  const script = path.join(dir, 'qa-load.k6.js'), summary = path.join(dir, 'qa-load.k6.json');
  fs.writeFileSync(script, `import http from 'k6/http';
export const options = { vus: ${connections}, duration: '${seconds}s', summaryTrendStats: ['med', 'p(95)', 'p(99)'] };
export default function () { http.request(${JSON.stringify(method)}, ${JSON.stringify(url)}, ${JSON.stringify(body ?? null)}, { headers: ${JSON.stringify(headers)} }); }
`);
  const r = spawnSync(process.env.QA_K6, ['run', '--quiet', '--summary-export', summary, script], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] });
  const out = readJson(summary, null);
  if (!out) throw new Error(`k6 did not report (exit ${r.status}): ${String(r.stderr || '').slice(-400)}`);
  const m = out.metrics || {};
  const d = m.http_req_duration || {};
  return { tool: 'k6', rps: m.http_reqs?.rate ?? 0, p50: d.med ?? 0, p95: d['p(95)'] ?? 0, p99: d['p(99)'] ?? 0, errorRate: m.http_req_failed?.value ?? 0 };
}

// Run `work(i)` over and over for $QA_SECONDS and sample the app's memory and open files. Returns the samples
// and the growth from the first tenth of the run to the last: a leak is growth that does not level off.
export async function soak(app, work, { seconds = SECONDS, everyMs = 1000 } = {}) {
  const samples = [];
  const until = Date.now() + seconds * 1000;
  let i = 0, nextSample = 0, nextPrint = 0;
  while (Date.now() < until) {
    await work(i);
    i += 1;
    if (Date.now() >= nextSample) { samples.push({ at: Date.now(), iterations: i, ...app.resources() }); nextSample = Date.now() + everyMs; }
    if (Date.now() >= nextPrint) { console.log(`soak: ${i} iteration(s), ${JSON.stringify(samples[samples.length - 1])}`); nextPrint = Date.now() + 10000; }
  }
  samples.push({ at: Date.now(), iterations: i, ...app.resources() });
  const part = Math.max(Math.floor(samples.length / 10), 1);
  const mean = (rows, key) => rows.reduce((n, r) => n + r[key], 0) / rows.length;
  const head = samples.slice(0, part), tail = samples.slice(-part);
  const growth = { iterations: i, fds: Math.round(mean(tail, 'fds') - mean(head, 'fds')), rssKb: Math.round(mean(tail, 'rssKb') - mean(head, 'rssKb')),
    fdsPerThousand: i ? Math.round(((mean(tail, 'fds') - mean(head, 'fds')) / i) * 1000 * 100) / 100 : 0 };
  console.log(`soak: ${JSON.stringify(growth)}`);
  if (process.env.QA_PERF && !fs.existsSync(process.env.QA_PERF)) fs.writeFileSync(process.env.QA_PERF, JSON.stringify({ tool: 'soak', seconds, ...growth }));
  return { samples, growth };
}
