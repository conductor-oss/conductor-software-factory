// Exercise a live console with history. Intercept form submissions before any new work is started.
import {createRequire} from 'node:module';
import assert from 'node:assert/strict';

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const base = new URL(process.env.CSF_CONSOLE_URL || 'http://localhost:8750');
assert.ok(['localhost','127.0.0.1','[::1]'].includes(base.hostname));
const browser = await chromium.launch({channel:process.env.CHROME_CHANNEL || undefined});
try {
  const page = await browser.newPage({viewport:{width:1300,height:850}});
  const errors = [], launches = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/api/launch', async route => {
    launches.push(route.request().postDataJSON());
    await route.fulfill({status:400,json:{error:'Submission intercepted by browser evaluation'}});
  });
  await page.goto(base.href);
  await page.waitForFunction(()=>!runListMessage && RUNS.length>0);
  const forms = (await (await page.request.get(new URL('/api/launchers',base).href)).json()).launchers;
  assert.deepEqual(forms.filter(f=>f.workflow.startsWith('swarm')).map(f=>f.workflow),['swarm_coder']);
  assert.ok(forms.every(f=>!f.fields.some(field=>field.name==='buildV2')));
  await page.click('#newRun');
  await page.waitForSelector('#launchDlg[open]');
  assert.equal(await page.evaluate(()=>LAUNCH_PICK),'swarm_coder');
  await page.keyboard.press('Escape');
  await page.click('#filterAll');
  const repo = page.getByRole('combobox',{name:'Filter by repository location'});
  const menu = page.getByRole('listbox',{name:'Repositories'});
  const choices = menu.getByRole('option');
  const locations = ()=>choices.evaluateAll(options=>options.map(o=>o.dataset.path));
  const activePath = ()=>menu.locator('.highlight').getAttribute('data-path');
  const selected = async path=>{
    assert.equal(await repo.getAttribute('aria-expanded'),'false');
    const name = path.split('/').filter(Boolean).pop() || '';
    assert.equal(await repo.inputValue(),name===path ? path : name+' — '+path);
    if(path) assert.equal(await repo.getAttribute('title'),path);
  };
  const first = new Map();
  for(const area of ['build','qa','product','review','chore']){
    await page.click('button[data-area="'+area+'"]');
    await page.waitForFunction(area=>AREA===area && !runListMessage && RUNS.length>0,area);
    await repo.click();
    const options = (await locations()).filter(Boolean);
    assert.ok(options.length,area+' needs at least one repository in the evaluation history');
    assert.equal(new Set(options).size,options.length);
    const recent = await page.evaluate(()=>RUNS.map(r=>r.repository));
    const path = options.find(p=>!recent.includes(p)) || recent.find(Boolean);
    first.set(area,path);
    const name = path.split('/').filter(Boolean).pop();
    const part = name.slice(Math.floor(name.length/3)).toUpperCase();
    await repo.fill(part);
    const matches = options.filter(p=>p.toLowerCase().includes(part.toLowerCase()));
    assert.deepEqual(await locations(),matches);
    assert.equal(await activePath(),matches[0]);
    await page.evaluate(()=>loadRuns());
    assert.equal(await repo.inputValue(),part);
    assert.deepEqual(await locations(),matches);
    assert.equal(await page.evaluate(()=>repoByArea.get(AREA)||''),'');
    if(area==='qa' || area==='review'){
      await choices.nth(matches.indexOf(path)).click();
    }else{
      for(let n=0;n<matches.indexOf(path);n++) await repo.press('ArrowDown');
      assert.equal(await activePath(),path);
      await repo.press('Enter');
    }
    await page.waitForFunction(p=>RUNS.length && RUNS.every(r=>r.repository===p),path);
    const ids = await page.evaluate(()=>RUNS.map(r=>r.id));
    const rows = page.locator('#runlist .runrow');
    await rows.first().waitFor();
    const shown = await rows.evaluateAll(links=>links.map(a=>a.hash.split('/').pop()));
    assert.ok(shown.every(id=>ids.includes(id)));
    if(area==='review') assert.ok(!path.includes('#'));
    await page.fill('#search',shown[0]);
    assert.equal(await rows.count(),1);
    await page.fill('#search','');
    await page.click('button[data-filter="active"]');
    await page.click('#filterAll');
    await page.evaluate(()=>loadRuns());
    await selected(path);
    assert.equal(await rows.count(),shown.length);
    await repo.click();
    await repo.fill('this-repository-does-not-exist-1234567890');
    await repo.press('Enter');
    assert.equal(await menu.getByRole('status').innerText(),'No matching repositories');
    await repo.press('Escape');
    await selected(path);
    await repo.click();
    await repo.fill(path.toUpperCase());
    assert.ok((await locations()).includes(path));
    await repo.press('Tab');
    await selected(path);
    assert.equal(await rows.count(),shown.length);
    console.log(area,options.length,'repositories,',shown.length,'visible, beyond first page:',!recent.includes(path));
  }
  await page.click('button[data-area="build"]');
  await page.waitForFunction(()=>AREA==='build' && RUNS.length>0);
  await selected(first.get('build'));
  await repo.click();
  await repo.press('ArrowDown');
  const highlighted=await activePath();
  assert.ok(highlighted);
  await page.evaluate(()=>loadRuns());
  assert.equal(await activePath(),highlighted);
  await repo.press('ArrowUp');
  assert.equal(await activePath(),'');
  await menu.getByRole('option',{name:'All repositories',exact:true}).click();
  await selected('');
  await page.waitForFunction(()=>new Set(RUNS.map(r=>r.repository)).size>1);
  console.log('Type-ahead, mouse and keyboard selection, no match, Escape, Tab, refresh, section switching and reset passed');
  const mobile = await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
  try {
    await mobile.goto(base.href);
    await mobile.waitForFunction(()=>!runListMessage && RUNS.length>0);
    await mobile.tap('#navToggle');
    const field=mobile.locator('#repositoryFilter');
    await field.tap();
    const options=mobile.locator('#repositoryList [role=option]');
    const paths=await options.evaluateAll(os=>os.map(o=>o.dataset.path).filter(Boolean));
    const name=p=>p.split('/').filter(Boolean).pop();
    const path=paths.find(p=>paths.some(q=>q!==p && name(q)===name(p))) || paths[0];
    await field.pressSequentially(name(path));
    const index=await options.evaluateAll((os,p)=>os.findIndex(o=>o.dataset.path===p),path);
    assert.ok(index>=0);
    assert.ok(await mobile.locator('#repositoryList').evaluate(list=>list.clientWidth===list.scrollWidth));
    assert.ok((await options.nth(index).textContent()).includes(path));
    await options.nth(index).tap();
    await mobile.waitForFunction(p=>RUNS.length && RUNS.every(r=>r.repository===p),path);
    assert.equal(await field.getAttribute('title'),path);
    await field.tap();
    await options.first().tap();
    await mobile.waitForFunction(()=>new Set(RUNS.map(r=>r.repository)).size>1);
    console.log('Touch selection and reset passed, locations sharing selected name:',paths.filter(p=>name(p)===name(path)).length);
  }finally{await mobile.close();}
  for(const id of process.argv.slice(2)){
    await page.goto(new URL('/#/run/'+id,base).href);
    await page.waitForFunction(id=>VIEW?.run?.id===id,id);
    await page.evaluate(()=>editAndRun());
    await page.waitForSelector('#launchDlg[open]');
    const before=launches.length;
    await page.click('#launchGo');
    await page.waitForFunction(()=>document.querySelector('#launchErr')?.textContent.includes('intercepted'));
    assert.equal(launches.length,before+1);
    assert.equal(launches.at(-1).workflow,'swarm_coder');
    assert.ok(!('buildV2' in launches.at(-1).values));
    console.log('Edit and run again',id,'→',launches.at(-1).workflow);
    await page.keyboard.press('Escape');
  }
  assert.deepEqual(errors,[]);
}finally{await browser.close();}
