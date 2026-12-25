import { defineConfig, devices } from "@playwright/test";

// The end-to-end smoke (e2e/), against a running app with its database and Conductor: start it (`npm run build &&
// npm run start`, or ./start.sh), then `npm run e2e`. It needs a browser (`npx playwright install chromium`), so scripts/check.sh
// does not run it. A test runs until it finishes: no test or assertion deadline.
export default defineConfig({
  testDir: "e2e",
  timeout: 0,
  expect: { timeout: 0 },
  use: { baseURL: process.env.E2E_BASE_URL ?? `http://127.0.0.1:${process.env.WEB_PORT ?? 18130}` },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
