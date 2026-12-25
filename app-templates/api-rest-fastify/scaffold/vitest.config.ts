import { defineConfig } from "vitest/config";

// No test deadline: a test runs until it finishes (testTimeout and hookTimeout 0 turn Vitest's 5 s limit off).
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  test: {
    include: ["test/**/*.test.ts"],
    testTimeout: 0,
    hookTimeout: 0,
  },
});
