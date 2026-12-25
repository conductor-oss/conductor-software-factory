package store_test

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"example.com/app/internal/domain"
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
	head := make([]byte, 16)
	f, err := os.Open(filepath.Join(dir, "app.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = f.Close() }()
	if _, err := f.Read(head); err != nil || string(head) != "SQLite format 3\x00" {
		t.Fatalf("app.db starts %q (%v)", head, err)
	}
}

func TestADatabaseURLThatIsNeitherPostgresNorSQLiteIsRefusedWithoutItsPassword(t *testing.T) {
	_, err := store.Open("mysql://app:secret@db/app", "")
	if err == nil || strings.Contains(err.Error(), "secret") {
		t.Fatalf("got %v", err)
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

func TestANoteIsStoredReadBackAndCounted(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		ctx := context.Background()
		notes := store.Notes{DB: db}
		n, err := notes.Insert(ctx, domain.NewNote{Title: "Groceries", Body: "milk eggs"})
		if err != nil {
			t.Fatal(err)
		}
		if n.ID == 0 || n.WordCount != nil || n.CreatedAt.IsZero() {
			t.Fatalf("inserted %+v", n)
		}
		if err := notes.SetWordCount(ctx, n.ID, 2); err != nil {
			t.Fatal(err)
		}
		got, err := notes.Get(ctx, n.ID)
		if err != nil {
			t.Fatal(err)
		}
		if got.Title != "Groceries" || got.WordCount == nil || *got.WordCount != 2 || !got.CreatedAt.Equal(n.CreatedAt) {
			t.Fatalf("read back %+v, inserted %+v", got, n)
		}
	})
}

func TestAMissingNoteIsNotFound(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		notes := store.Notes{DB: db}
		if _, err := notes.Get(context.Background(), 999); !errors.Is(err, domain.ErrNotFound) {
			t.Fatalf("got %v", err)
		}
		if err := notes.SetWordCount(context.Background(), 999, 1); !errors.Is(err, domain.ErrNotFound) {
			t.Fatalf("got %v", err)
		}
	})
}

func TestListingIsNewestFirstAndStartsBeforeTheCursor(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		ctx := context.Background()
		notes := store.Notes{DB: db}
		for _, title := range []string{"one", "two", "three"} {
			if _, err := notes.Insert(ctx, domain.NewNote{Title: title}); err != nil {
				t.Fatal(err)
			}
		}
		all, err := notes.List(ctx, 10, nil)
		if err != nil {
			t.Fatal(err)
		}
		if len(all) != 3 || all[0].Title != "three" {
			t.Fatalf("all %+v", all)
		}
		before := all[0].ID
		rest, err := notes.List(ctx, 10, &before)
		if err != nil {
			t.Fatal(err)
		}
		if len(rest) != 2 || rest[0].Title != "two" {
			t.Fatalf("rest %+v", rest)
		}
	})
}

func TestTheSchemaRefusesATitleTheDomainWouldRefuse(t *testing.T) {
	eachDB(t, func(t *testing.T, db *store.DB) {
		notes := store.Notes{DB: db}
		if _, err := notes.Insert(context.Background(), domain.NewNote{Title: ""}); err == nil {
			t.Fatal("an empty title was stored")
		}
		if _, err := notes.Insert(context.Background(), domain.NewNote{Title: strings.Repeat("x", 201)}); err == nil {
			t.Fatal("a 201-character title was stored")
		}
	})
}
