import { defineConfig } from "vitest/config";

// Database tests: `npm run test:db` on a fresh SQLite file, and `sh scripts/with-postgres.sh npm run test:db` on a
// throwaway PostgreSQL (DATABASE_URL exported). scripts/check.sh runs both.
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  test: { include: ["src/**/*.db.test.ts"], environment: "node", fileParallelism: false },
});
