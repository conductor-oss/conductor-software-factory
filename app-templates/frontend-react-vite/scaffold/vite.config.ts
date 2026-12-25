import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The build (`vite build` writes dist/, static files any web server can serve) and the tests: components with
// Testing Library in happy-dom, the API mocked by MSW at VITE_API_BASE_URL=http://api.test (no network). Not jsdom:
// Vitest's jsdom environment swaps in jsdom's AbortController but keeps Node's Request, which refuses that signal, so
// every React Router navigation (a Request with an abort signal) failed; happy-dom brings its own matching pair.
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  plugins: [react()],
  test: {
    environment: "happy-dom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
    env: { VITE_API_BASE_URL: "http://api.test" },
  },
});
