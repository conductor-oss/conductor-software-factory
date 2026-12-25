package store_test

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"example.com/app/internal/store"
)

// Every store test runs on both databases the service supports: SQLite always (a fresh file in a temporary folder),
// and PostgreSQL when DATABASE_URL names one (scripts/with-postgres.sh exports it; scripts/check.sh runs the tests
// under it when PostgreSQL is installed, and says so when it is not).
func eachDB(t *testing.T, test func(t *testing.T, db *store.DB)) {
	t.Helper()
	t.Run(store.SQLite, func(t *testing.T) {
		db, err := store.Open("", t.TempDir())
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = db.Close() })
		migrate(t, db)
		test(t, db)
	})
	t.Run(store.Postgres, func(t *testing.T) {
		url := os.Getenv("DATABASE_URL")
		if !strings.HasPrefix(url, "postgres") {
			t.Skip("DATABASE_URL names no PostgreSQL: run under scripts/with-postgres.sh")
		}
		db, err := store.Open(url, "")
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = db.Close() })
		migrate(t, db)
		if _, err := db.ExecContext(context.Background(), `truncate notes restart identity`); err != nil {
			t.Fatal(err)
		}
		test(t, db)
	})
}

func migrate(t *testing.T, db *store.DB) {
	t.Helper()
	if _, err := store.Migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
}

func TestWithNoDatabaseURLTheDataIsASQLiteFileInTheDataFolder(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "data")
	db, err := store.Open("", dir)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	if _, err := store.Migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	head, err := os.ReadFile(filepath.Join(dir, "app.db"))
	if err != nil || len(head) < 16 || string(head[:16]) != "SQLite format 3\x00" {
		t.Fatalf("app.db: %v", err)
	}
}

func TestMigratingTwiceAppliesEachFileOnce(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		again, err := store.Migrate(context.Background(), db)
		if err != nil {
			t.Fatal(err)
		}
		if len(again) != 0 {
			t.Fatalf("re-applied %v", again)
		}
	})
}

func TestANoteIsStoredAndReadBack(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		ctx := context.Background()
		notes := store.Notes{DB: db}
		n, err := notes.Insert(ctx, "Groceries", "milk eggs")
		if err != nil {
			t.Fatal(err)
		}
		got, err := notes.Get(ctx, n.ID)
		if err != nil {
			t.Fatal(err)
		}
		if n.ID == 0 || got.Title != "Groceries" || got.Body != "milk eggs" || !got.CreateTime.Equal(n.CreateTime) {
			t.Fatalf("read back %+v, inserted %+v", got, n)
		}
	})
}

func TestAMissingNoteIsNotFound(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		if _, err := (store.Notes{DB: db}).Get(context.Background(), 999); !errors.Is(err, store.ErrNotFound) {
			t.Fatalf("got %v", err)
		}
	})
}

func TestListingIsNewestFirstAndStartsBeforeTheCursor(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		ctx := context.Background()
		notes := store.Notes{DB: db}
		for _, title := range []string{"one", "two", "three"} {
			if _, err := notes.Insert(ctx, title, ""); err != nil {
				t.Fatal(err)
			}
		}
		all, err := notes.List(ctx, 10, 0)
		if err != nil || len(all) != 3 || all[0].Title != "three" {
			t.Fatalf("all %+v %v", all, err)
		}
		rest, err := notes.List(ctx, 10, all[0].ID)
		if err != nil || len(rest) != 2 || rest[0].Title != "two" {
			t.Fatalf("rest %+v %v", rest, err)
		}
	})
}

func TestTheSchemaRefusesAnEmptyTitle(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		if _, err := (store.Notes{DB: db}).Insert(context.Background(), "", ""); err == nil {
			t.Fatal("an empty title was stored")
		}
	})
}
