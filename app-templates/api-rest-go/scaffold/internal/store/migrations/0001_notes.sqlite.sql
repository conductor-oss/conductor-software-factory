-- The notes table, on SQLite: the same columns and rules as 0001_notes.postgres.sql in SQLite's dialect. An applied
-- file is never edited; the next change is a new numbered file.
create table notes (
  id         integer   primary key autoincrement,
  title      text      not null check (length(title) between 1 and 200),
  body       text      not null default '' check (length(body) <= 10000),
  word_count integer,
  created_at timestamp not null
);
