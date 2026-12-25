import adapter from "@sveltejs/adapter-node";
import { vitePreprocess } from "@sveltejs/vite-plugin-svelte";

/** @type {import('@sveltejs/kit').Config} */
export default {
  preprocess: vitePreprocess(),
  kit: {
    // adapter-node: `npm run build` writes build/, `node build` serves it (PORT, ORIGIN from the environment).
    adapter: adapter(),
    // The migrate and register scripts are type-checked with the app.
    typescript: { config: (config) => void config.include.push("../scripts/**/*.ts") },
  },
};
