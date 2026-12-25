# App

A server-rendered web app in Python 3.12 and Django 5.2: templates wearing the factory-ui theme, SQLite by default
(no setup) or PostgreSQL through psycopg 3 by `DATABASE_URL`, Django migrations, forms with CSRF, WhiteNoise for static files, gunicorn to serve it, and Conductor for
any work longer than a request.

## Layout

- `config/`: settings (`base`, `dev`, `test`, `prod`), URLs, the WSGI entry, health views, JSON logging
- `notes/`: the example app: `domain.py` (rules, no Django), `services.py` (queries), `models.py`, `forms.py`,
  `views.py`, `admin.py`, `migrations/`
- `workflow/`: the Conductor client, the worker's tasks, `manage.py run_worker` and `manage.py register_workflows`
- `workflows/`: Conductor workflow and task definitions
- `templates/`: the pages; `static/styles/`: the theme's `tokens.css` and `components.css` and the app's `app.css`

## Run locally

    ./start.sh        # installs the pins into .venv the first time, starts the app, prints `READY web <url>`
    ./stop.sh         # stops it
    ./start.sh --help # every variable it reads

The app answers on `http://127.0.0.1:18120` (`WEB_PORT`), served by gunicorn with `config.settings.dev`. Its data is
a SQLite file, `.run/data/app.db` (`DATA_DIR`), created and migrated on first start (gunicorn runs `migrate` before
it serves). Logs are in `.run/web.log`. For /admin/: `.venv/bin/python manage.py createsuperuser`.

### PostgreSQL

Set `DATABASE_URL=postgres://user@host:port/db` (in `.env` or the environment) and start again: the same
migrations run on PostgreSQL. For a disposable database, run `export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`, then `docker run -d --name app-pg -e POSTGRES_USER=app
-e POSTGRES_PASSWORD -e POSTGRES_DB=app -p 127.0.0.1:18432:5432 postgres:16.11`, then
`DATABASE_URL=postgres://app:${POSTGRES_PASSWORD}@127.0.0.1:18432/app ./start.sh`.

### Workflows (Conductor)

With `CONDUCTOR_SERVER_URL` empty the pages work and "Start digest" says it cannot start (503). Name a Conductor
server (`conductor server start` runs one locally) and `./start.sh` registers `workflows/*.json`
(`manage.py register_workflows`) and starts the worker (`manage.py run_worker`, log in `.run/worker.log`).

In production: `DJANGO_SETTINGS_MODULE=config.settings.prod` and `DJANGO_SECRET_KEY`, then `gunicorn`
(gunicorn.conf.py), which applies the migrations before it serves.

## Test

    sh scripts/check.sh

lints and format-checks (ruff), collects the static files with the production storage, then on SQLite: Django's
system checks, `makemigrations --check` (every model change has its migration), the migrations and the tests
(pytest-django); then the migrations and the tests again against a throwaway PostgreSQL started by
`scripts/with-postgres.sh` (Docker, or a local `initdb`, on a free port, never 5432).

## Configure

Every setting is an environment variable, listed with an example in `.env.example`: `WEB_PORT`, `HOST`,
`DJANGO_SETTINGS_MODULE`, `DJANGO_SECRET_KEY`, `DATABASE_URL`, `DATA_DIR`, `CONDUCTOR_SERVER_URL` and the rest.

## Container

    docker build -t app .
    docker run -p 18120:18120 -e DJANGO_SECRET_KEY=... app                            # SQLite in the container's /data
    docker run -p 18120:18120 -e DJANGO_SECRET_KEY=... -e DATABASE_URL=postgres://... app  # PostgreSQL

The image runs `config.settings.prod`: plain HTTP is redirected to HTTPS (`DJANGO_SECURE_SSL_REDIRECT=false` behind
a proxy that already does), except `/healthz` and `/readyz`.
