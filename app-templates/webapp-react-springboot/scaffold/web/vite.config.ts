/// <reference types="vitest/config" />
// The front end's dev server and build. In development (./start.sh) Vite serves the app on WEB_PORT and proxies the
// API's routes to the Spring Boot API on API_PORT, so the page and the API share one origin, as they do behind nginx
// in the image (nginx.conf.template).
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const api = `http://127.0.0.1:${process.env.API_PORT ?? "18201"}`;
const web = { host: "127.0.0.1", port: Number(process.env.WEB_PORT ?? "18200"), strictPort: true,
  proxy: { "/api": api, "/actuator": api } };

export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  plugins: [react()],
  server: web,
  preview: web,
  test: { environment: "node" },
});
