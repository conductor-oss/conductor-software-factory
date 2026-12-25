-- The notes table, on PostgreSQL. Its SQLite twin is 0001_notes.sqlite.sql (identity columns and timestamptz differ).
create table notes (
  id          bigint generated always as identity primary key,
  title       text        not null check (char_length(title) between 1 and 200),
  body        text        not null default '' check (char_length(body) <= 10000),
  create_time timestamptz not null
);
