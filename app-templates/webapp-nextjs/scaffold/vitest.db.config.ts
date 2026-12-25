import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// Database tests: `npm run test:db` (SQLite in a fresh DATA_DIR) and `sh scripts/with-postgres.sh npm run test:db`.
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  test: { include: ["src/**/*.db.test.ts"], environment: "node", fileParallelism: false },
});
