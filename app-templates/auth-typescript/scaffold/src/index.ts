import { createHash, randomBytes } from 'node:crypto';
import { closeSync, openSync, readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import * as oidc from 'openid-client';

const random = () => randomBytes(32).toString('base64url');
const digest = (value: string) =>
  createHash('sha256').update(value).digest('hex');
function https(value: string) {
  const url = new URL(value);
  if (url.protocol !== 'https:' || url.username || url.password || url.hash)
    throw Error('Expected an HTTPS URL');
  return url;
}

export class Store {
  readonly db: DatabaseSync;
  constructor(filename: string) {
    closeSync(openSync(filename, 'a', 0o600));
    this.db = new DatabaseSync(filename);
    this.db.exec(
      readFileSync(new URL('./schema.sql', import.meta.url), 'utf8'),
    );
  }
  close() {
    this.db.close();
  }
  issue(owner: string, scope: string, expires: number) {
    if (
      !owner ||
      !scope ||
      !Number.isSafeInteger(expires) ||
      expires <= Date.now() / 1000
    )
      throw Error('Owner, scope and future expiry required');
    const key = 'ak_' + random();
    this.db
      .prepare('INSERT INTO auth_keys VALUES (?,?,?,?)')
      .run(digest(key), owner, scope, expires);
    return key;
  }
  keys(owner: string) {
    return this.db
      .prepare(
        'SELECT id,scope,expires FROM auth_keys WHERE owner=? ORDER BY id',
      )
      .all(owner);
  }
  revoke(owner: string, id: string) {
    return (
      this.db
        .prepare('DELETE FROM auth_keys WHERE owner=? AND id=?')
        .run(owner, id).changes === 1
    );
  }
  authenticate(key: string, scope: string): string | undefined {
    if (!/^ak_[A-Za-z0-9_-]{43}$/.test(key)) return;
    return this.db
      .prepare(
        'SELECT owner FROM auth_keys WHERE id=? AND scope=? AND expires>unixepoch()',
      )
      .get(digest(key), scope)?.owner as string | undefined;
  }
}

export class Login {
  private constructor(
    private store: Store,
    private config: oidc.Configuration,
    private redirect: string,
  ) {}
  static async discover(
    store: Store,
    issuer: string,
    clientId: string,
    secret: string,
    redirect: string,
  ) {
    if (!clientId || !secret || https(issuer).search || https(redirect).search)
      throw Error('Expected confidential client and issuer');
    const config = await oidc.discovery(
      https(issuer),
      clientId,
      { client_secret: secret, id_token_signed_response_alg: 'RS256' },
      oidc.ClientSecretBasic(secret),
    );
    const metadata = config.serverMetadata();
    if (metadata.issuer !== issuer) throw Error('Issuer mismatch');
    for (const endpoint of [
      metadata.authorization_endpoint,
      metadata.token_endpoint,
      metadata.jwks_uri,
    ]) {
      if (!endpoint) throw Error('Missing OIDC endpoint');
      https(endpoint);
    }
    oidc.enableNonRepudiationChecks(config);
    return new Login(store, config, redirect);
  }
  async begin() {
    const binding = random(),
      state = oidc.randomState(),
      nonce = oidc.randomNonce(),
      verifier = oidc.randomPKCECodeVerifier();
    const url = oidc.buildAuthorizationUrl(this.config, {
      redirect_uri: this.redirect,
      scope: 'openid',
      response_type: 'code',
      state,
      nonce,
      code_challenge: await oidc.calculatePKCECodeChallenge(verifier),
      code_challenge_method: 'S256',
    });
    this.store.db
      .prepare('DELETE FROM auth_attempts WHERE expires<=unixepoch()')
      .run();
    this.store.db
      .prepare('INSERT INTO auth_attempts VALUES (?,?,?,?,unixepoch()+600)')
      .run(digest(binding), state, nonce, verifier);
    return { url: url.href, binding };
  }
  async finish(
    binding: string,
    state: string,
    code: string,
    responseIssuer?: string,
  ) {
    const attempt = this.store.db
      .prepare(
        'DELETE FROM auth_attempts WHERE binding=? AND state=? AND expires>unixepoch() RETURNING nonce,verifier',
      )
      .get(digest(binding), state);
    if (!attempt || !code) throw Error('Invalid login attempt');
    const callback = new URL(this.redirect);
    callback.searchParams.set('code', code);
    callback.searchParams.set('state', state);
    if (responseIssuer !== undefined)
      callback.searchParams.set('iss', responseIssuer);
    const tokens = await oidc.authorizationCodeGrant(this.config, callback, {
      pkceCodeVerifier: String(attempt.verifier),
      expectedState: state,
      expectedNonce: String(attempt.nonce),
      idTokenExpected: true,
    });
    const identity = tokens.claims();
    if (
      !identity?.sub ||
      typeof identity.sub !== 'string' ||
      identity.iat > Date.now() / 1000 + 60 ||
      (identity.azp !== undefined &&
        identity.azp !== this.config.clientMetadata().client_id)
    )
      throw Error('Invalid identity');
    return { issuer: identity.iss, subject: identity.sub };
  }
}
