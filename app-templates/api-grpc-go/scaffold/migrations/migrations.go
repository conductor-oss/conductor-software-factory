// Package migrations holds the schema: numbered SQL files, embedded into the binary and applied at start by
// store.Migrate. A migration is 0001_name.sql (both databases run it) or a pair 0001_name.postgres.sql and
// 0001_name.sqlite.sql where the SQL differs. An applied file is never edited; the next change is the next number.
package migrations

import "embed"

// FS is every migration file.
//
//go:embed *.sql
var FS embed.FS
