"""The QA kit (common/qa_kit.mjs) on the fixture app (tests/fixtures/qa_app): each planted defect has one
reference test written with the kit. On the seeded form every one of them fails; on the clean form every one
passes. That is what makes the kit's techniques real: a race, a kill after an acknowledged write, a sweep of
sizes, a soak, random sequences against a model, axe, a layout check, a load run.

These run through the real runner against the real shared browser on this host, and skip where it cannot
start (no node/npm)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

import common  # noqa: F401 -- sys.path shim
from common import browser_service, qa_tools

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "qa_app")
sys.path.insert(0, FIXTURE)
import make  # noqa: E402

RUNNER = os.path.join(os.path.dirname(qa_tools.__file__), "qa_run.py")
REFERENCE = sorted(n[:-4] for n in os.listdir(os.path.join(FIXTURE, "reference")) if n.endswith(".mjs") and not n.startswith("_"))
APP = {"kind": "web", "prepare": [], "start": "node server.js", "stop": "", "url": "http://127.0.0.1:{PORT}/health",
       "ports": ["PORT"], "coverage": "node", "targetUrl": ""}


@pytest.fixture(scope="module")
def kit_env():
    env = browser_service.ensure()
    if not env or not shutil.which("node"):
        pytest.skip("no browser service on this host")
    blocked = qa_tools.ensure(["functional", "browser", "visual", "a11y", "chaos", "performance"])["blocked"]
    if blocked:
        pytest.skip(f"the QA tools could not be installed: {blocked}")
    return {**os.environ, **env, **qa_tools.env()}


def _tree(root, form: str) -> str:
    work = str(root / form)
    make.write(os.path.join(work, ".cc-cache", "qa-base"), form)
    shutil.copytree(os.path.join(FIXTURE, "reference"), os.path.join(work, ".cc", "qa", "tests", "ref"))
    with open(os.path.join(work, ".cc", "qa", "app.json"), "w") as fh:
        json.dump(APP, fh)
    return work


def _run(work: str, name: str, env: dict) -> tuple[int, str]:
    r = subprocess.run([sys.executable, RUNNER, "--label", name, "--seconds", "3", "--", "node", f".cc/qa/tests/ref/{name}.mjs"],
                       cwd=work, env={**env, "QA_ROOT": work}, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return r.returncode, (r.stdout + r.stderr)[-600:]


LOUD = ("slow-list", "handle-leak")  # they load the machine: run after the others, as the harness runs them


def _both(root, env: dict) -> dict[str, dict[str, tuple[int, str]]]:
    """Every reference test on both forms. Each run has its own copy of the app and its own ports, so they run
    side by side."""
    trees = {form: _tree(root, form) for form in ("clean", "seeded")}
    out: dict[str, dict] = {"clean": {}, "seeded": {}}
    for names in ([n for n in REFERENCE if n not in LOUD], LOUD):
        jobs = [(form, name) for form in trees for name in names]
        with ThreadPoolExecutor(8) as pool:
            for (form, name), result in zip(jobs, pool.map(lambda job: _run(trees[job[0]], job[1], env), jobs)):
                out[form][name] = result
    return out


def test_the_fixture_plants_one_reference_test_per_defect():
    assert set(REFERENCE) == set(make.DEFECTS)
    seeded = make.render(open(os.path.join(FIXTURE, "template", "server.js")).read(), "seeded")
    clean = make.render(open(os.path.join(FIXTURE, "template", "server.js")).read(), "clean")
    assert "//#" not in seeded + clean  # nothing in the code under test says which form it is
    for name, (_requirement, _technique, planted) in make.DEFECTS.items():
        assert planted in seeded and planted not in clean, name


def test_every_planted_defect_is_caught_on_the_seeded_app_and_nothing_fails_on_the_clean_one(kit_env, tmp_path):
    both = _both(tmp_path, kit_env)
    clean, seeded = both["clean"], both["seeded"]
    assert {n: code for n, (code, _out) in clean.items()} == {n: 0 for n in REFERENCE}, clean
    assert all(code != 0 for code, _out in seeded.values()), {n: out for n, (code, out) in seeded.items() if code == 0}
    said = {n: out for n, (_code, out) in seeded.items()}
    # Each says what broke, in the words a report can carry.
    assert "did not get exactly one success in 20 of 20 rounds" in said["lost-update"]
    assert "acknowledged writes are lost or changed" in said["acknowledged-write-lost"]
    assert "4096 (a 4096-byte body answered 400)" in said["one-size-fails"]
    assert "open files grew by" in said["handle-leak"]
    assert "create,archive(0),rename(0)" in said["archived-reappears"].replace(" ", "")  # shrunk to the three steps
    assert "color-contrast" in said["low-contrast"] and "scrolls sideways" in said["header-clipped"]
    assert "not under 200 ms" in said["slow-list"] and "answered 204, not 404" in said["delete-missing-204"]


def test_a_browser_failure_leaves_its_viewport_but_a_pass_does_not(kit_env, tmp_path):
    for form in ('seeded', 'clean'):
        work = _tree(tmp_path, form)
        status, output = _run(work, 'header-clipped', kit_env)
        image = tmp_path / form / '.cc-cache/qa-out/header-clipped/evidence/browser-failure.png'
        if form == 'seeded':
            assert status != 0 and 'scrolls sideways' in output
            assert image.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        else:
            assert status == 0 and not image.exists(), output


def test_both_forms_keep_the_rest_of_the_readme(kit_env, tmp_path):
    """The first QA run on the fixture found defects nobody planted, in both forms (a null body answered 500,
    `__proto__` was a note, PUT stored any title, an oversize body got a reset instead of 413). They are fixed,
    so what a QA run finds on the seeded form is what was planted, and the clean form is clean."""
    for form in ("clean", "seeded"):
        code, out = _run(_tree(tmp_path, form), "_clean-contract", kit_env)
        assert code == 0, f"{form}: {out}"


def test_what_assertions_do_not_look_at_reaches_the_lead_as_signals(kit_env, tmp_path):
    work = _tree(tmp_path, "seeded")
    _run(work, "handle-leak", kit_env)
    lines = [json.loads(line) for line in open(os.path.join(work, ".cc-cache", "qa-out", "handle-leak", "signals.jsonl"))]
    assert any("open files grew from" in note for s in lines for note in s.get("notes", []))


def test_a_fault_can_only_hit_what_the_test_itself_started(kit_env, tmp_path):
    work = _tree(tmp_path, "clean")
    script = os.path.join(work, ".cc", "qa", "tests", "ref", "safety.mjs")
    with open(script, "w") as fh:
        fh.write("""const qa = await import(process.env.QA_KIT);
await qa.main(async () => {
  let refused = '';
  try { await qa.faultProxy(443, { host: 'example.com' }); } catch (e) { refused = e.message; }
  qa.assert(refused.includes('only to this machine'), `a proxy to another host was not refused: ${refused}`);
});
""")
    assert _run(work, "safety", kit_env)[0] == 0
    # Against a deployed target there is no app to break: every fault function refuses.
    with open(script, "w") as fh:
        fh.write("""const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp(async (app) => {
  const refused = [];
  for (const fault of ['kill', 'stop', 'restart', 'proxy']) { try { await app[fault](); } catch (e) { refused.push(e.message); } }
  qa.assert(refused.length === 4 && refused.every((m) => m.includes('did not start')), `faults ran against a target: ${refused}`);
  qa.assert(app.url === 'https://staging.example.com', app.url);
}));
""")
    with open(os.path.join(work, ".cc", "qa", "app.json"), "w") as fh:
        json.dump({**APP, "targetUrl": "https://staging.example.com/"}, fh)
    assert _run(work, "safety", kit_env) == (0, "")


def test_a_screenshot_is_compared_with_its_baseline_and_a_changed_page_is_seen(kit_env, tmp_path):
    """The compare itself, not only the recording of a first baseline: on this Node the image-compare module
    loads as a namespace, and calling it failed with "pixelmatch is not a function" the first time any run had a
    baseline to compare with (QA run 08c62d40's visual charter)."""
    work = _tree(tmp_path, "clean")
    with open(os.path.join(work, ".cc", "qa", "tests", "ref", "look.mjs"), "w") as fh:
        fh.write("""import fs from 'node:fs';
import path from 'node:path';
const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp((app) => qa.withPage(app, async ({ page }) => {
  const first = await qa.snapshot(page, 'home');
  qa.assert(first.baseline === 'recorded', `first: ${JSON.stringify(first)}`);
  const dir = path.join(process.env.QA_RUN_DIR, '.cc', 'qa');
  fs.cpSync(path.join(dir, 'baselines-new'), path.join(dir, 'baselines'), { recursive: true });  // as if committed
  const same = await qa.snapshot(page, 'home');
  qa.assert(same.baseline === 'compared' && !same.changed, `same page: ${JSON.stringify(same)}`);
  await page.addStyleTag({ content: 'body{background:#c00!important}' });
  const other = await qa.snapshot(page, 'home');
  qa.assert(other.baseline === 'compared' && other.changed && other.diffPixels > 1000, `changed page: ${JSON.stringify(other)}`);
})));
""")
    code, out = _run(work, "look", kit_env)
    assert code == 0, out


def test_a_test_whose_app_does_not_start_says_not_run_with_its_own_exit_code(kit_env, tmp_path):
    work = _tree(tmp_path, "clean")
    with open(os.path.join(work, ".cc", "qa", "app.json"), "w") as fh:
        json.dump({**APP, "start": "node no-such-server.js"}, fh)
    r = subprocess.run([sys.executable, RUNNER, "--", "node", ".cc/qa/tests/ref/_clean-contract.mjs"], cwd=work,
                       env={**kit_env, "QA_ROOT": work}, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert r.returncode == 69 and "NOT RUN: the app did not start, so nothing was tested" in r.stderr, (r.returncode, r.stderr[:400])


def test_the_real_kit_hands_a_shared_test_the_runs_one_instance(kit_env, tmp_path):
    """Two tests of the real fixture app side by side, both `--shared`: one instance, started once, and the kit
    refuses to kill it."""
    import threading
    work = _tree(tmp_path, "clean")
    with open(os.path.join(work, ".cc", "qa", "tests", "ref", "reads.mjs"), "w") as fh:
        fh.write("""const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp(async (app) => {
  const r = await fetch(app.url + '/health');
  qa.assert(r.status === 200, `health answered ${r.status}`);
  let refused = '';
  try { await app.kill(); } catch (e) { refused = e.message; }
  qa.assert(refused.includes('did not start'), `the shared instance could be killed: ${refused}`);
  console.log('instance ' + app.url);
}));
""")
    outs = []
    def one(n):
        outs.append(subprocess.run([sys.executable, RUNNER, "--shared", "--label", f"reads{n}", "--", "node", ".cc/qa/tests/ref/reads.mjs"],
                                   cwd=work, env={**kit_env, "QA_ROOT": work}, capture_output=True, text=True, stdin=subprocess.DEVNULL))
    threads = [threading.Thread(target=one, args=(n,)) for n in range(2)]
    [t.start() for t in threads]; [t.join() for t in threads]
    try:
        assert [o.returncode for o in outs] == [0, 0], [(o.stdout + o.stderr)[-400:] for o in outs]
        urls = {line for o in outs for line in o.stdout.splitlines() if line.startswith("instance ")}
        assert len(urls) == 1, urls
    finally:
        subprocess.run([sys.executable, RUNNER, "--stop-services"], cwd=work, env={**kit_env, "QA_ROOT": work}, capture_output=True)


def test_a_port_placeholder_in_the_start_command_is_the_port_the_kit_chose(tmp_path, kit_env):
    """QA run 6fbbb624: the lead's start command was `vite --port {PORT}`. The kit filled the ready URL's {PORT} and
    not the command's, so the app listened on a port of its own and every suite was reported not run."""
    work = _tree(tmp_path, "clean")
    with open(os.path.join(work, ".cc", "qa", "app.json"), "w") as fh:
        json.dump({**APP, "start": "env PORT={PORT} node server.js"}, fh)     # the port reaches the app only via argv
    test = os.path.join(work, ".cc", "qa", "tests", "ref", "_port.mjs")
    with open(test, "w") as fh:
        fh.write("const qa = await import(process.env.QA_KIT);\nawait qa.main(async () => { await qa.withApp(async (app) => {\n"
                 "  const r = await fetch(app.url + '/health'); if (!r.ok) throw new Error('no answer on ' + app.url);\n}); });\n")
    env = {k: v for k, v in kit_env.items() if k != "PORT"}
    r = subprocess.run([sys.executable, RUNNER, "--label", "port", "--", "node", ".cc/qa/tests/ref/_port.mjs"],
                       cwd=work, env={**env, "QA_ROOT": work}, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, (r.stdout + r.stderr)[-600:]
