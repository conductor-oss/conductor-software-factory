"""Run the installed build and QA helpers with an isolated browser, board and disposable services."""
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

root = Path(os.environ.get("RUNTIME_SOURCE", Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(root / "workers"))
module = Path(os.environ["PLAYWRIGHT_MODULE"]).resolve()
if not __debug__:
    raise SystemExit("Run without Python optimization")
before = "--baseline" in sys.argv
run = str(uuid.uuid4())
print("Evaluation", run, root, flush=True)
with tempfile.TemporaryDirectory() as folder:
    work = Path(folder).resolve()
    os.chdir(work)
    os.environ.update(CSF_HOME=str(work), FACTORY_STORAGE="sqlite", CONDUCTOR_PLAYWRIGHT_HOME=str(work / "kit"),
                      PLAYWRIGHT_MODULE=str(module), QA_RUN_DIR=str(work), QA_TARGET_URL="", QA_SHARED_BY_HARNESS="0")
    from common import browser_service, qa_run, qa_tools
    (work / "kit").mkdir()
    assert browser_service._install_scenario() and qa_tools.install_kit()
    service = work / qa_run.SERVICES_REL
    service.mkdir(parents=True)
    for directory in (work, service):
        (directory / "serve.mjs").write_text("""
import http from 'node:http';
setTimeout(() => http.createServer((req,res) => res.end('<button>Employees</button>'))
  .listen(+process.env.PORT, '127.0.0.1'), 750);
""")
        (directory / "start.sh").write_text("""#!/bin/sh
case "$1" in
  daemon) node serve.mjs & exit 0 ;;
  detached) exec node detach.mjs ;;
  foreground) exec node serve.mjs ;;
  crash) exit 17 ;;
  signal) kill -TERM $$ ;;
esac
""")
        (directory / "start.sh").chmod(0o755)
    (service / "detach.mjs").write_text("""
import {spawn} from 'node:child_process';
import {writeFileSync} from 'node:fs';
const child = spawn(process.execPath, ['serve.mjs'], {detached:true, stdio:'ignore'});
writeFileSync('service.pid', String(child.pid));
child.unref();
""")
    (work / "exercise.mjs").write_text("""
import assert from 'node:assert/strict';
const [mode, launch] = process.argv.slice(2);
const options = {ports:['PORT'], url:'http://127.0.0.1:{PORT}/'};
if (mode === 'qa') {
  const {withApp} = await import('./kit/qa_kit.mjs');
  await withApp(async app => {
    assert.match(await (await fetch(app.url)).text(), /Employees/);
    console.log('verified response');
  }, {...options, start:'./start.sh '+launch});
} else {
  const {chromium} = await import(process.env.PLAYWRIGHT_MODULE+'/index.mjs');
  const server = await chromium.launchServer({headless:true});
  try {
    process.env.PLAYWRIGHT_WS_ENDPOINT = server.wsEndpoint();
    const {scenario} = await import('./kit/scenario.mjs');
    await scenario(async ({page}) => {
      assert.equal(await page.getByRole('button').innerText(), 'Employees');
      console.log('verified response');
    }, {...options, start:['./start.sh', launch]});
  } finally { await server.close(); }
}
""")
    for launch in ("daemon", "foreground", "crash", "signal"):
        if before and launch == "signal":
            continue
        expect = launch == "foreground" or (launch == "daemon" and not before)
        for mode in ("build", "qa"):
            proc = subprocess.run(["node", "exercise.mjs", mode, launch], capture_output=True, text=True)
            diagnostic = next((line for line in proc.stderr.splitlines() if "app exited" in line), proc.stdout)
            print(mode, launch, proc.returncode, diagnostic.strip()[:185], flush=True)
            assert (proc.returncode == 0) == expect and ("verified response" in proc.stdout) == expect, proc.stderr
            if not expect:
                reason = {"daemon": "code 0", "signal": "SIGTERM", "crash": "code 17"}[launch]
                assert f"app exited ({reason})" in proc.stderr, proc.stderr
        config = {"ports": ["PORT"], "url": "http://127.0.0.1:{PORT}/", "start": "./start.sh " + launch}
        try:
            if launch == "daemon":
                config["start"] = "./start.sh detached"
            url, error = qa_run.shared_app(str(work), config)
            print("shared", config["start"], url or error, flush=True)
            if url:
                assert qa_run.shared_app(str(work), config) == (url, "")
            assert bool(url) == expect and (not url or qa_run._answers(url))
        finally:
            state = work / qa_run.SHARED_FILE
            pidfile = service / "service.pid"
            if pidfile.exists():
                qa_run.stop_group(int(pidfile.read_text()))
                pidfile.unlink()
            if state.exists():
                qa_run.stop_group(json.loads(state.read_text())["group"])
                state.unlink()
                assert not qa_run._answers(url)
