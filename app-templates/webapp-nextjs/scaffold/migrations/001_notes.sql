-- 001: notes. A migration is never edited once applied; a change to the schema is the next numbered file.
-- It runs on SQLite (the default) and PostgreSQL (DATABASE_URL) alike: portable types, the id made by the app,
-- created_at an ISO-8601 UTC timestamp the app writes (it sorts by time as text on SQLite).
create table notes (
  id          text primary key,
  title       text not null check (length(title) between 1 and 200),
  body        text not null default '' check (length(body) <= 10000),
  summary     text,
  workflow_id text,
  created_at  text not null
);

create index notes_created_at on notes (created_at desc, id desc);
