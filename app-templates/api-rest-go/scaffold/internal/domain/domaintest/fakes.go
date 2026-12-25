// Package domaintest holds in-memory stand-ins for the domain's ports, for tests only. Production code never imports
// it: the service's store is internal/store (SQLite or PostgreSQL).
package domaintest

import (
	"context"
	"sort"
	"sync"
	"time"

	"example.com/app/internal/domain"
)

// Repo is an in-memory domain.Repository.
type Repo struct {
	mu    sync.Mutex
	next  int64
	notes map[int64]domain.Note
}

// NewRepo returns an empty Repo.
func NewRepo() *Repo { return &Repo{notes: map[int64]domain.Note{}} }

func (r *Repo) Insert(_ context.Context, n domain.NewNote) (domain.Note, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.next++
	note := domain.Note{ID: r.next, Title: n.Title, Body: n.Body, CreatedAt: time.Now().UTC()}
	r.notes[note.ID] = note
	return note, nil
}

func (r *Repo) Get(_ context.Context, id int64) (domain.Note, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	n, ok := r.notes[id]
	if !ok {
		return domain.Note{}, domain.ErrNotFound
	}
	return n, nil
}

func (r *Repo) List(_ context.Context, limit int, before *int64) ([]domain.Note, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	var out []domain.Note
	for _, n := range r.notes {
		if before == nil || n.ID < *before {
			out = append(out, n)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ID > out[j].ID })
	if len(out) > limit {
		out = out[:limit]
	}
	return out, nil
}

func (r *Repo) SetWordCount(_ context.Context, id int64, words int) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	n, ok := r.notes[id]
	if !ok {
		return domain.ErrNotFound
	}
	n.WordCount = &words
	r.notes[id] = n
	return nil
}

// Started is one workflow start that Workflows recorded.
type Started struct {
	Name  string
	Input map[string]any
}

// Workflows is a domain.Workflows that records each start, or fails every start with Err.
type Workflows struct {
	mu      sync.Mutex
	Started []Started
	Err     error
}

func (f *Workflows) Start(_ context.Context, name string, input map[string]any) (string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.Err != nil {
		return "", f.Err
	}
	f.Started = append(f.Started, Started{name, input})
	return "wf-1", nil
}
