// Exercise a running local console with a finished build and QA run. No jobs are submitted.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';

const [base, build, qa] = process.argv.slice(2);
if (!qa) throw Error('Usage: node scripts/prove_console_areas.mjs CONSOLE_URL BUILD_ID QA_ID');
const url = new URL(base);
assert(['localhost', '127.0.0.1', '[::1]'].includes(url.hostname));
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({channel: process.env.CHROME_CHANNEL || undefined});
try {
  const page = await browser.newPage({viewport:{width:1366, height:900}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const backend = await page.request.get(new URL('/api/launchers', url).href);
  assert((await backend.json()).launchers.some(item => item.workflow === 'deploy'));
  const areas = ['build', 'qa', 'product', 'chore', 'review'];
  for (const [area, id] of [['build', build], ['qa', qa]]) {
    await page.goto(new URL('/#/' + (area === 'build' ? '' : area + '/') + 'run/' + encodeURIComponent(id), url).href);
    await page.locator('#page[data-run="' + id + '"] .tabs').waitFor();
    assert.deepEqual(await page.locator('[data-area]').evaluateAll(nodes => nodes.map(n => n.dataset.area)), areas);
    assert.equal(await page.getByRole('button', {name:'Deploy', exact:true}).count(), 0);
    assert.equal(await page.locator('a[href^="#/deploy"]').count(), 0);
    console.log(area, id, 'result and history checked');
  }
  for (const area of areas) {
    await page.click('[data-area="' + area + '"]');
    await page.click('#newRun');
    if (area === 'qa') await page.locator('.qaform').waitFor();
    else {
      await page.locator('#launchDlg[open]').waitFor();
      await page.keyboard.press('Escape');
    }
  }
  await page.goto(new URL('/#/settings/skills', url).href);
  await page.locator('#skillScope').waitFor();
  assert.equal(await page.locator('#skillScope option[value=deploy]').count(), 0);
  await page.goto(new URL('/#/settings/templates/deploy_package', url).href);
  await page.locator('#choosePrompt').waitFor({state:'attached'});
  assert.equal(await page.locator('#choosePrompt option[value=deploy_package]').count(), 0);
  await page.goto(new URL('/#/deploy/run/' + encodeURIComponent(build), url).href);
  await page.waitForURL('**/#/');
  assert.deepEqual(errors, []);
  console.log('Five launch forms, settings, legacy route and backend launcher checked');
} finally {
  await browser.close();
}
