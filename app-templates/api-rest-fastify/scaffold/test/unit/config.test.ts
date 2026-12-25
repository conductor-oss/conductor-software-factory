import { describe, expect, it } from "vitest";
import { ConfigError, loadConfig } from "../../src/config.js";

describe("the config", () => {
  it("needs no setting at all: SQLite under DATA_DIR, API_PORT 18180, the local Conductor", () => {
    expect(loadConfig({})).toEqual({
      port: 18180,
      host: "0.0.0.0",
      logLevel: "info",
      database: { sqliteFile: ".run/data/app.db" },
      conductor: { serverUrl: "http://localhost:8080/api" },
    });
    expect(loadConfig({ DATA_DIR: "/tmp/d", DATABASE_URL: "" }).database).toEqual({ sqliteFile: "/tmp/d/app.db" });
  });

  it("uses PostgreSQL when DATABASE_URL names one, and the port API_PORT gives", () => {
    const config = loadConfig({ DATABASE_URL: "postgres://app@localhost/app", API_PORT: "18555" });
    expect(config.database.databaseUrl).toBe("postgres://app@localhost/app");
    expect(config.port).toBe(18555);
  });

  it("stops the start when a port is not a port or DATABASE_URL is not PostgreSQL", () => {
    expect(() => loadConfig({ API_PORT: "http" })).toThrow(/API_PORT/);
    expect(() => loadConfig({ DATABASE_URL: "mysql://x" })).toThrow(ConfigError);
  });
});
