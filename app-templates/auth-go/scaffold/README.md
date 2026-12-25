# Server auth for Go

Native library for Auth0 / OIDC browser login and application API keys. No Conductor dependency, local passwords or proprietary JWT issuer.

## Install and check

Go 1.25+. From a separate Go module use `go mod edit -require=example.com/factoryauth@v0.0.0 -replace=example.com/factoryauth=./auth` and `go mod tidy` after importing it. If the factory named this as a standalone project, substitute the module path from its `go.mod` in both the command and import. Run `sh scripts/check.sh` for the package check against real SQLite; no tenant is needed.

## Calling the library

These are separate operations in their respective routes, not a script that creates and immediately revokes a key.

```go
import auth "example.com/factoryauth"

store, err := auth.Open(os.Getenv("AUTH_DB"))
// Check err after each call; keep the store and login for the server lifetime.
login, err := auth.Discover(ctx, store, issuer, clientID, clientSecret, redirectURI)
start, err := login.Begin() // redirect to start.URL; put start.Binding only in the binding cookie
identity, err := login.Finish(ctx, bindingCookie, state, code) // identity.Issuer + identity.Subject
key, err := store.Issue(owner, "notes:read", expiryUnix)
owner, err = store.Authenticate(key, "notes:read") // sql.ErrNoRows means denied
metadata, err := store.Keys(owner)
revoked, err := store.Revoke(owner, metadata[0].ID)
```

## Browser routes

Register a **confidential web application** with Auth0 or an OpenID Connect provider supporting discovery, `client_secret_basic`, S256 PKCE and RS256 ID tokens. Register the exact HTTPS callback. Set `OIDC_ISSUER` to the exact issuer from discovery (including Auth0's trailing slash), `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI` and `AUTH_DB` on the server. Pass these values into the library. Never derive the issuer or callback from the incoming Host header. Do not embed these packages or secrets in a SPA or a mobile client.

1. On `GET /login`, call `begin`. Set **only the binding** in `__Host-oidc-flow` (`Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=600`, no Domain). Redirect to the returned authorization URL. Do not put the binding in that URL. The library keeps state, nonce and verifier server-side for ten minutes. Starting another flow in the same browser replaces the binding.
2. On `GET /auth/callback`, require exactly one `state` and one `code`, no provider `error`, and the binding cookie. Call `finish` and clear the binding cookie on success or failure. The attempt is atomically consumed before exchanging the code. Return a generic denial on error; do not log request URLs, codes or provider responses. On success, rotate the application's session, store only `(issuer, subject)` as the account identity, and redirect to a **fixed local path**. Use `Cache-Control: no-store` and `Referrer-Policy: no-referrer` on auth responses.
3. Protect application pages with that session. Use your framework's CSRF protection for mutations (including logout and key management), a session lifetime, Secure/HttpOnly cookies, and invalidate the local session on logout. Local logout is not tenant-wide SSO logout. Account provisioning, tenant membership and authorisation belong to the application; a valid login grants none of those by itself.

## Service credentials

Use one private SQLite file per app, environment and OIDC client. Use a private data directory (0700) and private backups; do not serve it from a static directory. Use the API-key store **without any identity provider** if only machine access is needed. Issue on an authenticated, authorised management path: derive the owner from the session or trusted operator and allowlist the requested capability. Each key has one scope and an absolute expiry (Unix seconds). Return the random `ak_` credential **once** over TLS; never log it. Only its SHA-256 identifier and metadata are persisted. Listing returns no credentials. To rotate, issue a second key, deploy it, then revoke the first by ID as its owner. Revocation takes effect on the next call.

For an API request, accept one `Authorization: Bearer <key>` header, pass the key and the **route's required scope** to `authenticate`, and deny missing, invalid, expired or wrong-scope keys. Do not fall back to anonymous access on a database error. Never accept credentials in query strings or treat a provider ID token as an API key. Rate-limit login and credential endpoints at the application edge. SQLite is for a single deployment with shared local state, not independent per-replica files.
