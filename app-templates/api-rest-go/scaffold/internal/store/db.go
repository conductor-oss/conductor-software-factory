// Package store is the service's persistence: database/sql over SQLite by default (modernc.org/sqlite, pure Go, a
// file under DATA_DIR that needs no setup) or PostgreSQL when DATABASE_URL names one (pgx's database/sql driver). It
// is the only package with SQL, and every statement binds its values as parameters ($1, $2: both dialects read them).
package store

import (
	"context"
	"database/sql"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	_ "github.com/jackc/pgx/v5/stdlib" // registers the "pgx" driver
	_ "modernc.org/sqlite"             // registers the "sqlite" driver
)

// The dialects the store speaks.
const (
	Postgres = "postgres"
	SQLite   = "sqlite"
)

// DB is the database and the dialect it speaks.
type DB struct {
	*sql.DB
	Dialect string
}

// Open opens the database databaseURL names: postgres:// or postgresql:// is PostgreSQL; sqlite:<path> or file:<path>
// is that SQLite file; empty is SQLite at <dataDir>/app.db, the folder created if it is missing.
func Open(databaseURL, dataDir string) (*DB, error) {
	switch {
	case strings.HasPrefix(databaseURL, "postgres://"), strings.HasPrefix(databaseURL, "postgresql://"):
		db, err := sql.Open("pgx", databaseURL)
		if err != nil {
			return nil, err
		}
		return &DB{DB: db, Dialect: Postgres}, nil
	case databaseURL == "", strings.HasPrefix(databaseURL, "sqlite:"), strings.HasPrefix(databaseURL, "file:"):
		path := strings.TrimPrefix(strings.TrimPrefix(strings.TrimPrefix(databaseURL, "sqlite:"), "file:"), "//")
		if path == "" {
			path = filepath.Join(dataDir, "app.db")
		}
		path, _, _ = strings.Cut(path, "?")
		if err := os.MkdirAll(filepath.Dir(path), 0o750); err != nil {
			return nil, err
		}
		db, err := sql.Open("sqlite", "file:"+path+"?_pragma=foreign_keys(1)&_pragma=journal_mode(WAL)")
		if err != nil {
			return nil, err
		}
		// SQLite takes one writer at a time: one connection serialises the service's statements instead of failing
		// the second writer with SQLITE_BUSY.
		db.SetMaxOpenConns(1)
		return &DB{DB: db, Dialect: SQLite}, nil
	default:
		return nil, fmt.Errorf("DATABASE_URL: %q is neither postgres://... nor sqlite:<path>", redact(databaseURL))
	}
}

// Ping answers whether the database takes queries (the readiness probe).
func (db *DB) Ping(ctx context.Context) error {
	return db.PingContext(ctx)
}

// redact drops the credentials of a URL, so an error never carries a password.
func redact(u string) string {
	if at := strings.LastIndex(u, "@"); at >= 0 {
		if scheme := strings.Index(u, "://"); scheme >= 0 && scheme < at {
			return u[:scheme+3] + "…" + u[at:]
		}
	}
	return u
}
