import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { migrate } from "../../../scripts/migrate";
import { createDb } from "../db";
import { notesStore } from "./notes";

// Against a real database, both engines the app runs on (scripts/check.sh runs both):
// `npm run test:db` on SQLite in a fresh DATA_DIR, and `sh scripts/with-postgres.sh npm run test:db` on PostgreSQL.
const url = process.env.DATABASE_URL || undefined;
if (!url) process.env.DATA_DIR = mkdtempSync(join(tmpdir(), "notes-db-"));
const db = createDb(url);
const store = notesStore(db);

beforeAll(async () => {
  await migrate(url);
});
afterAll(() => db.end());

describe(`the notes store on ${db.engine}`, () => {
  it("applies the migrations once: a second run applies nothing", async () => {
    expect(await migrate(url)).toEqual([]);
  });

  it("creates, reads and lists notes, newest first", async () => {
    const a = await store.create({ title: "First", body: "" });
    const b = await store.create({ title: "Second", body: "Text." });
    expect(await store.get(a.id)).toEqual(a);
    const listed = (await store.list(10)).map((n) => n.id);
    expect(listed.indexOf(b.id)).toBeLessThan(listed.indexOf(a.id));
    expect(await store.list(1)).toHaveLength(1);
  });

  it("records the workflow and the summary", async () => {
    const n = await store.create({ title: "To sum", body: "One. Two." });
    await store.setWorkflow(n.id, "wf-9");
    expect(await store.setSummary(n.id, "One.")).toBe(true);
    expect(await store.get(n.id)).toMatchObject({ workflowId: "wf-9", summary: "One." });
  });

  it("keeps a value that would be SQL as data", async () => {
    const n = await store.create({ title: "x'); drop table notes; --", body: "" });
    expect((await store.get(n.id))?.title).toBe("x'); drop table notes; --");
  });

  it("refuses a title the schema does not allow", async () => {
    await expect(store.create({ title: "", body: "" })).rejects.toThrow();
  });
});
