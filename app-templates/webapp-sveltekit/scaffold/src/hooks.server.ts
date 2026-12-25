import type { HandleServerError, ServerInit } from "@sveltejs/kit/hooks";
import { loadDotEnv } from "#lib/server/env";
import { errorFields, log } from "#lib/server/log";
import { migrate } from "#lib/server/migrate";

// .env for local runs (vite dev does not put it in process.env); in production the environment is the config.
loadDotEnv();

// Before the first request: the migrations not applied yet. With no DATABASE_URL this creates the SQLite file in
// $DATA_DIR on first start, so ./start.sh needs no setup; on PostgreSQL it brings the schema up to date.
export const init: ServerInit = async () => {
  await migrate();
};

// An unexpected error is logged as JSON and shown as a plain message: no internals reach the page.
export const handleError: HandleServerError = ({ error, event, kind }) => {
  if (kind === "app") return error;
  const status = kind === "unknown" ? 500 : error.status;
  if (status !== 404) log.error("request failed", { route: event.route.id, status, ...errorFields(error) });
  return { message: status === 404 ? "Not found." : "Something went wrong on our side." };
};
