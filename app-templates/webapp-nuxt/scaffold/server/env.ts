// .env for local runs: `nuxt dev` loads it for the app; the migrate and register scripts and the worker load it
// here. A variable already in the environment wins; with no .env, the environment is the whole configuration.
export function loadDotEnv(): void {
  try {
    process.loadEnvFile(".env");
  } catch {
    // no .env file: nothing to load
  }
}
