import { fileURLToPath } from "node:url";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";

// Unit and component tests: no server, no database, no network. Components are mounted with @vue/test-utils
// (they import what they use, so they need no Nuxt runtime); component tests opt into jsdom with a
// `// @vitest-environment jsdom` line. Database tests (*.db.test.ts) run with vitest.db.config.ts.
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  plugins: [vue()],
  resolve: {
    alias: {
      "~": fileURLToPath(new URL("./app", import.meta.url)),
      "#shared": fileURLToPath(new URL("./shared", import.meta.url)),
    },
  },
  test: {
    include: ["{shared,server,test}/**/*.test.ts"],
    exclude: ["**/*.db.test.ts", "node_modules/**"],
    environment: "node",
    setupFiles: ["test/setup.ts"],
  },
});
