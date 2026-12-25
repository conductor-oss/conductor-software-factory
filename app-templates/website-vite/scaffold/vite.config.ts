import { defineConfig } from "vite";
import { resolve } from "node:path";

// Every page of the site: a new page is a new .html file at the top level, added here and to public/sitemap.xml.
export const pages = { index: "index.html", about: "about.html" };

// The dev server and the preview listen on WEB_PORT (default 18170, .env.example), never on a port a developer's
// machine already uses.
const webPort = Number(process.env.WEB_PORT || 18170);

export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  server: { port: webPort, strictPort: true, host: "127.0.0.1" },
  preview: { port: webPort, strictPort: true, host: "127.0.0.1" },
  build: {
    rollupOptions: { input: Object.fromEntries(Object.entries(pages).map(([k, v]) => [k, resolve(__dirname, v)])) },
  },
});
