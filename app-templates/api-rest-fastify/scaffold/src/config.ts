import { join } from "node:path";
import { pino, type Logger } from "pino";
import type { DatabaseTarget } from "./store/db.js";

// Every setting the service reads, from the environment, once, checked at start. Nothing else reads process.env:
// a setting read deep in the code is a setting nobody can find, and a missing one should stop the start, not a request.
export type Config = {
  port: number;
  host: string;
  logLevel: string;
  /** SQLite at $DATA_DIR/app.db unless DATABASE_URL names a PostgreSQL. */
  database: DatabaseTarget;
  conductor: { serverUrl: string; keyId?: string; keySecret?: string };
};

export class ConfigError extends Error {}

/** API_PORT's default: in 18000-19999, where nothing a developer runs already listens. */
export const DEFAULT_PORT = 18180;
/** The Conductor CLI's local server (`conductor server start`). */
export const DEFAULT_CONDUCTOR = "http://localhost:8080/api";

export function loadConfig(env: NodeJS.ProcessEnv = process.env): Config {
  const port = Number(env.API_PORT?.trim() || DEFAULT_PORT);
  if (!Number.isInteger(port) || port < 0 || port > 65535) throw new ConfigError(`API_PORT is not a port: ${env.API_PORT}`);
  const databaseUrl = env.DATABASE_URL?.trim();
  if (databaseUrl && !/^postgres(ql)?:\/\//.test(databaseUrl)) {
    throw new ConfigError("DATABASE_URL is not a postgres:// URL (leave it empty for SQLite under DATA_DIR)");
  }
  const keyId = env.CONDUCTOR_AUTH_KEY?.trim();
  const keySecret = env.CONDUCTOR_AUTH_SECRET?.trim();
  return {
    port,
    host: env.HOST?.trim() || "0.0.0.0",
    logLevel: env.LOG_LEVEL?.trim() || "info",
    database: databaseUrl
      ? { databaseUrl, sqliteFile: "" }
      : { sqliteFile: join(env.DATA_DIR?.trim() || join(".run", "data"), "app.db") },
    conductor: {
      serverUrl: env.CONDUCTOR_SERVER_URL?.trim() || DEFAULT_CONDUCTOR,
      ...(keyId ? { keyId } : {}),
      ...(keySecret ? { keySecret } : {}),
    },
  };
}

// The one logger: pino JSON on stdout, the authorization header and anything named like a secret redacted.
export function createLogger(level: string): Logger {
  return pino({
    level,
    redact: ["req.headers.authorization", "req.headers.cookie", "*.password", "*.secret", "*.keySecret"],
  });
}
