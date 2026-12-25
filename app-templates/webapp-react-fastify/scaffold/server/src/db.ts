import { mkdirSync } from "node:fs";
import { join } from "node:path";

// The database: SQLite by default, PostgreSQL when DATABASE_URL names one. With no DATABASE_URL (unset or empty) the
// data is in $DATA_DIR/app.db (DATA_DIR defaults to .run/data), created on first use: the app runs with no setup.
// DATABASE_URL=postgres://... (docker compose sets it) uses PostgreSQL through `pg`.
//
// Queries are always parameterised and written once for both: db.query("select * from t where id = $1", [id]).
// On SQLite `$1` is bound as `?1`; both return { rows }. Write SQL both understand (see migrations/001_init.sql).
export type Row = Record<string, unknown>;
export type Db = { query: (text: string, params?: unknown[]) => Promise<{ rows: Row[] }> };
export type Database = Db & {
  kind: "sqlite" | "postgres";
  /** Runs a script of several statements with no parameters (a migration). */
  exec: (sql: string) => Promise<void>;
  end: () => Promise<void>;
};

export function databaseUrl(env: NodeJS.ProcessEnv = process.env): string {
  return (env.DATABASE_URL ?? "").trim();
}

export function sqlitePath(env: NodeJS.ProcessEnv = process.env): string {
  const dir = (env.DATA_DIR ?? "").trim() || join(process.cwd(), ".run", "data");
  return join(dir, "app.db");
}

// SQLite binds numbers, strings, bigints, null and bytes: a boolean is 0/1, a date its ISO string, an object JSON.
function sqliteValue(v: unknown): null | number | bigint | string | Uint8Array {
  if (v === undefined || v === null) return null;
  if (typeof v === "boolean") return v ? 1 : 0;
  if (v instanceof Date) return v.toISOString();
  if (typeof v === "number" || typeof v === "bigint" || typeof v === "string" || v instanceof Uint8Array) return v;
  return JSON.stringify(v);
}

export async function createDb(url = databaseUrl()): Promise<Database> {
  if (/^postgres(ql)?:/i.test(url)) {
    const { default: pg } = await import("pg");
    const pool = new pg.Pool({ connectionString: url });
    return {
      kind: "postgres",
      query: async (text, params) => ({ rows: (await pool.query(text, params)).rows }),
      exec: async (sql) => void (await pool.query(sql)),
      end: () => pool.end(),
    };
  }
  if (url) throw new Error(`DATABASE_URL must be a postgres:// URL, or empty for SQLite in $DATA_DIR (it is ${url})`);
  const { DatabaseSync } = await import("node:sqlite");
  const file = sqlitePath();
  mkdirSync(join(file, ".."), { recursive: true });
  const db = new DatabaseSync(file);
  db.exec("pragma journal_mode = wal; pragma foreign_keys = on; pragma busy_timeout = 5000");
  return {
    kind: "sqlite",
    query: async (text, params = []) => {
      const stmt = db.prepare(text.replace(/\$(\d+)/g, "?$1"));
      const values = params.map(sqliteValue);
      if (stmt.columns().length > 0) return { rows: stmt.all(...values) as Row[] };
      stmt.run(...values);
      return { rows: [] };
    },
    exec: async (sql) => db.exec(sql),
    end: async () => db.close(),
  };
}
