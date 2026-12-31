// Read the active console's launch forms and saved Product runs without submitting new work.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';

const [base, ...runs] = process.argv.slice(2);
assert(runs.length && ['localhost','127.0.0.1','[::1]'].includes(new URL(base).hostname));
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch();
try {
  const page = await browser.newPage({viewport:{width:1280,height:900}});
  const errors = [];
  page.on('pageerror', e=>errors.push(e.message));
  page.setDefaultTimeout(10000);
  for(const path of ['product/new','product/new?version=2','product']){
    await page.goto(base+'/#/'+path);
    if(path==='product') await page.locator('#newRun').click();
    await page.locator('#launchDlg[open]').waitFor();
    assert.equal(await page.locator('#launchForm h2').innerText(),'New product');
    assert.equal(await page.locator('#f_productV2').count(),0);
    assert.equal(await page.locator('#f_review').count(),1);
    assert.equal(await page.locator('#f_review').isChecked(),false);
    await page.keyboard.press('Escape');
    console.log(path,'opens Product with optional review');
  }
  for(const id of runs){
    const board=await (await page.request.get(base+'/api/board?run='+encodeURIComponent(id))).json();
    assert(board.rounds.length);
    await page.goto(base+'/#/product/run/'+encodeURIComponent(id)+'/graph');
    const graph=page.locator('#page[data-run="'+id+'"] .rgraph');
    await graph.locator('svg').waitFor();
    for(const width of [1280,390,768]){
      await page.setViewportSize({width,height:900});
      for(const round of board.rounds){
        await graph.locator('.rchip').filter({hasText:new RegExp('^Round '+round.round+'( |$)')}).click();
        const selected=await graph.locator('.rchip.on').innerText();
        assert.equal(Number(selected.split(' ')[1]),round.round);
        const ids=await graph.locator('.node').evaluateAll(nodes=>nodes.map(n=>n.dataset.item).sort());
        assert.deepEqual(ids,round.items.map(n=>n.id).sort());
        assert(await graph.evaluate(g=>[g,g.querySelector('.rsvg')].every(e=>e.scrollWidth<=e.clientWidth)));
      }
    }
    await graph.locator('.node').first().click();
    await page.locator('#drawer.open').waitFor();
    await page.locator('#drawer [aria-label=Close]').click();
    await page.getByRole('tab',{name:/^Board/}).click();
    await page.locator('.kanban').waitFor();
    assert.equal(await graph.count(),0);
    console.log(id,board.rounds.length,'rounds, all nodes, narrow and wide layouts, drawer and Board');
  }
  assert.deepEqual(errors,[]);
} finally { await browser.close(); }
