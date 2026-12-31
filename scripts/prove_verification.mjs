// Run with PLAYWRIGHT_MODULE pointing to a Playwright package and Chrome installed.
import { strict as assert } from 'node:assert';
import { execFile } from 'node:child_process';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { randomUUID } from 'node:crypto';

const { chromium } = await import(process.env.PLAYWRIGHT_MODULE + '/index.mjs');
const dir = await mkdtemp(join(tmpdir(), 'csf-journey-'));
const server = await chromium.launchServer({ channel: process.env.CHROME_CHANNEL || 'chrome', port: 0 });
const source = new URL('../workers/common/', import.meta.url);
console.log('Journey evaluation', randomUUID());
try {
  await writeFile(join(dir, 'server.cjs'), `
    require('http').createServer((_, res) => res.end('ready')).listen(Number(process.env.PORT), '127.0.0.1');
  `);
  await writeFile(join(dir, 'client.mjs'), `
    import assert from 'node:assert/strict';
    const url = 'http://127.0.0.1:{PORT}/login';
    const start = ['bash', '-c', process.env.SCRIPT];
    const ports = ['PORT'];
    if (process.env.MODE === 'qa') {
      const { withApp } = await import(process.env.KIT);
      await withApp(async app => assert.equal(await (await fetch(app.url)).text(), 'ready'),
                    { start, url, ports });
    } else {
      const { scenario } = await import(process.env.SCENARIO);
      await scenario(async ({page}) => {
        assert.equal(await page.locator('body').innerText(), 'ready');
        if (process.env.MODE === 'assertion') throw new Error('deliberate assertion');
      }, { start, url, ports });
    }
    console.log('JOURNEY PASSED');
  `);
  const script = 'set -eu; test "${PORT}" = "$PORT"; test "{PORT}" = "$PORT"; exec node server.cjs';
  for (const mode of ['startup', 'browser', 'assertion', 'qa']) {
    const env = { ...process.env, MODE: mode, PLAYWRIGHT_WS_ENDPOINT: server.wsEndpoint(),
      SCENARIO: new URL('browser_scenario.mjs', source).href, KIT: new URL('qa_kit.mjs', source).href,
      SCRIPT: mode === 'startup' ? 'echo deliberate-startup-failure >&2; exit 2' : script };
    const result = await promisify(execFile)(process.execPath, ['client.mjs'], { cwd: dir, env })
      .catch(error => error);
    const failure = mode === 'startup' || mode === 'assertion';
    console.log(mode, result.code || 0, result.stdout.trim(), result.stderr.slice(0, 140));
    assert.equal(Boolean(result.code), failure);
    assert.equal(result.stdout.includes('JOURNEY PASSED'), !failure);
    if (failure) assert.match(result.stderr, /deliberate/);
  }
} finally {
  await server.close();
  await rm(dir, { recursive: true, force: true });
}
