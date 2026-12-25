-- The notes table, for SQLite (the default database); ../postgresql/V2__notes.sql is its PostgreSQL twin. Times are
-- ISO-8601 text in UTC, which persistence.JdbcNoteStore reads back as an OffsetDateTime.
create table notes (
  id         integer primary key autoincrement,
  title      text    not null check (length(title) between 1 and 200),
  body       text    not null default '' check (length(body) <= 10000),
  word_count integer,
  created_at text    not null default (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
