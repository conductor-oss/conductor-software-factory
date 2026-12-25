import { mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { DatabaseSync } from "node:sqlite";
import pg from "pg";

// The database: SQLite by default (a file under DATA_DIR, nothing to set up), PostgreSQL when DATABASE_URL names one.
// Every query is explicit SQL with bound parameters written for PostgreSQL ($1, $2, ...); on SQLite they are bound
// as ?1, ?2, ... so the same SQL runs on both. Rows come back as plain objects from both.

export type Row = Record<string, unknown>;

export type Db = {
  query<R extends Row = Row>(text: string, params?: unknown[]): Promise<{ rows: R[] }>;
};

export type Database = Db & {
  readonly dialect: "sqlite" | "postgres";
  /** Runs a script of several statements (a migration) with no parameters. */
  exec(script: string): Promise<void>;
  /** Runs `fn` in one transaction on one connection: committed when it returns, rolled back when it throws. */
  transaction<T>(fn: (tx: Db & { exec(script: string): Promise<void> }) => Promise<T>): Promise<T>;
  ping(): Promise<void>;
  end(): Promise<void>;
};

/** Where the data lives: DATABASE_URL (postgres://...) when set, else SQLite at `sqliteFile`. */
export type DatabaseTarget = { databaseUrl?: string | undefined; sqliteFile: string };

export function openDatabase(target: DatabaseTarget): Database {
  return target.databaseUrl ? postgres(target.databaseUrl) : sqlite(target.sqliteFile);
}

function postgres(connectionString: string): Database {
  const pool = new pg.Pool({ connectionString });
  const on = (c: pg.Pool | pg.PoolClient) => ({
    query: async <R extends Row>(text: string, params?: unknown[]) => ({ rows: (await c.query(text, params)).rows as R[] }),
    exec: async (script: string) => {
      await c.query(script);
    },
  });
  return {
    dialect: "postgres",
    ...on(pool),
    transaction: async (fn) => {
      const client = await pool.connect();
      try {
        await client.query("begin");
        const result = await fn(on(client));
        await client.query("commit");
        return result;
      } catch (err) {
        await client.query("rollback");
        throw err;
      } finally {
        client.release();
      }
    },
    ping: async () => {
      await pool.query("select 1");
    },
    end: () => pool.end(),
  };
}

// $1 -> ?1 outside quoted text: SQLite binds ?NNN by position, so a parameter used twice is bound once, as in pg.
const toSqlite = (text: string) => text.replace(/('(?:[^']|'')*')|\$(\d+)/g, (m, quoted: string | undefined, n: string) => quoted ?? `?${n}`);

// node:sqlite binds numbers, strings, bigints, buffers and null; a Date or boolean is stored as pg would read it back.
const bindable = (v: unknown) => (v instanceof Date ? v.toISOString() : typeof v === "boolean" ? Number(v) : (v ?? null));

function sqlite(file: string): Database {
  mkdirSync(dirname(file), { recursive: true });
  const db = new DatabaseSync(file);
  db.exec("pragma journal_mode = wal; pragma foreign_keys = on");
  const conn = {
    query: <R extends Row>(text: string, params: unknown[] = []) => {
      const stmt = db.prepare(toSqlite(text));
      const values = params.map(bindable) as (string | number | null)[];
      return Promise.resolve({ rows: (stmt.columns().length ? stmt.all(...values) : (stmt.run(...values), [])) as R[] });
    },
    exec: (script: string) => {
      db.exec(script);
      return Promise.resolve();
    },
  };
  // One connection, so a transaction runs alone: the next one waits until it is over.
  let queue: Promise<unknown> = Promise.resolve();
  return {
    dialect: "sqlite",
    ...conn,
    transaction: <T>(fn: (tx: typeof conn) => Promise<T>): Promise<T> => {
      const run = queue.then(async () => {
        db.exec("begin");
        try {
          const result = await fn(conn);
          db.exec("commit");
          return result;
        } catch (err) {
          db.exec("rollback");
          throw err;
        }
      });
      queue = run.catch(() => undefined);
      return run;
    },
    ping: () => {
      db.prepare("select 1").get();
      return Promise.resolve();
    },
    end: () => {
      db.close();
      return Promise.resolve();
    },
  };
}
