// Package domain holds the service's rules: what a note is and what may be done with one. It knows no HTTP and no
// SQL; it reaches storage and workflows through the interfaces below.
package domain

import (
	"context"
	"errors"
	"log/slog"
	"strings"
	"time"
	"unicode/utf8"
)

// The limits of a note, in characters.
const (
	MaxTitle = 200
	MaxBody  = 10000
	MaxPage  = 100
)

// IndexWorkflow is the Conductor workflow started for every new note (workflows/notes_indexing.json).
const IndexWorkflow = "notes_indexing"

// ErrNotFound is returned when no note has the id asked for.
var ErrNotFound = errors.New("note not found")

// ValidationError names the field that broke a rule and the rule.
type ValidationError struct {
	Field   string
	Message string
}

func (e *ValidationError) Error() string { return e.Field + ": " + e.Message }

// Note is one note. WordCount is nil until the indexing workflow has counted it.
type Note struct {
	ID        int64     `json:"id"`
	Title     string    `json:"title"`
	Body      string    `json:"body"`
	WordCount *int      `json:"wordCount"`
	CreatedAt time.Time `json:"createdAt"`
}

// NewNote is what a caller sends to create a note.
type NewNote struct {
	Title string `json:"title"`
	Body  string `json:"body"`
}

// Page is one page of notes, newest first; Next is the cursor for the page after it, nil on the last page.
type Page struct {
	Items []Note `json:"items"`
	Next  *int64 `json:"next"`
}

// Repository stores notes (internal/store).
type Repository interface {
	Insert(ctx context.Context, n NewNote) (Note, error)
	Get(ctx context.Context, id int64) (Note, error)
	List(ctx context.Context, limit int, before *int64) ([]Note, error)
	SetWordCount(ctx context.Context, id int64, words int) error
}

// Workflows starts Conductor workflows (internal/conductor).
type Workflows interface {
	Start(ctx context.Context, name string, input map[string]any) (string, error)
}

// Notes is the notes service.
type Notes struct {
	Repo      Repository
	Workflows Workflows // nil when CONDUCTOR_SERVER_URL is not set
	Log       *slog.Logger
}

// Validate trims a new note and checks it against the rules.
func Validate(n NewNote) (NewNote, error) {
	n.Title = strings.TrimSpace(n.Title)
	if n.Title == "" {
		return n, &ValidationError{"title", "is required"}
	}
	if utf8.RuneCountInString(n.Title) > MaxTitle {
		return n, &ValidationError{"title", "is longer than 200 characters"}
	}
	if utf8.RuneCountInString(n.Body) > MaxBody {
		return n, &ValidationError{"body", "is longer than 10000 characters"}
	}
	return n, nil
}

// Create stores a note and starts its indexing workflow. The note is created even when Conductor cannot be reached:
// the failure is logged with the note's id, and the note keeps a null wordCount until it is indexed.
func (s *Notes) Create(ctx context.Context, n NewNote) (Note, error) {
	n, err := Validate(n)
	if err != nil {
		return Note{}, err
	}
	note, err := s.Repo.Insert(ctx, n)
	if err != nil {
		return Note{}, err
	}
	if s.Workflows != nil {
		id, err := s.Workflows.Start(ctx, IndexWorkflow, map[string]any{"noteId": note.ID})
		if err != nil {
			s.Log.Error("indexing workflow not started", "noteId", note.ID, "err", err)
		} else {
			s.Log.Info("indexing workflow started", "noteId", note.ID, "workflowId", id)
		}
	}
	return note, nil
}

// Get returns one note, or ErrNotFound.
func (s *Notes) Get(ctx context.Context, id int64) (Note, error) {
	return s.Repo.Get(ctx, id)
}

// List returns a page of notes, newest first, starting after the cursor.
func (s *Notes) List(ctx context.Context, limit int, before *int64) (Page, error) {
	if limit < 1 || limit > MaxPage {
		return Page{}, &ValidationError{"limit", "must be between 1 and 100"}
	}
	notes, err := s.Repo.List(ctx, limit+1, before)
	if err != nil {
		return Page{}, err
	}
	page := Page{Items: notes}
	if len(notes) > limit {
		page.Items = notes[:limit]
		next := page.Items[limit-1].ID
		page.Next = &next
	}
	if page.Items == nil {
		page.Items = []Note{}
	}
	return page, nil
}

// CountWords is the rule the indexing workflow applies: words are runs of non-space characters.
func CountWords(body string) int {
	return len(strings.Fields(body))
}

// Index counts a note's words and stores the count. It is the work of the notes_count_words task.
func (s *Notes) Index(ctx context.Context, id int64) (int, error) {
	note, err := s.Repo.Get(ctx, id)
	if err != nil {
		return 0, err
	}
	words := CountWords(note.Body)
	if err := s.Repo.SetWordCount(ctx, id, words); err != nil {
		return 0, err
	}
	return words, nil
}
