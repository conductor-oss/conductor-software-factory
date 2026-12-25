/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server (./start.sh) listens on WEB_PORT and sends the API's paths to the API on API_PORT, so the page and
// the API share one origin, as they do behind the web image's nginx (web/nginx.conf.template).
const api = `http://127.0.0.1:${process.env.API_PORT ?? "18171"}`;
const proxy = { "/api": api, "/healthz": api, "/readyz": api };

export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  plugins: [react()],
  server: { host: "127.0.0.1", port: Number(process.env.WEB_PORT ?? "18170"), strictPort: true, proxy },
  preview: { host: "127.0.0.1", port: Number(process.env.WEB_PORT ?? "18170"), strictPort: true, proxy },
  test: { environment: "node" },
});
