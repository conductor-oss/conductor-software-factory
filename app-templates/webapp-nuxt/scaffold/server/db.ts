import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import type { DatabaseSync } from "node:sqlite";
import pg from "pg";

// The database, created on first use (a build or a test that never queries needs none). Two engines behind one
// shape, so the store's explicit SQL runs on both:
// - with no DATABASE_URL (unset or empty): SQLite in $DATA_DIR/app.db (DATA_DIR defaults to .run/data), through
//   Node's built-in node:sqlite. No setup: the file is created on first use and the server migrates it when it starts
//   (server/plugins/migrate.ts).
// - DATABASE_URL=postgres://...: PostgreSQL through a `pg` pool (docker compose sets it).
// Queries are always parameterised with $1, $2 ... (rewritten to ?1, ?2 for SQLite); a result is { rows, rowCount }.
export type Row = Record<string, unknown>;
export type QueryResult<R> = { rows: R[]; rowCount: number };
export type Db = { query: <R extends Row = Row>(text: string, params?: unknown[]) => Promise<QueryResult<R>> };
export type OwnedDb = Db & { engine: "sqlite" | "postgres"; exec: (sql: string) => Promise<void>; end: () => Promise<void> };

/** Where SQLite keeps its file when DATABASE_URL is not set. */
export const sqlitePath = (dataDir = process.env.DATA_DIR || join(".run", "data")) => resolve(dataDir, "app.db");

/** `connections`: the pool's size on PostgreSQL; the migrations take 1, so begin and commit share a connection. */
export function createDb(url = process.env.DATABASE_URL, connections = 10): OwnedDb {
  return url && /^postgres(ql)?:/.test(url) ? postgres(url, connections) : sqlite(sqlitePath());
}

function postgres(url: string, max: number): OwnedDb {
  const pool = new pg.Pool({ connectionString: url, max });
  return {
    engine: "postgres",
    query: async <R extends Row>(text: string, params: unknown[] = []) => {
      const r = await pool.query(text, params);
      return { rows: r.rows as R[], rowCount: r.rowCount ?? 0 };
    },
    exec: async (sql) => { await pool.query(sql); },
    end: () => pool.end(),
  };
}

// SQLite binds strings, numbers, bigints, null and bytes: a Date is stored as its ISO text, a boolean as 1 or 0.
const bindable = (v: unknown) =>
  v === undefined ? null : v instanceof Date ? v.toISOString() : typeof v === "boolean" ? (v ? 1 : 0) : v;

function sqlite(file: string): OwnedDb {
  mkdirSync(resolve(file, ".."), { recursive: true });
  // Taken from the runtime rather than imported, so no bundler (Nitro's, Vite's) tries to resolve node:sqlite.
  const { DatabaseSync: Sqlite } = process.getBuiltinModule("node:sqlite") as typeof import("node:sqlite");
  const db: DatabaseSync = new Sqlite(file);
  db.exec("pragma journal_mode = wal; pragma foreign_keys = on; pragma busy_timeout = 5000");
  return {
    engine: "sqlite",
    query: async <R extends Row>(text: string, params: unknown[] = []) => {
      const stmt = db.prepare(text.replace(/\$(\d+)/g, "?$1"));
      const args = params.map(bindable) as never[];
      if (stmt.columns().length > 0) {
        const rows = stmt.all(...args) as R[];
        return { rows, rowCount: rows.length };
      }
      const r = stmt.run(...args);
      return { rows: [], rowCount: Number(r.changes) };
    },
    exec: async (sql) => { db.exec(sql); },
    end: async () => { db.close(); },
  };
}

let shared: OwnedDb | undefined;

/** The process's one database. */
export function getDb(): Db {
  shared ??= createDb();
  return shared;
}
