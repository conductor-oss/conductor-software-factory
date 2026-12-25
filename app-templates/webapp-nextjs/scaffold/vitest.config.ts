import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// Unit and component tests: no server, no database, no network. Component tests opt into jsdom with a
// `// @vitest-environment jsdom` line. Database tests (*.db.test.ts) run with vitest.db.config.ts.
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  oxc: { jsx: { runtime: "automatic" } },
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    exclude: ["src/**/*.db.test.ts", "node_modules/**"],
    environment: "node",
    setupFiles: ["src/test/setup.ts"],
  },
});
