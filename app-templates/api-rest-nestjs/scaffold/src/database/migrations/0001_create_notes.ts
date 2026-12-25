import { type Kysely, sql } from "kysely";

// 0001: the notes table. Each later change to the schema is a new numbered file, listed in ./index.ts; an applied
// migration is never edited. It runs on SQLite and PostgreSQL alike: the app makes the id (a UUID) and created_at
// (an ISO 8601 time), so no default needs a function only one of them has (gen_random_uuid(), now()).

export async function up(db: Kysely<unknown>): Promise<void> {
  await db.schema
    .createTable("notes")
    .addColumn("id", "text", (c) => c.primaryKey())
    .addColumn("title", "text", (c) => c.notNull().check(sql`length(title) between 1 and 200`))
    .addColumn("body", "text", (c) => c.notNull().defaultTo(""))
    .addColumn("created_at", "timestamptz", (c) => c.notNull())
    .execute();
  await db.schema.createIndex("notes_created_at_idx").on("notes").expression(sql`created_at desc, id desc`).execute();
}

export async function down(db: Kysely<unknown>): Promise<void> {
  await db.schema.dropTable("notes").execute();
}
