-- The first migration. Each later change to the schema is a new numbered file; an applied file is never edited.
-- Migrations run on SQLite (the default) and PostgreSQL (DATABASE_URL): text, integer, real and timestamp columns,
-- `default CURRENT_TIMESTAMP`, ids and JSON made in the app (no now(), serial, gen_random_uuid() or jsonb operators).
create table if not exists app_settings (
  key text primary key,
  value text not null,
  updated_at timestamp not null default CURRENT_TIMESTAMP
);
