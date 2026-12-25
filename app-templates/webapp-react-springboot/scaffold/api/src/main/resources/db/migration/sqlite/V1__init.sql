-- The first migration, for SQLite (the default database). Its PostgreSQL twin is ../postgresql/V1__init.sql: each
-- schema change is a new V<n>__name.sql in BOTH folders, with the same version and name; an applied file is never
-- edited.
create table if not exists app_settings (
  key        text primary key,
  value      text not null check (json_valid(value)),
  updated_at text not null default (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
