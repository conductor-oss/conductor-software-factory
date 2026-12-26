# Application authentication

The web app requires a session; health probes stay public. Visit `/auth/login` to sign in. The confidential client uses the bundled `factory_auth` library (authorization code, PKCE, state and nonce). Authentication does not grant Django staff rights. `/auth/me` shows your identity. POST `/auth/logout` with Django's CSRF token to end the session. API keys issued at `/auth/keys` have their own scope; they do not create browser sessions.

## Local development: Dex in Docker

With Docker running, execute `./start.sh` and open the **localhost** login URL it prints. The app and Dex use HTTPS; trust the development certificate `.run/dex/cert.pem` in your **development browser only**. Sign in to Dex with `developer@example.test` and the random password in the private file named at startup. Keep it out of logs and source control. Override `WEB_PORT` or `DEX_PORT` before launch if needed. `./stop.sh` stops both; the private client secret and key stay in `.run/dex/`. Stop both and remove that directory to renew the 30-day certificate. Never deploy this local account, share its key, or use this CA in production.

## Production: Auth0

1. Create a **Regular Web Application**, enable the desired social or enterprise connections, and enable authorization code with client-secret basic. Select RS256.
2. Register the exact Allowed Callback URL `https://YOUR-APP/auth/callback` (no wildcard). Put the client secret in your deployment secret store, never in source or a frontend bundle.
3. Set `AUTH_MODE=auth0`, `OIDC_ISSUER=https://YOUR-TENANT.auth0.com/` (match discovery, including the slash), `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, and `OIDC_REDIRECT_URI=https://YOUR-APP/auth/callback`.

## Production: another OpenID Connect issuer

1. Register a confidential web client with authorization code, S256 PKCE, `client_secret_basic` and RS256 ID tokens. Enable `openid`; the server must reach the issuer's HTTPS discovery, token and JWKS endpoints.
2. Register the exact callback above. Set `AUTH_MODE=oidc`; use the exact `issuer` string from discovery for `OIDC_ISSUER`, and set the other three `OIDC_*` variables as above. Use your production CA trust store.

For either provider, set a strong `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, and `DJANGO_CSRF_TRUSTED_ORIGINS` for the public HTTPS origin. Terminate TLS at a trusted reverse proxy; strip incoming forwarded headers and set `X-Forwarded-Proto: https` there. Keep the backend private. Persist `DATA_DIR` and `AUTH_DB` on a protected volume. Run `./start.sh` with the production environment; it does not start Dex. Verify an anonymous request to the app is refused, log in, check `/auth/me`, then log out and verify access is refused again.
