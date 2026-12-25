# Site

Field Atlas is a static field guide built with Vite. Follow a noticing walk and download the field card to take
with you. Its illustrations and layout use the selected UX theme (`.ux-theme/`, editorial by default).

## Run locally

    ./start.sh           # installs what is missing, serves the site in the background: READY web http://127.0.0.1:18170/
    ./stop.sh            # stops it
    ./start.sh --help    # the variables it reads

The port is `WEB_PORT` (default 18170, listed in `.env.example`; set it in the environment or in `.env`):
`WEB_PORT=18171 ./start.sh`. `npm run dev` and `npm run preview` use the same variable. The site has no database.

## Test

    sh scripts/check.sh  # what CI runs: install, type-check, build, the page checks

## Deploy

    docker build -t site .                  # built with Node, served by nginx as a non-root user
    docker run --rm -p 18170:18170 site     # http://127.0.0.1:18170/

## Add a page

Add `name.html` at the top level, list it in `vite.config.ts` and `public/sitemap.xml`.
