package domain_test

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"strings"
	"testing"

	"example.com/app/internal/domain"
	"example.com/app/internal/domain/domaintest"
)

func service(wf domain.Workflows) (*domain.Notes, *domaintest.Repo) {
	repo := domaintest.NewRepo()
	return &domain.Notes{Repo: repo, Workflows: wf, Log: slog.New(slog.NewTextHandler(io.Discard, nil))}, repo
}

func TestANoteWithoutATitleIsRefused(t *testing.T) {
	s, _ := service(nil)
	_, err := s.Create(context.Background(), domain.NewNote{Title: "   ", Body: "x"})
	var v *domain.ValidationError
	if !errors.As(err, &v) || v.Field != "title" {
		t.Fatalf("got %v", err)
	}
}

func TestATitleLongerThanTheLimitIsRefused(t *testing.T) {
	s, _ := service(nil)
	_, err := s.Create(context.Background(), domain.NewNote{Title: strings.Repeat("a", domain.MaxTitle+1)})
	var v *domain.ValidationError
	if !errors.As(err, &v) || v.Field != "title" {
		t.Fatalf("got %v", err)
	}
}

func TestCreatingANoteTrimsItsTitleAndStartsItsIndexingWorkflow(t *testing.T) {
	wf := &domaintest.Workflows{}
	s, _ := service(wf)
	n, err := s.Create(context.Background(), domain.NewNote{Title: "  Groceries ", Body: "milk eggs"})
	if err != nil {
		t.Fatal(err)
	}
	if n.Title != "Groceries" {
		t.Fatalf("title %q", n.Title)
	}
	if len(wf.Started) != 1 || wf.Started[0].Name != domain.IndexWorkflow || wf.Started[0].Input["noteId"] != n.ID {
		t.Fatalf("started %+v", wf.Started)
	}
}

func TestANoteIsStillCreatedWhenItsWorkflowCannotStart(t *testing.T) {
	s, repo := service(&domaintest.Workflows{Err: errors.New("connection refused")})
	n, err := s.Create(context.Background(), domain.NewNote{Title: "Kept"})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := repo.Get(context.Background(), n.ID); err != nil {
		t.Fatalf("note not stored: %v", err)
	}
}

func TestListingPagesNewestFirstWithACursorToTheNextPage(t *testing.T) {
	s, _ := service(nil)
	for _, title := range []string{"one", "two", "three"} {
		if _, err := s.Create(context.Background(), domain.NewNote{Title: title}); err != nil {
			t.Fatal(err)
		}
	}
	first, err := s.List(context.Background(), 2, nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(first.Items) != 2 || first.Items[0].Title != "three" || first.Next == nil {
		t.Fatalf("first page %+v", first)
	}
	second, err := s.List(context.Background(), 2, first.Next)
	if err != nil {
		t.Fatal(err)
	}
	if len(second.Items) != 1 || second.Items[0].Title != "one" || second.Next != nil {
		t.Fatalf("second page %+v", second)
	}
}

func TestAPageLimitOutsideOneToOneHundredIsRefused(t *testing.T) {
	s, _ := service(nil)
	for _, limit := range []int{0, domain.MaxPage + 1} {
		if _, err := s.List(context.Background(), limit, nil); err == nil {
			t.Fatalf("limit %d accepted", limit)
		}
	}
}

func TestIndexingCountsTheWordsOfTheBodyAndStoresTheCount(t *testing.T) {
	s, repo := service(nil)
	n, _ := s.Create(context.Background(), domain.NewNote{Title: "t", Body: "  the quick\nbrown\tfox "})
	words, err := s.Index(context.Background(), n.ID)
	if err != nil || words != 4 {
		t.Fatalf("words %d err %v", words, err)
	}
	stored, _ := repo.Get(context.Background(), n.ID)
	if stored.WordCount == nil || *stored.WordCount != 4 {
		t.Fatalf("stored %+v", stored.WordCount)
	}
}

func TestIndexingAMissingNoteIsNotFound(t *testing.T) {
	s, _ := service(nil)
	if _, err := s.Index(context.Background(), 42); !errors.Is(err, domain.ErrNotFound) {
		t.Fatalf("got %v", err)
	}
}
