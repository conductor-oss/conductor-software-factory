-- The first migration, for PostgreSQL (DATABASE_URL). Its SQLite twin is ../sqlite/V1__init.sql: each schema change
-- is a new V<n>__name.sql in BOTH folders, with the same version and name; an applied file is never edited.
create table if not exists app_settings (
  key text primary key,
  value jsonb not null,
  updated_at timestamptz not null default now()
);
