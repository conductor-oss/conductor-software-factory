# Sign in to this app

With Docker Compose running, use `./start.sh` and open the **localhost** URL it prints. This signs you in through a loopback-only development Dex identity, without needing an external account. `DEX_PORT` changes the identity server's port. `./stop.sh` removes both services, not your data. Never use the local mock connector in production.

## Auth0

Create a **Regular Web Application**. Enable the social or enterprise connections you want and register `https://YOUR-APP/auth/callback` as an Allowed Callback URL. Set `AUTH_MODE=auth0`, `APP_ORIGIN=https://YOUR-APP` and `OIDC_ISSUER=https://YOUR-TENANT.auth0.com/` (exact issuer, including trailing slash).

## Direct OpenID Connect

Register a confidential web client with authorization code, S256 PKCE and the `openid profile email` scopes. The issuer must supply a verified email. Register the same exact callback, set `AUTH_MODE=oidc`, `APP_ORIGIN` and the exact HTTPS `OIDC_ISSUER` from discovery.

## Deploy either provider

Supply `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and `AUTH_COOKIE_SECRET` (generate with `openssl rand -base64 32 | tr '/+' '_-'`) via your deployment secret store. Never put them in a frontend bundle. Terminate TLS at your reverse proxy and route it to the loopback port listed by `./start.sh --help`. Start with `./start.sh`; only local mode starts Dex. Persist `DATA_DIR` or configure `DATABASE_URL` for an external PostgreSQL server.

The public entry point is oauth2-proxy. The original app and any backend API have **no published ports**: do not expose them separately. The gateway handles the callback, PKCE and session cookie. `/auth/sign_out` clears the app session (not the identity provider session). `/api/` requests without a session return 401. Restrict allowed users or domains at your identity provider; sign-in alone does not grant application roles. Keep CSRF protection on state-changing app routes.
