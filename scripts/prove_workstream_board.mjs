// Inspect the actual Build v2 run and board together. This uses no model calls or board writes.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';

const [base, run] = process.argv.slice(2);
if (!run) throw Error('Usage: node scripts/prove_workstream_board.mjs CONSOLE_URL RECEIPT_ROLLUP_RUN');
const url = new URL(base);
assert(['localhost', '127.0.0.1', '[::1]'].includes(url.hostname));
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({channel: process.env.CHROME_CHANNEL || undefined});
try {
  const page = await browser.newPage({viewport: {width: 1366, height: 900}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const response = await page.request.get(new URL('/api/board?run=' + encodeURIComponent(run), url).href);
  const board = await response.json();
  const round = board.rounds.at(-1);
  const nodes = round.items;
  const tests = nodes.filter(node => node.testId);
  assert.equal(tests.length, 3);
  assert.equal(board.rollup.total, 3);
  const integration = nodes.find(node => node.id === 'integration');
  const inputs = tests.filter(test => test.owner !== 'integration');
  assert.deepEqual(new Set(inputs.map(node => node.owner)), new Set(['parser', 'totals']));
  assert.deepEqual(new Set(integration.dependsOn), new Set(inputs.map(node => node.id)));
  assert.equal(round.numbers.stages, 4);
  assert.deepEqual(round.waves.map(wave => wave.length), [2, 2, 1, 1]);
  assert.equal(round.running, false);
  await page.goto(new URL('/#/run/' + encodeURIComponent(run) + '/board', url).href);
  const dependencies = page.getByRole('tab', {name:'Dependency graph'});
  await page.locator('.kanban').waitFor();
  assert.equal(await page.locator('.kanban .card').count(), 6);
  assert.equal(await page.locator('.rsvg').count(), 0);
  await dependencies.click();
  await page.locator('.rsvg .test-node').first().waitFor({timeout: 10000});
  assert.equal(await page.locator('.rsvg .node').count(), 6);
  assert.equal(await page.locator('.rsvg .edge.met').count(), 5);
  assert.equal(await page.locator('.kanban').count(), 0);
  if (process.env.BOARD_SCREENSHOT) {
    await page.locator('.rgraph').screenshot({path: process.env.BOARD_SCREENSHOT});
  }
  for (const test of tests) {
    assert.deepEqual(test.dependsOn, [test.owner]);
    const selector = '[data-item="' + test.id + '"]';
    const node = page.locator('.rsvg .test-node' + selector);
    assert.equal(await node.locator('.nid').textContent(), test.owner + ' test');
    assert.match(await node.locator('.nst').textContent(), /Passed/);
    await node.click();
    const drawer = page.locator('#drawer.open');
    assert.equal(await drawer.locator('.test-command').innerText(), board.testDetails[test.id].command);
    assert.equal(await drawer.locator('.steer').count(), 0);
    await drawer.locator('button[data-item]').click();
    assert.equal(await drawer.locator('h2').innerText(), test.owner);
    await drawer.getByRole('button', {name: 'Close'}).click();
    await page.getByRole('tab', {name:/^Board/}).click();
    await page.locator('.kanban .test-card' + selector).click();
    assert.match(await drawer.innerText(), /Exit code 0/);
    await drawer.getByRole('button', {name: 'Close'}).click();
    await dependencies.click();
  }
  assert.deepEqual(errors, []);
  console.log('Verified both producer tests, integration, CLI test, dependency arrows, cards and details', run);
} finally {
  await browser.close();
}
