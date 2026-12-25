// The server's logger: one JSON object per line on stdout (stderr for errors), so a log shipper reads fields, not
// prose. Server code logs through this, never console.log; nothing logs a secret or a note's body.
type Level = "info" | "warn" | "error";

function write(level: Level, msg: string, fields: Record<string, unknown> = {}) {
  const line = JSON.stringify({ time: new Date().toISOString(), level, msg, ...fields });
  (level === "error" ? process.stderr : process.stdout).write(`${line}\n`);
}

export const log = {
  info: (msg: string, fields?: Record<string, unknown>) => write("info", msg, fields),
  warn: (msg: string, fields?: Record<string, unknown>) => write("warn", msg, fields),
  error: (msg: string, fields?: Record<string, unknown>) => write("error", msg, fields),
};

export const errorFields = (e: unknown) =>
  e instanceof Error ? { error: e.message, stack: e.stack } : { error: String(e) };
