package conductor_test

import (
	"context"
	"io"
	"log/slog"
	"testing"

	"example.com/app/internal/conductor"
	"example.com/app/internal/domain"
	"example.com/app/internal/domain/domaintest"
)

func TestTheCountWordsTaskIndexesTheNoteNamedInItsInput(t *testing.T) {
	repo := domaintest.NewRepo()
	notes := &domain.Notes{Repo: repo, Log: slog.New(slog.NewTextHandler(io.Discard, nil))}
	n, _ := notes.Create(context.Background(), domain.NewNote{Title: "t", Body: "one two three"})
	// JSON numbers arrive as float64, as they do from Conductor.
	out, err := conductor.CountWords(notes)(context.Background(), map[string]any{"noteId": float64(n.ID)})
	if err != nil || out["wordCount"] != 3 {
		t.Fatalf("out %v err %v", out, err)
	}
}

func TestTheCountWordsTaskFailsOnAMissingNoteId(t *testing.T) {
	notes := &domain.Notes{Repo: domaintest.NewRepo(), Log: slog.New(slog.NewTextHandler(io.Discard, nil))}
	if _, err := conductor.CountWords(notes)(context.Background(), map[string]any{}); err == nil {
		t.Fatal("no error")
	}
}
