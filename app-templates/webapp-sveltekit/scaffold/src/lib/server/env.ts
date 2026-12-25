// .env for local runs: the app (src/hooks.server.ts), the scripts and the worker load it the same way, and a
// variable already in the environment wins. With no .env, the environment is the whole configuration.
export function loadDotEnv(): void {
  try {
    process.loadEnvFile(".env");
  } catch {
    // no .env file: nothing to load
  }
}
