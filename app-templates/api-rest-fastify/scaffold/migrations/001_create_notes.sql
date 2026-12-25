-- 001: the notes table. Each later change to the schema is a new numbered file; an applied file is never edited.
-- The same file runs on SQLite and PostgreSQL: the app makes the id (a UUID) and created_at (an ISO 8601 time).
create table notes (
  id text primary key,
  title text not null check (length(title) between 1 and 200),
  body text not null default '',
  created_at timestamptz not null
);

create index notes_created_at_idx on notes (created_at desc, id desc);
