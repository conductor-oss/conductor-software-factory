import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { DatabaseSync, type SQLInputValue } from "node:sqlite";
import pg from "pg";

// The database: SQLite by default, PostgreSQL when DATABASE_URL says so.
// - No DATABASE_URL (unset or empty): a SQLite file, $DATA_DIR/app.db (DATA_DIR defaults to .run/data), through
//   Node's built-in node:sqlite. Nothing to install or set up: ./start.sh creates and migrates it on first start.
// - DATABASE_URL=postgres://...: a pg pool (docker compose sets it). `sqlite:<path>` names another SQLite file.
// The store writes one SQL for both: parameters are $1, $2 (rewritten to ?1, ?2 for SQLite), and the migrations
// keep to what both databases accept (migrations/). Queries are always parameterised.
export type Rows<R> = { rows: R[]; rowCount: number | null };
export type Db = { query: <R = Record<string, unknown>>(text: string, params?: unknown[]) => Promise<Rows<R>> };
export type Database = Db & {
  kind: "sqlite" | "postgres";
  /** Runs `fn` in one transaction on one connection: committed when it returns, rolled back when it throws. */
  transaction: <T>(fn: (tx: Db & { exec: (sql: string) => Promise<void> }) => Promise<T>) => Promise<T>;
  end: () => Promise<void>;
};

/** Where the SQLite file is when DATABASE_URL names none. */
export const sqlitePath = () => join(process.env.DATA_DIR || join(".run", "data"), "app.db");

export function createDb(url = process.env.DATABASE_URL): Database {
  if (url && /^postgres(ql)?:/.test(url)) return postgres(url);
  if (url && !url.startsWith("sqlite:")) throw new Error(`DATABASE_URL must be postgres://... or sqlite:<path>, not ${url}`);
  return sqlite(url ? url.slice("sqlite:".length) : sqlitePath());
}

function postgres(url: string): Database {
  const pool = new pg.Pool({ connectionString: url });
  const over = (c: pg.Pool | pg.PoolClient): Db => ({
    query: async <R>(text: string, params?: unknown[]) => {
      const r = await c.query(text, params);
      return { rows: r.rows as R[], rowCount: r.rowCount };
    },
  });
  return {
    kind: "postgres",
    ...over(pool),
    async transaction(fn) {
      const client = await pool.connect();
      try {
        await client.query("begin");
        const out = await fn({ ...over(client), exec: async (sql) => void (await client.query(sql)) });
        await client.query("commit");
        return out;
      } catch (e) {
        await client.query("rollback");
        throw e;
      } finally {
        client.release();
      }
    },
    end: () => pool.end(),
  };
}

// SQLite takes numbers, strings, bigints, null and bytes: a boolean is 1 or 0, a Date its ISO string.
const bind = (v: unknown): SQLInputValue =>
  v === undefined ? null : typeof v === "boolean" ? (v ? 1 : 0) : v instanceof Date ? v.toISOString() : (v as SQLInputValue);

function sqlite(file: string): Database {
  if (file !== ":memory:") mkdirSync(dirname(file), { recursive: true });
  const db = new DatabaseSync(file);
  // WAL lets the web server and the worker read while the other writes; a writer waits for the lock, not fails.
  db.exec("pragma journal_mode = wal; pragma busy_timeout = 5000; pragma foreign_keys = on");
  const self: Db = {
    query: async <R>(text: string, params: unknown[] = []) => {
      const stmt = db.prepare(text.replace(/\$(\d+)/g, "?$1"));
      const args = params.map(bind);
      if (stmt.columns().length > 0) {
        const rows = stmt.all(...args) as R[];
        return { rows, rowCount: rows.length };
      }
      const r = stmt.run(...args);
      return { rows: [], rowCount: Number(r.changes) };
    },
  };
  return {
    kind: "sqlite",
    ...self,
    async transaction(fn) {
      db.exec("begin");
      try {
        const out = await fn({ ...self, exec: async (sql) => db.exec(sql) });
        db.exec("commit");
        return out;
      } catch (e) {
        db.exec("rollback");
        throw e;
      }
    },
    end: async () => db.close(),
  };
}

let shared: Database | undefined;

/** The process's one database. */
export function getDb(): Database {
  shared ??= createDb();
  return shared;
}
