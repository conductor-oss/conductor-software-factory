import { describe, expect, it } from "vitest";
import { buildApp } from "../src/app.js";

describe("the API", () => {
  it("answers /healthz while the process runs", async () => {
    const res = await buildApp().inject({ method: "GET", url: "/healthz" });
    expect(res.statusCode).toBe(200);
    expect(res.json()).toEqual({ status: "ok" });
  });

  it("is not ready without a database, and says so in the error shape", async () => {
    const res = await buildApp().inject({ method: "GET", url: "/readyz" });
    expect(res.statusCode).toBe(503);
    expect(res.json().error.code).toBe("no_database");
  });

  it("is ready when the database answers", async () => {
    const db = { query: async () => ({ rows: [] }) as never };
    const res = await buildApp({ db }).inject({ method: "GET", url: "/readyz" });
    expect(res.statusCode).toBe(200);
  });
});

describe("the status the first screen shows", () => {
  it("names the database and the migrations applied", async () => {
    const db = { query: async () => ({ rows: [{ name: "001_init.sql" }] }) };
    const res = await buildApp({ db, database: "sqlite" }).inject({ method: "GET", url: "/api/status" });
    expect(res.statusCode).toBe(200);
    expect(res.json()).toEqual({ status: "ok", database: "sqlite", migrations: ["001_init.sql"] });
  });

  it("answers 503 in the error shape without a database", async () => {
    const res = await buildApp().inject({ method: "GET", url: "/api/status" });
    expect(res.statusCode).toBe(503);
    expect(res.json().error.code).toBe("no_database");
  });
});
