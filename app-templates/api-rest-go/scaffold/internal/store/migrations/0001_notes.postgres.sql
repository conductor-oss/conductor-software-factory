-- The notes table, on PostgreSQL. Its SQLite twin is 0001_notes.sqlite.sql: a migration has one file per dialect only
-- where the SQL differs (here identity columns and timestamptz), else one 0002_name.sql both run. An applied file is
-- never edited: the migrator records each migration it applied by name (0001_notes) and never applies it again.
create table notes (
  id         bigint generated always as identity primary key,
  title      text        not null check (char_length(title) between 1 and 200),
  body       text        not null default '' check (char_length(body) <= 10000),
  word_count integer,
  created_at timestamptz not null
);
