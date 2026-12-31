// Inspect the live v2 graph, columns, keyboard navigation and non-editable stage details.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const [base, ...runs] = process.argv.slice(2);
assert(runs.length && ['localhost','127.0.0.1','[::1]'].includes(new URL(base).hostname));
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
// The console and graph can agree with each other and still show the wrong child.
// For a live pass, compare both with independently recorded Conductor task results.
async function verifyPass(page, run, cards) {
  const server = process.env.CONDUCTOR_SERVER_URL;
  if (!server) return;
  async function workflow(id) {
    const response = await page.request.get(server.replace(/\/$/,'') + '/workflow/' + encodeURIComponent(id));
    assert(response.ok(), 'Could not read Conductor execution ' + id);
    return response.json();
  }
  const root = await workflow(run);
  const component = root.tasks.findLast(t => /^graph(?:__\d+)?$/.test(t.referenceTaskName) && t.subWorkflowId);
  if (!component || root.status === 'RUNNING') return; // A running task can change between the two reads.
  const round = component.iteration || 1;
  const graph = await workflow(component.subWorkflowId);
  const latest = (await (await page.request.get(base+'/api/board?run='+run)).json()).runGraph;
  assert.equal(latest.revision, graph.workflowId, 'The board must retain the work graph for this pass');
  const byId = new Map(latest.items.map(card=>[card.id,card]));
  function check(id, state) {
    assert.equal(byId.get(id)?.state,state,id);
    assert.equal(cards[id], {done:'Done',blocked:'Blocked',backlog:'Queued'}[state],id);
  }
  for (const call of graph.tasks.filter(t=>t.taskDefName==='swarm_coder_coding_loop' && t.subWorkflowId)) {
    const owner = await workflow(call.subWorkflowId);
    for (const task of owner.tasks) {
      const input = task.inputData || {};
      if (!input.feedbackItem || task.status!=='COMPLETED') continue;
      if (input.templateKey === 'swarm_coder_item_review') {
        check('@flow/review/'+input.feedbackItem, task.outputData.structured?.accepted===false ? 'blocked':'done');
      } else if (task.taskType==='coding_agent' && task.outputData.status==='success') {
        check(input.feedbackItem,'done');
      }
    }
  }
  const integration = root.tasks.find(t=>/^integration(?:__\d+)?$/.test(t.referenceTaskName)
                                       && (t.iteration || 1)===round && t.subWorkflowId);
  if (integration) {
    const final = await workflow(integration.subWorkflowId);
    for (const task of final.tasks.filter(t=>t.taskType==='check_run')) {
      const owner = task.inputData.group.workstream.id;
      for (const row of task.outputData.results || []) {
        check(`@test/${round}/${encodeURIComponent(owner)}/${encodeURIComponent(row.id)}`,
              row.outcome==='PASS' && row.exitCode===0 ? 'done':'blocked');
      }
    }
  }
}
const browser = await chromium.launch();
try {
  for (const id of runs) {
    const page = await browser.newPage({viewport:{width:1420,height:900}});
    const errors = [];
    page.on('pageerror', e=>{errors.push(e.message); console.error(e.message);});
    await page.goto(base+'/#/run/'+id+'/board');
    const graph = page.locator('.rgraph');
    await page.locator('.kanban').waitFor({timeout:7000});
    assert.equal(await graph.count(),0);
    const columns = await page.locator('.kanban .col h4').evaluateAll(els=>els.map(e=>e.innerText.replace(/\s*\d+$/,'')));
    const cards = await page.locator('.kanban .col').evaluateAll(columns => Object.fromEntries(columns.flatMap(col =>
      [...col.querySelectorAll('.card[data-item]')].map(card =>
        [card.dataset.item, col.querySelector('h4').innerText.replace(/\s*\d+$/,'').trim()]))));
    await verifyPass(page, id, cards);
    const order = ['Queued','Ready','Working','In review','Reopened','Blocked','Waits for budget','Done'];
    assert.deepEqual(columns,order.filter(s=>columns.includes(s)));
    await page.getByRole('tab',{name:'Dependency graph'}).click();
    await graph.waitFor({timeout:7000});
    assert(page.url().endsWith('/graph'));
    assert.equal(await page.locator('.kanban').count(),0);
    await page.reload();
    await graph.locator('svg').waitFor({timeout:7000});
    const board = await (await page.request.get(base+'/api/board?run='+id)).json();
    const ids = board.runGraph.items.map(node=>node.id).sort();
    const edges = await graph.locator('.edge').count();
    for (const width of [1280,768,390,1420]) {
      await page.setViewportSize({width,height:900});
      await page.waitForFunction(()=>{
        const box = document.querySelector('.rgraph');
        return box && Math.abs(Number(box.dataset.width)-box.querySelector('.rsvg').clientWidth)<=1;
      }, null, {timeout:3500});
      const result = await graph.locator('.rsvg').evaluate(box=>{
        const svg=box.querySelector('svg'), rects=[...svg.querySelectorAll('.node rect')].map(r=>r.getBBox());
        const hits=(x,y)=>rects.some(r=>x>r.x+1 && x<r.x+r.width-1 && y>r.y+1 && y<r.y+r.height-1);
        for (const path of svg.querySelectorAll('.edge')){
          const length=path.getTotalLength();
          for(let s=0;s<length;s+=3){
            const p=path.getPointAtLength(s);
            if(hits(p.x,p.y)) throw Error('Edge crosses a card at '+p.x+','+p.y);
          }
        }
        return {ids:[...svg.querySelectorAll('.node')].map(n=>n.dataset.item).sort(),
          count:svg.querySelectorAll('.edge').length,scroll:box.scrollWidth-box.clientWidth,
          width:svg.viewBox.baseVal.width,available:box.clientWidth,
          scaled:Math.abs(svg.getBoundingClientRect().width-svg.viewBox.baseVal.width)>1};
      });
      assert.deepEqual(result.ids,ids);
      assert.equal(result.count,edges);
      assert(!result.scaled && !result.scroll && result.width<=result.available);
      console.log(width+'px',result.width+'px of '+result.available+'px',ids.length,'nodes',edges,'edges');
    }
    const steps = await page.locator('.run-path button').evaluateAll(buttons=>buttons.map(b=>b.dataset.phase));
    assert(steps.includes('Plan') && steps.includes('Delivery'));
    const summary = await graph.evaluate(root=>[...root.querySelectorAll('.run-path button')].map(button=>{
      const phase = button.dataset.phase;
      const nodes = [...root.querySelectorAll('.node')].filter(n=>n.dataset.phase===phase && n.dataset.historical==='false');
      return {phase,state:button.dataset.state,label:button.querySelector('small').innerText,
              states:nodes.map(n=>n.dataset.state),target:nodes.find(n=>n.dataset.item===button.dataset.target)?.dataset.state};
    }));
    for (const {phase,state,label,states,target} of summary) {
      assert(states.length>0 && state===target,phase);
      const done=states.filter(s=>s==='done').length;
      assert.equal(state==='done',done===states.length,phase);
      if(states.includes('in_progress')) assert.equal(state,'in_progress',phase);
      if(states.length>1) assert(label.includes(done+'/'+states.length),phase+' '+label);
    }
    assert.equal(await graph.locator('.node[data-historical=true][data-state=done]').filter({hasText:'Failed'}).count(),0);
    console.log(summary.map(row=>row.phase+' '+row.label).join(' | '));
    const plans = page.locator('.rsvg [data-phase="Plan"]');
    const assessment = board.runGraph.items.find(node=>node.id==='@flow/assess');
    if (assessment) {
      assert.deepEqual(board.runGraph.items.find(node=>node.id==='@flow/plan').dependsOn,[assessment.id]);
      if (['NONE','PRESERVE'].includes(assessment.result)) {
        assert(!board.runGraph.items.some(node=>node.title.includes('specification')));
      }
      await plans.first().focus();
      await page.keyboard.press('Enter');
      assert.equal(await page.locator('#drawer.open h2').innerText(),'Change assessment');
      await page.locator('#drawer [aria-label=Close]').click();
    }
    await plans.filter({hasText:'Architect plan'}).first().focus();
    await page.keyboard.press('Enter');
    assert.equal(await page.locator('#drawer.open h2').innerText(),'Architect plan');
    assert.equal(await page.locator('#drawer .steer').count(),0);
    await page.locator('#drawer [aria-label=Close]').click();
    await graph.screenshot({animations:'disabled',path:'/tmp/csf-graph-'+id+'.png'});
    for (const phase of steps){
      const button=page.locator('.run-path button[data-phase="'+phase+'"]');
      await button.click({timeout:3000});
      assert.equal(await page.evaluate(()=>document.activeElement.dataset.phase),phase);
      assert.equal(await page.evaluate(()=>document.activeElement.dataset.item),await button.getAttribute('data-target'));
    }
    const planCount=await plans.count();
    await page.getByRole('tab',{name:/^Board/}).click();
    assert(page.url().endsWith('/board'));
    await page.locator('.kanban .stage-card').last().click();
    assert.equal(await page.locator('#drawer.open').count(),1);
    assert.deepEqual(errors, []);
    console.log(id,steps,planCount,'planning nodes',edges,'edges');
    await page.close();
  }
} finally { await browser.close(); }
