/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Both ports are variables (.env.example; start.sh exports them): WEB_PORT is this server's, API_PORT the Go API's,
// to which /api and the health probes are forwarded, so the page calls the API on its own origin.
const webPort = Number(process.env.WEB_PORT || 18120);
const api = `http://127.0.0.1:${process.env.API_PORT || 18100}`;
const proxy = { "/api": api, "/healthz": api, "/readyz": api };

export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  plugins: [react()],
  server: { host: "127.0.0.1", port: webPort, strictPort: true, proxy },
  preview: { host: "127.0.0.1", port: webPort, strictPort: true, proxy },
  test: { environment: "node" },
});
