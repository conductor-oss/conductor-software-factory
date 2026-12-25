import { readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { conductorSettings, databaseTarget, levelsFrom, validateEnv } from "../../src/config/env.js";
import { migrations } from "../../src/database/migrations/index.js";

const env = { DATABASE_URL: "postgres://app@localhost/app", CONDUCTOR_SERVER_URL: "http://localhost:8080/api" };

describe("the environment schema", () => {
  it("needs no setting at all: SQLite under DATA_DIR, API_PORT 18190, the local Conductor", () => {
    const read = validateEnv({});
    expect(read).toMatchObject({ API_PORT: 18190, HOST: "0.0.0.0", LOG_LEVEL: "log", DATABASE_URL: "", DATA_DIR: ".run/data" });
    expect(databaseTarget(read)).toEqual({ dataDir: ".run/data" });
    expect(conductorSettings({ ...read, CONDUCTOR_AUTH_KEY: " " })).toEqual({ serverUrl: "http://localhost:8080/api" });
  });

  it("reads every setting it is given, PostgreSQL by DATABASE_URL, and converts the port to a number", () => {
    const read = validateEnv({ ...env, API_PORT: "18555", DATA_DIR: "/tmp/d" });
    expect(read).toMatchObject({ API_PORT: 18555, ...env });
    expect(databaseTarget(read)).toEqual({ databaseUrl: env.DATABASE_URL, dataDir: "/tmp/d" });
    expect(databaseTarget(validateEnv({ DATABASE_URL: "", DATA_DIR: "/tmp/d" }))).toEqual({ dataDir: "/tmp/d" });
  });

  it("stops the start when a value is out of range or DATABASE_URL is not PostgreSQL", () => {
    expect(() => validateEnv({ DATABASE_URL: "mysql://x" })).toThrow(/DATABASE_URL/);
    expect(() => validateEnv({ ...env, API_PORT: "70000" })).toThrow(/API_PORT/);
    expect(() => validateEnv({ ...env, LOG_LEVEL: "loud" })).toThrow(/LOG_LEVEL/);
  });

  it("logs at the configured level and above", () => {
    expect(levelsFrom("warn")).toEqual(["fatal", "error", "warn"]);
  });
});

describe("the migrations", () => {
  it("lists every numbered migration file in order, so none is skipped", () => {
    const dir = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "src", "database", "migrations");
    const files = readdirSync(dir).filter((f) => /^\d{4}_.+\.ts$/.test(f)).map((f) => f.replace(/\.ts$/, "")).sort();
    expect(Object.keys(migrations)).toEqual(files);
  });
});
