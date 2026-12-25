package service

import (
	"context"
	"io"
	"log/slog"
	"net"
	"testing"

	notesv1 "example.com/app/gen/notes/v1"
	"example.com/app/internal/store"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
	"google.golang.org/grpc/test/bufconn"
)

// notesClient serves NotesService over an in-memory connection, on a real store: SQLite in a temporary folder.
func notesClient(t *testing.T) notesv1.NotesServiceClient {
	t.Helper()
	db, err := store.Open("", t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = db.Close() })
	if _, err := store.Migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	lis := bufconn.Listen(1 << 20)
	srv := grpc.NewServer()
	notesv1.RegisterNotesServiceServer(srv, Notes{Repo: store.Notes{DB: db}, Log: slog.New(slog.NewTextHandler(io.Discard, nil))})
	go func() { _ = srv.Serve(lis) }()
	t.Cleanup(srv.Stop)
	conn, err := grpc.NewClient("passthrough:///bufnet",
		grpc.WithContextDialer(func(context.Context, string) (net.Conn, error) { return lis.Dial() }),
		grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	return notesv1.NewNotesServiceClient(conn)
}

func TestACreatedNoteIsReadBackByItsID(t *testing.T) {
	c := notesClient(t)
	ctx := context.Background()
	created, err := c.CreateNote(ctx, &notesv1.CreateNoteRequest{Title: "  Groceries ", Body: "milk eggs"})
	if err != nil {
		t.Fatal(err)
	}
	got, err := c.GetNote(ctx, &notesv1.GetNoteRequest{Id: created.GetId()})
	if err != nil {
		t.Fatal(err)
	}
	if got.GetTitle() != "Groceries" || got.GetBody() != "milk eggs" || got.GetCreateTime() == nil {
		t.Fatalf("got %v", got)
	}
}

func TestANoteWithoutATitleIsAnInvalidArgument(t *testing.T) {
	_, err := notesClient(t).CreateNote(context.Background(), &notesv1.CreateNoteRequest{Title: " "})
	if status.Code(err) != codes.InvalidArgument {
		t.Fatalf("got %v", err)
	}
}

func TestAMissingNoteIsNotFound(t *testing.T) {
	_, err := notesClient(t).GetNote(context.Background(), &notesv1.GetNoteRequest{Id: 42})
	if status.Code(err) != codes.NotFound {
		t.Fatalf("got %v", err)
	}
}

func TestListingPagesNewestFirstWithACursor(t *testing.T) {
	c := notesClient(t)
	ctx := context.Background()
	for _, title := range []string{"one", "two", "three"} {
		if _, err := c.CreateNote(ctx, &notesv1.CreateNoteRequest{Title: title}); err != nil {
			t.Fatal(err)
		}
	}
	first, err := c.ListNotes(ctx, &notesv1.ListNotesRequest{Limit: 2})
	if err != nil || len(first.GetNotes()) != 2 || first.GetNotes()[0].GetTitle() != "three" || first.GetNextBefore() == 0 {
		t.Fatalf("first page %v %v", first, err)
	}
	rest, err := c.ListNotes(ctx, &notesv1.ListNotesRequest{Limit: 2, Before: first.GetNextBefore()})
	if err != nil || len(rest.GetNotes()) != 1 || rest.GetNotes()[0].GetTitle() != "one" || rest.GetNextBefore() != 0 {
		t.Fatalf("last page %v %v", rest, err)
	}
	if _, err := c.ListNotes(ctx, &notesv1.ListNotesRequest{Limit: 101}); status.Code(err) != codes.InvalidArgument {
		t.Fatalf("limit 101: %v", err)
	}
}
