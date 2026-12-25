import swc from "unplugin-swc";
import { defineConfig } from "vitest/config";

// Use one SWC transform so Nest sees the same legacy decorator metadata as in the production build.
// No test deadline: testTimeout and hookTimeout 0 turn Vitest's 5 s limit off.
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  oxc: false,
  plugins: [
    swc.vite({
      module: { type: "es6" },
      jsc: { parser: { syntax: "typescript", decorators: true }, transform: { legacyDecorator: true, decoratorMetadata: true }, target: "es2023" },
    }),
  ],
  test: {
    include: ["test/**/*.test.ts"],
    setupFiles: ["test/setup.ts"],
    testTimeout: 0,
    hookTimeout: 0,
  },
});
