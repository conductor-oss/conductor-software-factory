-- The notes table, for PostgreSQL (DATABASE_URL); ../sqlite/V2__notes.sql is its SQLite twin. Each later schema change
-- is a new V<n>__name.sql in both folders; an applied file is never edited (Flyway checks each applied file's
-- checksum at start and refuses to run when one changed).
create table notes (
  id         bigint generated always as identity primary key,
  title      text        not null check (char_length(title) between 1 and 200),
  body       text        not null default '' check (char_length(body) <= 10000),
  word_count integer,
  created_at timestamptz not null default now()
);
