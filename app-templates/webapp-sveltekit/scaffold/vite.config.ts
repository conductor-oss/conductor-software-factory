import adapter from "@sveltejs/adapter-node";
import { vitePreprocess } from "@sveltejs/vite-plugin-svelte";
import { sveltekit } from "@sveltejs/kit/vite";
import { defineConfig } from "vitest/config";

// The dev server listens on WEB_PORT (default 18150, .env.example), never on a port a developer's machine already
// uses. Unit and component tests: no server, no database, no network. Component tests opt into jsdom with a
// `// @vitest-environment jsdom` line, and resolve Svelte's browser build. Database tests (*.db.test.ts) run with
// vitest.db.config.ts.
const webPort = Number(process.env.WEB_PORT || 18150);

export default defineConfig(({ mode }) => ({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  plugins: [sveltekit({
    adapter: adapter(),
    preprocess: vitePreprocess(),
  })],
  server: { port: webPort, strictPort: true, host: "127.0.0.1" },
  preview: { port: webPort, strictPort: true, host: "127.0.0.1" },
  resolve: mode === "test" ? { conditions: ["browser"] } : undefined,
  test: {
    include: ["src/**/*.test.ts"],
    exclude: ["src/**/*.db.test.ts", "node_modules/**"],
    environment: "node",
    setupFiles: ["src/test/setup.ts"],
  },
}));
