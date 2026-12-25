import type { NextConfig } from "next";

// `standalone` output: the Docker image runs .next/standalone/server.js with no node_modules beside it.
// Lint is the strict TypeScript check (`npm run typecheck`, and `next build` type-checks too).
const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  eslint: { ignoreDuringBuilds: true },
};

export default config;
