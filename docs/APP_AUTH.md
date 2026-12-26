# Authentication for generated apps

Choose **Auth library: Go, Python, Java or TypeScript** to generate an independent native package in the factory.
For an existing server project, run `python3 scripts/add_app_auth.py /path/to/project` from the factory. It infers
the backend from the project's factory manifest; for other projects, supply `--language go|python|java|typescript`.
It adds only `auth/`, refuses to overwrite it, and does not secretly protect or open any existing routes.
Install the package and wire the routes as described in its README. No shared auth service, Conductor installation,
provider account or network access is needed at runtime to use API keys. Browser login needs a configured provider.
If the server module lives under `api/` or `server/`, its local dependency path is `../auth`, not `./auth`.
Include that directory in the server's container build context; do not add it to the frontend bundle.

| Package | Runtime / integration |
|---|---|
| [Go](https://github.com/conductor-oss/conductor-software-factory/blob/main/app-templates/auth-go/scaffold/README.md) | `go-oidc`, `oauth2`, SQLite through `database/sql` |
| [Python](https://github.com/conductor-oss/conductor-software-factory/blob/main/app-templates/auth-python/scaffold/README.md) | OAuthlib, HTTPX, PyJWT, standard-library SQLite; optional ready-to-mount Django routes |
| [Java](https://github.com/conductor-oss/conductor-software-factory/blob/main/app-templates/auth-java/scaffold/README.md) | Nimbus OAuth/OIDC SDK and SQLite JDBC; ordinary Java, no Spring requirement |
| [TypeScript](https://github.com/conductor-oss/conductor-software-factory/blob/main/app-templates/auth-typescript/scaffold/README.md) | `openid-client` and Node's SQLite driver; server-side only |

**SSO.** Register each app separately as a confidential web client, with its exact HTTPS callback (no query or fragment). At the callback reject duplicate parameters and provider errors; if `iss` is supplied, require it to match the configured issuer exactly. Configure all the
apps that should share a login with the same Auth0 tenant or OIDC provider. The provider owns the SSO session;
each app gets its own client secret, browser-binding cookie, local application session and database. Do not share
app cookies across domains or infer account membership from an email address. Configure `OIDC_ISSUER`,
`OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI` and `AUTH_DB` only on the backend. Use RS256 and
client-secret Basic authentication. A SPA or phone app must use a backend or a separate public-client flow;
never ship a confidential client secret to it. Separate apps hosted on one hostname need separate cookie names.

**First login with Auth0.** Create a Regular Web Application, register its exact Allowed Callback URL, enable
Authorization Code, and set the token endpoint authentication method to Basic. Use the full issuer from discovery
(including its trailing slash), not the `/authorize` endpoint or your API audience. Set those values in the backend
environment. The Django adapter exposes `/auth/login` once mounted; the other packages supply the `begin` and
`finish` operations for your framework's login and callback routes. For generic OIDC use the same setup with
the provider's issuer, client registration and callback allowlist.

**API keys.** Issue one random 256-bit bearer credential per integration, owner and permission. A route checks
its own scope on every request. Only the digest, owner, scope and expiry (Unix seconds) are saved. Rotation is
issue → switch consumer → revoke old key; no downtime or token exchange. Listing and revocation use the digest as
the public management ID, never the bearer token. Management functions are trusted server operations, not an admin API
to expose without authorisation. The Django example limits self-service to a user's own read-only profile.

**Verify from generated projects.** `make prove-app-auth` runs each library's package checks and exercises discovery,
authorization redirect, S256 code exchange and signed ID-token verification against a temporary HTTPS issuer.
It checks wrong browser/state, callback replay, invalid token claims/signature, and the Django app's session,
CSRF protection, API-key expiry and revocation, and local logout over HTTPS. A second registered client, with a
separate secret, callback and database, completes login using the same provider session without another sign-in;
a fresh browser must still sign in. All keys and databases are disposable. For a live tenant,
register your app's callback and visit `/login` (the Django adapter uses `/auth/login`) as a test user. Successful
discovery alone is not evidence of a successful tenant login.

### Build with sign-in already wired

Select **Require sign-in (Auth0 / OIDC)** on the Build form. Leave Template blank on a new project for Django, or choose a bundled target. Django uses its native session adapter. Other HTTP apps (including Python, Spring Boot, Go, React, Next.js, Nuxt and SvelteKit) keep their stack and place a confidential OIDC gateway in front of it. The backend and database are not published. The gRPC starter verifies the gateway session on unary and streaming RPCs. Flutter uses the gateway for its web build and a separate public PKCE client for iOS and Android. Library targets provide the server-side SDK for the consuming app, not a login page of their own.

The generated `auth_config.md` covers local Docker Dex, Auth0, and direct OIDC. Run `./start.sh` and visit the localhost login URL it prints. Enter `developer@example.test` and the password in the private file named at startup. Each project has its own random password stored outside its checkout. `./stop.sh` also removes the local Dex container. Use `AUTH_MODE=auth0` or `AUTH_MODE=oidc` with a registered HTTPS callback and production secrets to start without the development issuer.

For SSO-enabled builds, keep the generated launch scripts, login service and local Dex configuration intact. The factory checks them during measurement and again before handing off a delivered branch. Change application code and Docker builds behind the gateway. Publishing a separate HTTP port for an upstream service bypasses login and fails the check.

Run `uv run --no-project --with playwright --with pyyaml python scripts/prove_starter_signin.py` to generate React + Fastify, React + Spring Boot, Django, Next.js, Flask, Go and Spring Boot apps, start them on temporary ports, and exercise anonymous denial, Dex login, an authenticated request and logout in Chrome. Requires Docker Compose and Chrome; no external tenant or Conductor server is needed.
