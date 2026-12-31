// Exercise the normal console poll against a real run. Only the browser's copy of the response is varied.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const [base, run] = process.argv.slice(2);
assert(run && ['localhost','127.0.0.1','[::1]'].includes(new URL(base).hostname));
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch();
try {
  const page = await browser.newPage({viewport:{width:1260,height:730}});
  let pass = 0, target, state;
  await page.route('**/api/run?run=*', async route => {
    const source = await route.fetch();
    const data = await source.json();
    if (target) {
      // Background activity can change without affecting the dependency graph.
      data.discussionRevision = ++pass;
      if (state) data.board.runGraph.items.find(node=>node.id===target).state=state;
    }
    await route.fulfill({response:source,json:data});
  });
  await page.goto(base+'/#/run/'+run+'/graph');
  const node = page.locator('.rsvg .node[data-item="@flow/plan"]');
  await node.waitFor();
  target = await node.getAttribute('data-item');
  await page.locator("#runlist .runrow").first().waitFor();
  await node.focus();
  await page.evaluate(() => {
    const graph=document.querySelector('.rgraph');
    window.beforePoll={graph,node:document.activeElement,svg:graph.querySelector('svg'),sidebar:document.querySelector("#runlist .runrow"),
      scroll:document.querySelector('#main').scrollTop};
  });
  async function poll() {
    await page.waitForFunction(()=>!refreshing);
    await page.evaluate(()=>tick());
  }
  async function stable() {
    return page.evaluate(()=>{
      const {graph,node,svg,scroll,sidebar}=window.beforePoll;
      return {graph:graph.isConnected,svg:svg.isConnected,node:node.isConnected,sidebar:sidebar.isConnected,focus:document.activeElement===node,
        scroll:Math.abs(scroll-document.querySelector('#main').scrollTop)<=1};
    });
  }
  await poll();
  assert.deepEqual(await stable(),{graph:true,svg:true,node:true,sidebar:true,focus:true,scroll:true},'An unrelated update disrupted the graph');
  state='blocked';
  await poll();
  assert.equal(await node.getAttribute('data-state'),'blocked','Task changes must reach the existing graph');
  assert.deepEqual(await stable(),{graph:true,svg:true,node:true,sidebar:true,focus:true,scroll:true},'A task transition disrupted the graph');
  await node.press('Enter');
  const close=page.locator('#drawer.open [aria-label="Close"]');
  await close.focus();
  const original=await close.elementHandle();
  state='done';
  await poll();
  assert(await original.evaluate(el=>el.isConnected && el===document.activeElement),'An open drawer lost focus');
  assert.equal(await node.getAttribute('data-state'),'done');
  const nextResponse=page.waitForResponse(r=>r.url().includes('/api/run?run=') && r.ok());
  await nextResponse; // Allow a real, timer-driven refresh while the reader is in the drawer.
  await page.waitForFunction(()=>!refreshing);
  assert(await original.evaluate(el=>el.isConnected && el===document.activeElement));
  assert(pass>=4);
  console.log('PASS',run,'background activity, task transitions, scroll, keyboard focus and open drawer');
} finally {await browser.close();}
