import assert from 'node:assert/strict';
import { mkdir, readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';

const [template, address, output] = process.argv.slice(2);
if (!template || !address || !output) throw new Error('Usage: node scripts/review_scaffold_ui.mjs TEMPLATE DISPOSABLE_LOCAL_URL SCREENSHOT_DIR');
const url = new URL(address);
assert(['localhost', '127.0.0.1', '[::1]'].includes(url.hostname));
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL || undefined });
const capture = async (page, label) => page.screenshot({ path: path.join(output, `${label}.png`), animations: 'disabled' });
async function journal(page) {
  const accessibility = page.locator('flt-semantics-placeholder');
  await accessibility.waitFor({ state: 'attached' });
  await accessibility.evaluate(element => element.click());
  await page.getByRole('button', { name: 'Add observation' }).waitFor();
}

try {
  await mkdir(output, { recursive: true });
  for (const [screen, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    const page = await browser.newPage({ viewport: { width, height }, reducedMotion: 'reduce' });
    await page.goto(url.href);
    if (template === 'mobile-flutter') await journal(page);
    else await page.getByRole('heading', { level: 1 }).waitFor();
    await page.evaluate(() => document.fonts.ready);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Horizontal overflow');
    await capture(page, screen);
    if (screen === 'desktop') { await page.close(); continue; }
    const title = `A line of swallows · ${Date.now()}`;
    const body = `Above the old stone bridge · ${Date.now()}`;
    if (template === 'website-vite') {
      await page.getByRole('link', { name: 'Open the field guide' }).click();
      await page.getByRole('heading', { name: 'The noticing walk' }).waitFor();
      const download = page.waitForEvent('download');
      await page.getByRole('main').getByRole('link', { name: 'Download field card' }).click();
      const card = await download;
      assert.equal(card.suggestedFilename(), 'field-card.txt');
      assert.match(await readFile(await card.path(), 'utf8'), /03 Keep a detail/);
    } else if (template === 'mobile-flutter') {
      await page.getByRole('button', { name: 'Add observation' }).click();
      const field = page.getByRole('textbox');
      await field.click(); await page.keyboard.insertText(title);
      await page.getByRole('button', { name: 'Save observation' }).click();
      await page.getByRole('button', { name: title }).waitFor();
      await page.reload(); await journal(page);
      await page.getByRole('button', { name: title }).click();
      await page.getByRole('heading', { name: 'Observation', exact: true }).waitFor();
      await page.getByLabel(title, { exact: true }).or(page.getByText(title, { exact: true })).first().waitFor();
    } else {
      if (!(await page.getByLabel('Title', { exact: true }).count())) await page.getByRole('link', { name: 'New note', exact: true }).click();
      await page.getByLabel('Title', { exact: true }).fill(title);
      await page.locator('textarea').fill(body);
      await page.getByRole('button', { name: /^(add|save) note$/i }).click();
      await page.getByText(title, { exact: true }).first().waitFor();
      await page.goto(url.href);
      await page.getByText(title, { exact: true }).first().waitFor();
      if (template === 'webapp-react-springboot') assert(!/\bCounting\b/.test(await page.locator('main').innerText()));
      const open = page.getByRole('link', { name: title, exact: true });
      if (await open.count()) await open.click();
      else {
        const disclosure = page.locator('summary').filter({ hasText: title });
        if (await disclosure.count()) await disclosure.click();
      }
      await page.getByText(body, { exact: true }).first().waitFor();
    }
    await capture(page, 'after-action');
    await page.close();
  }
} finally { await browser.close(); }
