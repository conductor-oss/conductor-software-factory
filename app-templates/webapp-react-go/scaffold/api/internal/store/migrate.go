package store

import (
	"context"
	"database/sql"
	"embed"
	"fmt"
	"io/fs"
	"sort"
	"strings"
)

//go:embed migrations/*.sql
var migrations embed.FS

// migrateLock is the PostgreSQL advisory lock key the migrator holds, so two instances starting together apply each
// file once. SQLite needs none: the store holds its only connection, and a write locks the whole file.
const migrateLock = 72_610_001

// Migrate applies, in name order, every migration in migrations/ not yet recorded in schema_migrations. A migration is
// 0001_name.sql (both dialects) or a pair 0001_name.postgres.sql and 0001_name.sqlite.sql (where the SQL differs);
// it is recorded as 0001_name. Each runs in its own transaction with its record, so a failed one leaves nothing
// half-applied and is retried at the next start.
func Migrate(ctx context.Context, db *DB) ([]string, error) {
	files, err := plan(db.Dialect)
	if err != nil {
		return nil, err
	}
	conn, err := db.Conn(ctx)
	if err != nil {
		return nil, err
	}
	defer func() { _ = conn.Close() }()
	if db.Dialect == Postgres {
		if _, err := conn.ExecContext(ctx, `select pg_advisory_lock($1)`, migrateLock); err != nil {
			return nil, err
		}
		defer func() {
			_, _ = conn.ExecContext(context.WithoutCancel(ctx), `select pg_advisory_unlock($1)`, migrateLock)
		}()
	}
	if _, err := conn.ExecContext(ctx, `create table if not exists schema_migrations (
		name text primary key, applied_at timestamp not null default current_timestamp)`); err != nil {
		return nil, err
	}
	var applied []string
	for _, m := range files {
		sqlText, err := migrations.ReadFile(m.path)
		if err != nil {
			return applied, err
		}
		done, err := applyOne(ctx, conn, m.name, string(sqlText))
		if err != nil {
			return applied, fmt.Errorf("migration %s: %w", m.path, err)
		}
		if done {
			applied = append(applied, m.name)
		}
	}
	return applied, nil
}

type migration struct{ name, path string }

// plan lists the migrations for a dialect in order: its own file where there is one, else the shared one.
func plan(dialect string) ([]migration, error) {
	paths, err := fs.Glob(migrations, "migrations/*.sql")
	if err != nil {
		return nil, err
	}
	chosen := map[string]string{}
	for _, p := range paths {
		base := strings.TrimSuffix(strings.TrimPrefix(p, "migrations/"), ".sql")
		name, d, dialectSpecific := strings.Cut(base, ".")
		switch {
		case !dialectSpecific:
			if _, ok := chosen[name]; !ok {
				chosen[name] = p
			}
		case d == dialect:
			chosen[name] = p
		case d != Postgres && d != SQLite:
			return nil, fmt.Errorf("migration %s: the dialect %q is neither %s nor %s", p, d, Postgres, SQLite)
		}
	}
	out := make([]migration, 0, len(chosen))
	for name, p := range chosen {
		out = append(out, migration{name, p})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].name < out[j].name })
	return out, nil
}

func applyOne(ctx context.Context, conn *sql.Conn, name, sqlText string) (bool, error) {
	tx, err := conn.BeginTx(ctx, nil)
	if err != nil {
		return false, err
	}
	defer func() { _ = tx.Rollback() }()
	res, err := tx.ExecContext(ctx, `insert into schema_migrations (name) values ($1) on conflict do nothing`, name)
	if err != nil {
		return false, err
	}
	if n, err := res.RowsAffected(); err != nil || n == 0 {
		return false, err
	}
	if _, err := tx.ExecContext(ctx, sqlText); err != nil {
		return false, err
	}
	return true, tx.Commit()
}
