CREATE TABLE IF NOT EXISTS auth_keys (
    id TEXT PRIMARY KEY NOT NULL,
    owner TEXT NOT NULL,
    scope TEXT NOT NULL,
    expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_keys_owner ON auth_keys(owner);
CREATE TABLE IF NOT EXISTS auth_attempts (
    binding TEXT PRIMARY KEY NOT NULL,
    state TEXT NOT NULL,
    nonce TEXT NOT NULL,
    verifier TEXT NOT NULL,
    expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_attempt_expiry ON auth_attempts(expires);
