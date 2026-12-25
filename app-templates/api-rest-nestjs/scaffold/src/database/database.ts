import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { type ColumnType, Kysely, PostgresDialect, type SqliteDatabase, SqliteDialect } from "kysely";
import pg from "pg";

// The tables as Kysely sees them: a query that names a column that does not exist, or passes the wrong type, does
// not compile. Kept in step with src/database/migrations. The app makes ids (UUIDs) and times (ISO 8601) itself, so
// the same schema works on SQLite and PostgreSQL; PostgreSQL reads a timestamptz back as a Date, SQLite as text.
export interface NotesTable {
  id: string;
  title: string;
  body: ColumnType<string, string | undefined, string>;
  created_at: ColumnType<Date | string, string, never>;
}

export interface Database {
  notes: NotesTable;
}

/** The injection token of the Kysely instance. */
export const KYSELY = Symbol("KYSELY");

/** Where the data lives: PostgreSQL when DATABASE_URL is set, else SQLite at $DATA_DIR/app.db. */
export type DatabaseTarget = { databaseUrl?: string | undefined; dataDir: string };

export const sqliteFile = (target: DatabaseTarget): string => join(target.dataDir, "app.db");

export function createKysely(target: DatabaseTarget): Kysely<Database> {
  if (target.databaseUrl) {
    return new Kysely<Database>({ dialect: new PostgresDialect({ pool: new pg.Pool({ connectionString: target.databaseUrl }) }) });
  }
  return new Kysely<Database>({ dialect: new SqliteDialect({ database: nodeSqlite(sqliteFile(target)) }) });
}

// node:sqlite (built into Node, no native module to build) in the shape Kysely's SqliteDialect expects: it was made
// for better-sqlite3, whose statements take the parameters as one array and say whether they return rows.
type Bindable = string | number | bigint | null | Uint8Array;
const bindable = (v: unknown): Bindable =>
  v instanceof Date ? v.toISOString() : typeof v === "boolean" ? Number(v) : v === undefined ? null : (v as Bindable);

function nodeSqlite(file: string): SqliteDatabase {
  mkdirSync(dirname(file), { recursive: true });
  const db = new DatabaseSync(file);
  db.exec("pragma journal_mode = wal; pragma foreign_keys = on");
  return {
    close: () => db.close(),
    prepare: (text: string) => {
      const stmt = db.prepare(text);
      const args = (params: ReadonlyArray<unknown>) => params.map(bindable);
      return {
        reader: stmt.columns().length > 0,
        all: (params: ReadonlyArray<unknown>) => stmt.all(...args(params)),
        run: (params: ReadonlyArray<unknown>) => stmt.run(...args(params)),
        iterate: (params: ReadonlyArray<unknown>) => stmt.iterate(...args(params)),
      };
    },
  };
}
