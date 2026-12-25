import { defineConfig } from "vitest/config";
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  test: { include: ["test/**/*.test.ts"] },
});
