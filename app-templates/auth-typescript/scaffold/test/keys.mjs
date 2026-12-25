import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { Store } from '../dist/index.js';

test('a scoped key survives reopening, but not owner revocation', () => {
  const folder = mkdtempSync(join(tmpdir(), 'auth-')),
    file = join(folder, 'auth.db');
  let store = new Store(file);
  try {
    const key = store.issue(
      'inventory',
      'notes:read',
      Math.floor(Date.now() / 1000) + 3600,
    );
    store.close();
    store = new Store(file);
    const [{ id }] = store.keys('inventory');
    assert.equal(store.revoke('other', id), false);
    assert.equal(store.authenticate(key, 'notes:read'), 'inventory');
    assert.equal(store.authenticate(key, 'notes:write'), undefined);
    assert.equal(store.revoke('inventory', id), true);
    assert.equal(store.authenticate(key, 'notes:read'), undefined);
  } finally {
    store.close();
    rmSync(folder, { recursive: true });
  }
});
