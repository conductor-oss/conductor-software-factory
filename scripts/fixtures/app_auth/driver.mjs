import { readFileSync } from 'node:fs';
import { Login, Store } from './dist/index.js';

const env = process.env,
  store = new Store(env.AUTH_DB);
try {
  const login = await Login.discover(
    store,
    env.OIDC_ISSUER,
    env.OIDC_CLIENT_ID,
    env.OIDC_CLIENT_SECRET,
    env.OIDC_REDIRECT_URI,
  );
  if (process.argv[2] === 'begin') {
    const { url, binding } = await login.begin();
    console.log(url + '\n' + binding);
  } else {
    const { issuer, subject } = await login.finish(
      ...readFileSync(0, 'utf8').trimEnd().split('\n'),
    );
    console.log(issuer + '\n' + subject);
  }
} finally {
  store.close();
}
