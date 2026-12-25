"""Packaging by recipe: the same code always gets the same Dockerfile (docs/DEPLOY.md).

A deploy is a well-defined sequence, and its packaging should be too. For a static site, a Node server or a Python
server, the harness writes a fixed, pinned Dockerfile itself, from the tree and from how QA runs the app
(`.cc/qa/app.json`). A repository that has its own Dockerfile keeps it. Only code no recipe fits (a server started
by a shell script, two processes, an app that keeps data) goes to the packaging agent.

Why: the packaging agent of deploy run 31664f39 wrote a 70-line static file server of its own for a Vite site (one
more piece of unreviewed code, different on every run) and could not check it: its sandbox refused the build.
"""
from __future__ import annotations

import json
import os
import re
import shlex

NODE_IMAGE = "node:22-slim"
PYTHON_IMAGE = "python:3.12-slim"
NGINX_IMAGE = "nginxinc/nginx-unprivileged:1.27-alpine"  # listens as a non-root user; Cloud Run's default port is 8080
FLUTTER_IMAGE = "ghcr.io/cirruslabs/flutter"  # tagged with the Flutter version the app pins (or FLUTTER_VERSION)
FLUTTER_VERSION = "3.50.1"  # the stable SDK on this host when the recipe was written
PORT = 8080
DOCKERFILE = ".cc/deploy/Dockerfile"
NGINX_CONF = ".cc/deploy/nginx.conf"

# A dependency that serves requests: the code is a server, not a static site.
NODE_SERVERS = ("express", "fastify", "koa", "hono", "@hono/node-server", "@nestjs/core", "next", "nuxt", "@remix-run/serve",
                "@sveltejs/kit", "astro", "restify", "@hapi/hapi", "socket.io", "ws")
# A dependency that keeps data: the release needs a database decision, which is the packaging agent's.
DATA_DEPS = ("pg", "postgres", "mysql", "mysql2", "sqlite3", "better-sqlite3", "lowdb", "nedb", "mongoose", "mongodb",
             "prisma", "@prisma/client", "typeorm", "sequelize", "knex", "drizzle-orm", "redis", "ioredis")
PY_DATA = ("psycopg", "psycopg2", "psycopg2-binary", "sqlalchemy", "django", "pymongo", "redis", "peewee", "sqlite")


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _health(app: dict) -> str:
    """The path QA waits on before its tests (`app.json` url), else `/`."""
    url = str(app.get("url") or "")
    if "://" in url:
        rest = url.split("://", 1)[1]
        path = "/" + rest.split("/", 1)[1] if "/" in rest else "/"
        return path.split("?", 1)[0] or "/"
    return "/"


def _release(kind: str, health: str, recipe: str, summary: str, env: list | None = None) -> dict:
    return {"kind": kind, "notDeployable": "", "health": health, "database": "none", "migrate": "", "register": "",
            "worker": "", "seed": "",
            "env": env or [], "secrets": [], "stores": [], "destructiveMigration": False, "dockerfile": DOCKERFILE,
            "recipe": recipe, "summary": summary}


def choose(work: str) -> dict:
    """``{"recipe", "files": {path: text}, "release"}`` for code a recipe fits, or ``{"recipe": "", "why"}`` when the
    packaging agent must decide. A repository's own Dockerfile is ``{"recipe": "own", ...}``: it is used as it is."""
    app = _read_json(os.path.join(work, ".cc", "qa", "app.json"))
    kind = str(app.get("kind") or "")
    if kind and kind not in ("web", "api"):
        return {"recipe": "", "why": f"QA runs this code as a {kind}: there is nothing to serve"}
    if os.path.isfile(os.path.join(work, "Dockerfile")):
        # The app template says how it runs (`deploy` in `.app-template/template.json`): its health path, its database
        # and migrations, its secrets. The `own` recipe once hard-coded no database, no migrations and no secrets, so a
        # Next.js and Postgres app from the template was deployed without its database (deploy review, 2026-11-30).
        from common import app_templates
        spec = app_templates.in_tree(work).get("deploy") or {}
        if spec:
            release = {**_release(kind or "web", str(spec.get("health") or _health(app)), "own",
                                  f"the repository's own Dockerfile, run the way its template `{app_templates.in_tree(work).get('id')}` says"),
                       "dockerfile": "Dockerfile", "database": "postgres" if spec.get("database") == "postgres" else "none",
                       "migrate": str(spec.get("migrate") or ""), "register": str(spec.get("register") or ""),
                       "worker": str(spec.get("worker") or ""),
                       # In the release's own shape: as bare names they reached no step, so a template's secrets were
                       # never asked for. The harness's own (DATABASE_URL, PORT) are not the person's to provide.
                       "secrets": [{"name": str(s), "generate": False, "why": "the app template reads it"}
                                   for s in spec.get("secrets") or [] if str(s) not in ("DATABASE_URL", "PORT")]}
            return {"recipe": "own", "files": {}, "release": release}
        data = sorted(d for d in DATA_DEPS if d in (_read_json(os.path.join(work, "package.json")).get("dependencies") or {}))
        if data:
            return {"recipe": "", "why": f"it has its own Dockerfile and keeps data ({', '.join(data)}), and no template says "
                                         "how it runs: where its data lives is the packaging agent's call"}
        return {"recipe": "own", "files": {}, "release": {**_release(kind or "web", _health(app), "own",
                "the repository's own Dockerfile, used as it is"), "dockerfile": "Dockerfile"}}
    pubspec = _read(os.path.join(work, "pubspec.yaml"))
    if "flutter:" in pubspec:
        return _flutter_web(work, pubspec, app)
    pkg = _read_json(os.path.join(work, "package.json"))
    if pkg:
        return _node(work, pkg, app)
    if os.path.isfile(os.path.join(work, "requirements.txt")):
        return _python(work, app)
    return {"recipe": "", "why": "no recipe fits this tree (not a Node or Python project with a requirements file)"}


def _ports(app: dict) -> list[str]:
    return [str(p) for p in (app.get("ports") or []) if str(p).strip()]


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _static_site_conf(recipe: str) -> str:
    return (f"# Written by the deploy recipe `{recipe}`. A single-page app: an unknown path is the app's own route.\n"
            f"server {{\n  listen {PORT};\n  root /usr/share/nginx/html;\n"
            f"  location = /health {{ default_type text/plain; return 200 'ok'; }}\n"
            f"  location /assets/ {{ expires 1y; add_header Cache-Control \"public, immutable\"; try_files $uri =404; }}\n"
            f"  location / {{ try_files $uri $uri/ /index.html; }}\n}}\n")


def _flutter_web(work: str, pubspec: str, app: dict) -> dict:
    """A Flutter app as a web site: built with the Flutter version it pins (`.fvmrc`/`.flutter-version`, else the
    default), served by nginx like the static recipe. Its phone builds are not deployed here."""
    if not os.path.isdir(os.path.join(work, "web")):
        return {"recipe": "", "why": "a Flutter app with no web target (`flutter create --platforms web .` adds one)"}
    version = (_read(os.path.join(work, ".flutter-version")).strip()
               or (re.search(r'"flutter"\s*:\s*"([\d.]+)"', _read(os.path.join(work, ".fvmrc"))) or [None, ""])[1]
               or FLUTTER_VERSION)
    files = {DOCKERFILE: (
        f"# Written by the deploy recipe `flutter` (workers/common/deploy_recipes.py): the web build, served by nginx.\n"
        f"FROM {FLUTTER_IMAGE}:{version} AS build\nWORKDIR /app\nCOPY pubspec.* ./\nRUN flutter pub get\nCOPY . .\n"
        f"RUN flutter build web --release\n\nFROM {NGINX_IMAGE}\nCOPY {NGINX_CONF} /etc/nginx/conf.d/default.conf\n"
        f"COPY --from=build /app/build/web /usr/share/nginx/html\nEXPOSE {PORT}\n"),
        NGINX_CONF: _static_site_conf("flutter")}
    return {"recipe": "flutter", "files": files,
            "release": _release("web", "/health", "flutter", f"Flutter web build (Flutter {version}), served by nginx")}


def _node(work: str, pkg: dict, app: dict) -> dict:
    deps = {**(pkg.get("dependencies") or {})}
    every = {**deps, **(pkg.get("devDependencies") or {})}
    scripts = pkg.get("scripts") or {}
    data = sorted(d for d in DATA_DEPS if d in deps)
    if data:
        return {"recipe": "", "why": f"it keeps data ({', '.join(data)}): where and how is the packaging agent's call"}
    lock = "package-lock.json" if os.path.isfile(os.path.join(work, "package-lock.json")) else ""
    install = "npm ci" if lock else "npm install"
    server = sorted(d for d in NODE_SERVERS if d in deps)
    start = str(app.get("start") or "")
    builds_static = "build" in scripts and "vite" in every and not server
    if builds_static:
        out_dir = _vite_out_dir(work)
        files = {DOCKERFILE: (
            f"# Written by the deploy recipe `static` (workers/common/deploy_recipes.py): build the site, serve it with nginx.\n"
            f"FROM {NODE_IMAGE} AS build\nWORKDIR /app\nCOPY package.json {lock} ./\nRUN {install}\nCOPY . .\n"
            f"RUN npm run build\n\nFROM {NGINX_IMAGE}\nCOPY {NGINX_CONF} /etc/nginx/conf.d/default.conf\n"
            f"COPY --from=build /app/{out_dir} /usr/share/nginx/html\nEXPOSE {PORT}\n"),
            NGINX_CONF: (
            f"# Written by the deploy recipe `static`. A single-page app: an unknown path is the app's own route.\n"
            f"server {{\n  listen {PORT};\n  root /usr/share/nginx/html;\n"
            f"  location = /health {{ default_type text/plain; return 200 'ok'; }}\n"
            f"  location /assets/ {{ expires 1y; add_header Cache-Control \"public, immutable\"; try_files $uri =404; }}\n"
            f"  location / {{ try_files $uri $uri/ /index.html; }}\n}}\n")}
        return {"recipe": "static", "files": files,
                "release": _release(kind_of(app, "web"), "/health", "static",
                                    f"static site: `npm run build` into {out_dir}/, served by nginx")}
    ports = _ports(app)
    argv = _argv(start)
    if not app and server and str(scripts.get("start") or "").strip() and _argv(str(scripts["start"])):
        # No QA run described how it starts: the package's own start script, on PORT.
        argv, ports, start = ["npm", "start"], ["PORT"], "npm start"
    if not server or not argv:
        return {"recipe": "", "why": "a Node project that is neither a Vite site nor a server started by one command"}
    if len(ports) > 1:
        return {"recipe": "", "why": f"it listens on {len(ports)} ports ({', '.join(ports)}): more than one process"}
    port_env = "".join(f"ENV {p}={PORT}\n" for p in ports if p != "PORT")
    files = {DOCKERFILE: (
        f"# Written by the deploy recipe `node` (workers/common/deploy_recipes.py).\n"
        f"FROM {NODE_IMAGE}\nWORKDIR /app\nCOPY package.json {lock} ./\nRUN {install}\nCOPY . .\n"
        f"RUN npm run build --if-present\nENV NODE_ENV=production HOST=0.0.0.0 PORT={PORT}\n{port_env}"
        f"USER node\nEXPOSE {PORT}\nCMD {json.dumps(argv)}\n")}
    return {"recipe": "node", "files": files,
            "release": _release(kind_of(app, "api"), _health(app), "node",
                                f"Node server ({', '.join(server)}): `{start}` on port {PORT}",
                                [{"name": "NODE_ENV", "value": "production"}])}


def _python(work: str, app: dict) -> dict:
    with open(os.path.join(work, "requirements.txt"), encoding="utf-8") as fh:
        reqs = fh.read().lower()
    data = [d for d in PY_DATA if d in reqs]
    if data:
        return {"recipe": "", "why": f"it keeps data ({', '.join(data)}): where and how is the packaging agent's call"}
    argv, ports = _argv(str(app.get("start") or "")), _ports(app)
    if not argv or len(ports) > 1:
        return {"recipe": "", "why": "a Python project with no single start command on one port"}
    port_env = "".join(f"ENV {p}={PORT}\n" for p in ports if p != "PORT")
    files = {DOCKERFILE: (
        f"# Written by the deploy recipe `python` (workers/common/deploy_recipes.py).\n"
        f"FROM {PYTHON_IMAGE}\nWORKDIR /app\nCOPY requirements.txt ./\nRUN pip install --no-cache-dir -r requirements.txt\n"
        f"COPY . .\nENV PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT={PORT}\n{port_env}USER nobody\nEXPOSE {PORT}\n"
        f"CMD {json.dumps(argv)}\n")}
    return {"recipe": "python", "files": files,
            "release": _release(kind_of(app, "api"), _health(app), "python", f"Python server: `{' '.join(argv)}` on port {PORT}")}


def kind_of(app: dict, default: str) -> str:
    return str(app.get("kind") or "") if app.get("kind") in ("web", "api") else default


def _argv(start: str) -> list[str]:
    """The start command as an argv, or [] when it is a shell script or a shell line (more than one process, or setup
    the image would have to reproduce)."""
    try:
        argv = shlex.split(start)
    except ValueError:
        return []
    if not argv or argv[0] in ("bash", "sh", "zsh") or any(t in ("&&", "||", ";", "|", "&") for t in argv) \
            or argv[0].endswith(".sh"):
        return []
    if argv[0] == "env":  # `env NAME=value cmd`: the names become the image's environment's business
        return []
    return argv


def _vite_out_dir(work: str) -> str:
    """Where `vite build` writes: `build.outDir` when the config names it plainly, else `dist`."""
    import re
    for name in ("vite.config.ts", "vite.config.js", "vite.config.mjs", "vite.config.mts"):
        try:
            with open(os.path.join(work, name), encoding="utf-8") as fh:
                m = re.search(r"outDir\s*:\s*['\"]([^'\"]+)['\"]", fh.read())
            if m:
                return m.group(1).strip("./") or "dist"
        except OSError:
            continue
    return "dist"


def write(work: str, chosen: dict) -> None:
    """Write a recipe's files and its release file into the tree."""
    for rel, text in (chosen.get("files") or {}).items():
        path = os.path.join(work, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    path = os.path.join(work, ".cc", "deploy", "release.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(chosen["release"], fh, indent=1)
        fh.write("\n")
