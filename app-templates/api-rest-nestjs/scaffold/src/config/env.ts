import { plainToInstance } from "class-transformer";
import { IsIn, IsInt, IsOptional, IsString, Matches, Max, Min, validateSync } from "class-validator";
import type { DatabaseTarget } from "../database/database.js";

// Every setting the service reads, as a schema checked once at start (ConfigModule's `validate`, and the CLI entries'
// own call): a missing or bad value stops the start instead of failing a request later. Code reads settings through
// ConfigService<Env, true>, never process.env.

export const LOG_LEVELS = ["fatal", "error", "warn", "log", "debug", "verbose"] as const;
export type LogLevelName = (typeof LOG_LEVELS)[number];

export class Env {
  /** Where the HTTP process listens: in 18000-19999, where nothing a developer runs already listens. */
  @IsOptional() @IsInt() @Min(0) @Max(65535) API_PORT: number = 18190;
  @IsOptional() @IsString() HOST: string = "0.0.0.0";
  @IsOptional() @IsIn(LOG_LEVELS) LOG_LEVEL: LogLevelName = "log";
  /** Empty: SQLite at $DATA_DIR/app.db, created and migrated on first start. postgres://...: that PostgreSQL. */
  @IsOptional() @IsString() @Matches(/^(postgres(ql)?:\/\/.+)?$/, { message: "DATABASE_URL is a postgres:// URL, or empty for SQLite" })
  DATABASE_URL: string = "";
  @IsOptional() @IsString() DATA_DIR: string = ".run/data";
  /** The Conductor CLI's local server (`conductor server start`) unless set. */
  @IsOptional() @IsString() CONDUCTOR_SERVER_URL: string = "http://localhost:8080/api";
  @IsOptional() @IsString() CONDUCTOR_AUTH_KEY?: string;
  @IsOptional() @IsString() CONDUCTOR_AUTH_SECRET?: string;
}

export function validateEnv(raw: Record<string, unknown>): Env {
  const env = plainToInstance(Env, raw, { enableImplicitConversion: true });
  const errors = validateSync(env);
  if (errors.length) {
    const said = errors.map((e) => `${e.property}: ${Object.values(e.constraints ?? {}).join(", ")}`).join("; ");
    throw new Error(`the environment is not valid (see .env.example): ${said}`);
  }
  return env;
}

/** Where the data lives: PostgreSQL when DATABASE_URL is set, else SQLite under DATA_DIR. */
export function databaseTarget(env: Pick<Env, "DATABASE_URL" | "DATA_DIR">): DatabaseTarget {
  const databaseUrl = env.DATABASE_URL.trim();
  return { ...(databaseUrl ? { databaseUrl } : {}), dataDir: env.DATA_DIR.trim() || ".run/data" };
}

/** The levels Nest's logger prints at and above the configured one. */
export function levelsFrom(level: LogLevelName): LogLevelName[] {
  return LOG_LEVELS.slice(0, LOG_LEVELS.indexOf(level) + 1);
}

/** The Conductor client's settings, without empty keys. */
export function conductorSettings(
  env: Pick<Env, "CONDUCTOR_SERVER_URL" | "CONDUCTOR_AUTH_KEY" | "CONDUCTOR_AUTH_SECRET">,
): { serverUrl: string; keyId?: string; keySecret?: string } {
  return {
    serverUrl: env.CONDUCTOR_SERVER_URL,
    ...(env.CONDUCTOR_AUTH_KEY?.trim() ? { keyId: env.CONDUCTOR_AUTH_KEY.trim() } : {}),
    ...(env.CONDUCTOR_AUTH_SECRET?.trim() ? { keySecret: env.CONDUCTOR_AUTH_SECRET.trim() } : {}),
  };
}
