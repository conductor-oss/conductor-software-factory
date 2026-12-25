"""The launch contract (docs/APP_LAUNCH.md, common/app_launch.py): what the bundled application scaffolds provide.

The person's rule, 2026-12-04: none of the 22 app templates had a start.sh, their compose files bound Postgres to 5432,
and one product's start.sh took a follow-up run to work. These guard the rules; the proof is app_starts.py run on a
project made from each template.
"""
import json
import os
import shutil
import stat
import subprocess
import sys

from common import app_launch

LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "app-templates", "_shared", "scripts", "launch.sh")


def _write(root, rel, text, mode=None):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def _app(tmp_path, *, port="18100", db="sqlite:///.run/data/app.db", compose_port="18432"):
    root = str(tmp_path / "app")
    _write(root, "api/package.json", "{}")
    _write(root, "web/package.json", "{}")
    _write(root, "api/Dockerfile", "FROM node\n")
    _write(root, "web/Dockerfile", "FROM node\n")
    _write(root, "docker-compose.yml", f'services:\n  db:\n    ports:\n      - "${{DB_PORT:-{compose_port}}}:5432"\n')
    _write(root, ".env.example", f"API_PORT={port}\nWEB_PORT=18120\nDATABASE_URL={db}\n")
    _write(root, "start.sh", "#!/usr/bin/env bash\nexport API_PORT=${API_PORT:-%s}\nexport WEB_PORT=${WEB_PORT:-18120}\n" % port, 0o755)
    _write(root, "stop.sh", "#!/usr/bin/env bash\n", 0o755)
    return root


def test_an_app_that_keeps_the_contract_passes(tmp_path):
    r = app_launch.check(_app(tmp_path))
    assert r["applies"] and r["ok"], r["problems"]
    assert sorted(r["parts"]) == ["api", "web"] and r["ports"] == {"API_PORT": 18100, "WEB_PORT": 18120}


def test_busy_ports_a_postgres_default_and_missing_files_are_each_named(tmp_path):
    root = _app(tmp_path, port="8080", db="postgres://app@localhost:5432/app", compose_port="5432")
    os.remove(os.path.join(root, "stop.sh"))
    os.chmod(os.path.join(root, "start.sh"), stat.S_IRUSR | stat.S_IWUSR)
    os.remove(os.path.join(root, "web", "Dockerfile"))
    _write(root, "web/vite.config.ts", "export default { server: { port: 3000 } }\n")
    text = "\n".join(app_launch.check(root)["problems"])
    for said in ("stop.sh is missing", "start.sh is not executable", "2 parts (api, web) but 1 Dockerfile",
                 "API_PORT=8080", "host port 5432", "web/vite.config.ts: port 3000", "DATABASE_URL in .env.example"):
        assert said in text, (said, text)


def test_several_parts_need_a_compose_file_and_a_library_needs_nothing(tmp_path):
    root = _app(tmp_path)
    os.remove(os.path.join(root, "docker-compose.yml"))
    assert any("no docker-compose.yml" in p for p in app_launch.check(root)["problems"])
    _write(root, ".app-template/template.json", json.dumps({"type": "library"}))
    assert app_launch.check(root) == {"applies": False, "ok": True, "problems": []}


def test_the_start_check_runs_a_real_app_on_ports_it_chooses_and_finds_its_sqlite_database(tmp_path):
    """The shared launcher and app_starts.py, end to end, on a tiny app: started on the port the check chose, its data
    in SQLite under the check's DATA_DIR, stopped and the port let go."""
    root = str(tmp_path / "tiny")
    _write(root, "app.py", "import os, sqlite3, http.server\n"
           "sqlite3.connect(os.path.join(os.environ['DATA_DIR'], 'app.db')).execute('create table if not exists t(x)')\n"
           "http.server.ThreadingHTTPServer(('127.0.0.1', int(os.environ['API_PORT'])), http.server.SimpleHTTPRequestHandler).serve_forever()\n")
    _write(root, ".env.example", "API_PORT=18100\nDATABASE_URL=\n")
    _write(root, "start.sh", '#!/usr/bin/env bash\nset -euo pipefail\ncd "$(dirname "$0")"; . scripts/launch.sh\nlaunch_env\n'
           'launch_port API_PORT 18100\nlaunch_part api "http://127.0.0.1:$API_PORT/" python3 app.py\n', 0o755)
    _write(root, "stop.sh", '#!/usr/bin/env bash\ncd "$(dirname "$0")"; . scripts/launch.sh\nlaunch_env\nlaunch_stop api\n', 0o755)
    os.makedirs(os.path.join(root, "scripts"))
    shutil.copy(LAUNCHER, os.path.join(root, "scripts", "launch.sh"))
    res = subprocess.run([sys.executable, os.path.join(app_launch.DEFAULTS, "app_starts.py")], cwd=root,  # noqa: S603
                         capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "DATABASE_URL"})
    assert res.returncode == 0 and "PASS: app-starts" in res.stdout, res.stdout[-2000:]
    assert "ok: SQLite database app.db" in res.stdout and "stopped api" in res.stdout


def test_a_flutter_app_is_one_part_whatever_gradle_files_its_platform_folders_hold(tmp_path):
    """mobile-flutter's android/ and android/app hold Gradle files of their own: they are platform projects, not parts
    that each need a Dockerfile and a compose file (2026-12-04)."""
    root = str(tmp_path / "mobile")
    _write(root, "pubspec.yaml", "name: app\n")
    _write(root, "android/build.gradle", "")
    _write(root, "android/app/build.gradle", "")
    _write(root, "ios/Podfile", "")
    assert app_launch.components(root) == ["."]


def test_only_project_smokes_count_towards_the_plan_limit():
    from swarm import spec
    project = [{"id": name, "command": name, "level": "smoke"} for name in ("api", "web")]
    legacy = {"id": "app-starts", "command": "python3 .cc/checks/app_starts.py", "level": "smoke"}
    assert spec.level_problems([legacy], {"checks": project}) == []
    assert spec.merge_checks([legacy], {"checks": project + [legacy]}) == spec.merge_checks([], {"checks": project})
    assert spec.level_problems([], {"checks": project + [{**legacy, "command": "./project-smoke"}]})
