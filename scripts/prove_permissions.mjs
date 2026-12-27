// Run from the checkout root. The real console and worker code share a disposable
// SQLite board. This never starts workers, installs tools, or writes operator rules.
import {createRequire} from 'node:module';
import {spawn, execFileSync} from 'node:child_process';
import {once} from 'node:events';
import {mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {resolve} from 'node:path';
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const home = mkdtempSync(resolve(tmpdir(), 'csf-permissions-'));
const env = {PATH:process.env.PATH, HOME:home, CSF_HOME:home, PYTHONPATH:resolve('workers'), FACTORY_STORAGE:'sqlite',
  CONDUCTOR_SERVER_URL:'http://127.0.0.1:1/api', PYTHONDONTWRITEBYTECODE:'1'};
const python = process.env.PYTHON || 'workers/.venv/bin/python';
const evaluate = (src,...args) => execFileSync(python,['-c',src,...args],{env, encoding:'utf8'}).trim();
const server = spawn(python,['-u','-c',`
from console import app
with app.ThreadingHTTPServer(("127.0.0.1",0),app.make_handler()) as http:
    print(http.server_port)
    http.serve_forever()
`],{env,stdio:['ignore','pipe','inherit']});
const id = randomUUID();
let browser;
try {
  const port = await Promise.race([once(server.stdout,'data').then(([s])=>Number(s)),once(server,'exit').then(()=>{throw Error('Console exited');})]);
  const base='http://127.0.0.1:'+port;
  browser=await chromium.launch({channel:process.env.CHROME_CHANNEL||undefined});
  const page=await browser.newPage({viewport:{width:1300,height:850}});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(8000);
  await page.goto(base);
  await page.locator('#permissionsLink').click();
  await page.locator('#permissionList li').first().waitFor();
  assert.deepEqual(await page.locator('.me > a').allTextContents(),['Learnings','Settings','Permissions']);
  const search=page.locator('#permissionSearch'), list=page.locator('#permissionList');
  for(const [value,label] of [['deny','Not granted'],['grant','Granted'],['ask','Ask each time']]){
    await page.selectOption('#permissionStatus',value);
    assert.equal(await list.locator('.chip').first().textContent(),label);
  }
  await page.selectOption('#permissionStatus','');
  async function change(kind,target,decision,add=false){
    if(add){
      await page.click('#newPermission');
      await page.selectOption('#ruleKind',kind);
      await page.fill('#ruleTarget',target);
    }else{
      await search.fill(target);
      await page.getByRole('button',{name:'Edit '+target,exact:true}).click();
    }
    await page.selectOption('#ruleDecision',decision);
    const done=page.waitForResponse(r=>r.url().endsWith('/api/permissions/catalog'));
    await page.click('#ruleEditor [type=submit]');
    assert.ok((await done).ok());
    await page.locator('#ruleEditor').waitFor({state:'hidden'});
  }
  const host='packages.example.org';
  await change('network',host,'grant',true);
  await page.reload();
  await search.fill(host);
  await list.locator('.grant').waitFor();
  const submit=(target,kind='network',run=randomUUID())=>evaluate(`
from common import permissions as p, capabilities
import os,sys
target,kind,run=sys.argv[1:]
work=os.environ["CSF_HOME"]
result=p.submit(run,1,[dict(kind=kind,target=target)],workdir=work,repo_key=work)
print("ask" if result["pending"] else p.decisions(run)[p.request_id(kind,target)]["decision"])
if kind=="network":
    for role in ("swarm_work","qa_plan","product_plan","pr_review","deploy_package","chore"):
        hosts,_=capabilities.session(dict(runId=run,templateKey=role),work)
        assert (target in hosts)==(not result["pending"] and result["decided"][0]["decision"]=="grant")
        assert capabilities.session(dict(runId=run,templateKey=role,allowedDomains=[]),work)[0]==[]
`,target,kind,run);
  assert.equal(submit(host,'network',id),'grant');
  await change('network',host,'deny');
  assert.equal(submit(host),'deny');
  await change('network',host,'ask');
  assert.equal(submit(host),'ask');
  await change('network',host,'reset');
  assert.equal(submit(host),'ask');
  await change('network','github.com','deny');
  assert.equal(submit('github.com'),'deny');
  await change('network','github.com','ask');
  assert.equal(submit('github.com'),'ask');
  await change('network','github.com','reset');
  assert.equal(submit('github.com'),'grant');
  await change('tool','csf-proof-tool','deny',true);
  assert.equal(submit('csf-proof-tool','tool'),'deny');
  await change('write','.claude/settings.json','deny');
  assert.equal(submit('.claude/settings.json','write'),'deny');
  assert.equal(submit('.git/config','write'),'deny');
  assert.equal(submit('../outside','write'),'deny');
  const deniedRun=randomUUID();
  await change('network',host,'deny');
  assert.equal(submit(host,'network',deniedRun),'deny');
  await change('network',host,'grant');
  evaluate(`
from common import capabilities
import os,sys
target,run,original=sys.argv[1:]
assert target not in capabilities.session(dict(runId=run),os.getcwd())[0]
assert target in capabilities.session(dict(runId=original),os.getcwd())[0]
`,host,deniedRun,id);
  const post=async data=>page.request.post(base+'/api/permissions/rule',{headers:{Origin:base},data});
  for(const [kind,target] of [['network','*'],['network','a.b/path'],['write','.git/config'],['tool','bad command'],['budget','any'],['rounds','any'],['deploy','all']]){
    assert.equal((await post({kind,target,decision:'grant'})).status(),400);
  }
  evaluate(`
from common import permissions as p
import subprocess,os,uuid
from pathlib import Path
root=Path(os.environ['CSF_HOME'])/'repo'
subprocess.run(['git','init','-q',str(root)],check=True)
subprocess.run(['git','-C',str(root),'-c','user.name=Proof','-c','user.email=proof@example.org','commit','-qm','Initial','--allow-empty'],check=True)
target='repo.example.org'
for i in range(2):
    run=str(uuid.uuid4())
    tree=root/'.cc-worktrees'/('swarm-'+run)
    subprocess.run(['git','clone','--quiet','--no-local',str(root),str(tree)],check=True)
    res=p.submit(run,1,[dict(kind="network",target=target)],workdir=str(tree),repo_key=str(tree))
    if not i:
        p.decide(run,res['pending'][0]['id'],'grant',scope='repository',by='operator')
    else:
        assert res['decided'][0]['by']=='policy:repository'
assert p.submit(str(uuid.uuid4()),1,[dict(kind="network",target=target)],workdir=str(root.parent),repo_key=str(root.parent))['pending']
`);
  await page.click('#refreshPermissions');
  await page.click('[data-scope=repositories]');
  await list.getByText('repo.example.org').waitFor();
  await page.click('[data-scope=history]');
  await search.fill(id);
  await list.getByText(host).waitFor();
  assert.equal(await list.locator('.chip').textContent(),'Granted');
  // The browser submits only to the disposable board, including during a double click.
  const run=randomUUID();
  await page.route('**/api/run?run='+run,route=>route.fulfill({json:{run:{workflow:'swarm',id:run,title:'Budget check',ceilingUsd:25,status:'RUNNING'},
    canEdit:true,board:{items:[],rollup:{}},snapshot:{spend:{usd:1,ceilingUsd:25}},input:{},live:{steps:[]}}}));
  await page.goto(base+'/#/run/'+run+'/timeline');
  const launch=page.getByRole('button',{name:'Add budget',exact:true});
  await launch.waitFor();
  assert.ok(await launch.evaluate(b=>{b.click(); return document.querySelector('#budgetDlg').open;}));
  await page.click('#budgetCancel');
  await launch.click();
  await page.fill('#addBudgetUsd','12.50');
  const added=page.waitForResponse(r=>r.url()===base+'/api/budget/add');
  await page.locator('#budgetSave').evaluate(b=>{b.click();b.click();});
  assert.ok((await added).ok());
  await page.locator('#budgetDlg').waitFor({state:'hidden'});
  assert.equal(evaluate(`
from common import permissions as p
import sys
print(p.ceiling(sys.argv[1],25))
`,run),'37.5');
  await page.click('#permissionsLink');
  await page.setViewportSize({width:375,height:800});
  await page.click('[data-scope=factory]');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth && document.querySelector('#page').scrollWidth<=innerWidth));
  await page.waitForFunction(()=>document.querySelector('.rail').getBoundingClientRect().right<=1);
  if(process.env.CSF_PROOF_DIR) await page.screenshot({path:resolve(process.env.CSF_PROOF_DIR,'mobile.png')});
  await page.click('#learningsLink');
  await page.locator('#learningQuery').waitFor();
  await page.click('#permissionsLink');
  await page.locator('#permissionList li').first().waitFor();
  await page.setViewportSize({width:1300,height:850});

  // The local console binds HTTP requests to its session operator.
  evaluate(`
from common import factory_people
factory_people.query("UPDATE factory_people SET role_override='USER' WHERE email='operator@localhost'")
`);
  assert.equal((await page.request.get(base+'/api/permissions/catalog')).status(),403);
  assert.equal((await post({kind:'network',target:host,decision:'grant'})).status(),403);
  await page.reload();
  await page.waitForURL('**/#/');
  assert.equal(await page.locator('#permissionsLink').isVisible(),false);
  assert.deepEqual(errors,[]);
  console.log('PASS',id,'browser, console, permission requests, session inputs, repository isolation');
} finally {
  await browser?.close();
  server.kill();
  if(server.exitCode===null && server.signalCode===null) await once(server,'exit');
  rmSync(home,{recursive:true,force:true});
}
