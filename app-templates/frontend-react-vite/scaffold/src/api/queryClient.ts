import { QueryClient } from "@tanstack/react-query";
import { ApiError } from "./client";

// The one QueryClient. A refused request (4xx: not found, invalid) is an answer, not a blip, so only a network or
// server failure is retried, twice. Tests pass { retry: false } to see a failure at once.
const retry = (count: number, e: unknown) => count < 2 && !(e instanceof ApiError && e.status >= 400 && e.status < 500);

export function makeQueryClient(options: { retry?: false } = {}) {
  return new QueryClient({ defaultOptions: { queries: { retry: options.retry ?? retry } } });
}
