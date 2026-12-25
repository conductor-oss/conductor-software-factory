import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";
import { seed } from "./handlers";
import { server } from "./server";

// Every request a test makes must have a handler: an unhandled one fails the test instead of reaching a network.
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  cleanup();
  server.resetHandlers();
  seed();
});
afterAll(() => server.close());
