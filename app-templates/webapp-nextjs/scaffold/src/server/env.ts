// The scripts and workers that run outside Next (migrate, register, the worker) read .env the way Next does for
// the app: a variable already in the environment wins. With no .env, the environment is the whole configuration.
export function loadDotEnv(): void {
  try {
    process.loadEnvFile(".env");
  } catch {
    // no .env file: nothing to load
  }
}
