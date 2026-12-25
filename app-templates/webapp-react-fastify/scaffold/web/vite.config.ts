import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server's port comes from the command line (`./start.sh` passes WEB_PORT); it sends /api and /healthz to
// the API on API_PORT. Both are variables in .env.example: no port is fixed here.
const api = `http://127.0.0.1:${process.env.API_PORT || "18100"}`;

export default defineConfig({
  cacheDir: process.env.FACTORY_VITE_CACHE_ROOT ? `${process.env.FACTORY_VITE_CACHE_ROOT}/${process.pid}` : undefined,
  plugins: [react()],
  server: { proxy: { "/api": api, "/healthz": api, "/readyz": api } },
  test: { environment: "node" },
});
