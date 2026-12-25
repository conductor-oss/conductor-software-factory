import swc from "unplugin-swc";
import { defineConfig } from "vitest/config";

// Nest injects by the constructor parameter types that TypeScript writes as decorator metadata. Vitest's default
// compiler, esbuild, does not write that metadata, so every injected parameter would be undefined: unplugin-swc
// compiles the sources instead, with legacy decorators and their metadata, as tsc does for the build.
// No test deadline: testTimeout and hookTimeout 0 turn Vitest's 5 s limit off.
export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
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
