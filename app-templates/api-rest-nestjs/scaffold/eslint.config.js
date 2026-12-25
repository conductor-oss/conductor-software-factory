// ESLint flat config: typescript-eslint's type-aware rules on the source and the tests.
import js from "@eslint/js";
import tseslint from "typescript-eslint";

export default tseslint.config(
  // .cc/ and .run/ are the harness's checks and start.sh's run folder, not the app's code.
  { ignores: ["dist/", "node_modules/", "coverage/", ".cc/", ".run/"] },
  js.configs.recommended,
  ...tseslint.configs.recommendedTypeChecked,
  {
    languageOptions: { parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname } },
    rules: {
      "no-console": "error",
      "@typescript-eslint/no-floating-promises": "error",
      // Nest injects by the runtime class a constructor names: `import type` would erase it from the decorator
      // metadata, so type-only imports are never forced on this codebase.
      "@typescript-eslint/consistent-type-imports": "off",
      // Nest's lifecycle and controller methods are async by contract even when a body does not await.
      "@typescript-eslint/require-await": "off",
      // Decorated classes (modules, DTOs) are often empty or only carry fields.
      "@typescript-eslint/no-extraneous-class": "off",
    },
  },
  { files: ["eslint.config.js"], ...tseslint.configs.disableTypeChecked },
);
