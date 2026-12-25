# App

A personal notebook built with React 19 and Vite 7 in strict TypeScript. Create and reopen notes in this browser
without a service. Connect the optional API to share notes and request summaries. React Router 7 maps the pages;
TanStack Query manages the note queries and mutations.

| Part | Where |
|---|---|
| The API's contract | `api/openapi.yaml` |
| Types and the typed client (the only place that calls the API) | `src/api/types.ts`, `src/api/client.ts` |
| Server state: queries, mutations, the QueryClient | `src/api/queries.ts`, `src/api/queryClient.ts` |
| Routes (shell, list, detail, create, 404, error) | `src/router.tsx`, `src/routes` |
| Form rules (the API's limits; no I/O) | `src/domain` |
| Components | `src/components` |
| UX theme (factory-ui: tokens, components) | `src/styles` (do not edit the theme's files; app styles in `src/styles/app.css`) |
| Tests: MSW handlers for the API, the render helper | `src/test` |

## Run locally

    ./start.sh                         # installs what is missing, starts Vite, prints READY web http://127.0.0.1:18160/
    ./stop.sh                          # stops it

`./start.sh` serves the front end on `WEB_PORT` (default 18160), its log in `.run/web.log`. It has no server or
database of its own. With no settings, notes stay in browser storage; clearing site data removes them. Set
`VITE_API_BASE_URL` to `/` for a same-origin API or to an API origin that permits this app through CORS. Local
entries do not migrate to that service. `./start.sh --help` lists every variable.

## Test

    sh scripts/check.sh                # what CI runs: install, type-check, test, build
    npm test                           # components and the client, against the API mocked by MSW (no network)

## Configure

Every setting is an environment variable, listed with an example in `.env.example`. Vite builds `VITE_*` values
into the bundle at build time, so they are never secrets.

## Deploy

    docker build --build-arg VITE_API_BASE_URL=https://api.example.com -t app-web .   # nginx, non-root, port 18160
    docker run --rm -p "${WEB_PORT:-18160}:18160" app-web

Or serve `dist/` (from `npm run build`) from any static host, sending unknown paths to `index.html`.
