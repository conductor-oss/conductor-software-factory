package service

import (
	"context"
	"errors"
	"log/slog"
	"strings"
	"unicode/utf8"

	notesv1 "example.com/app/gen/notes/v1"
	"example.com/app/internal/store"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/types/known/timestamppb"
)

// NotesRepository stores notes (internal/store.Notes).
type NotesRepository interface {
	Insert(ctx context.Context, title, body string) (store.Note, error)
	Get(ctx context.Context, id int64) (store.Note, error)
	List(ctx context.Context, limit int, before int64) ([]store.Note, error)
}

// Notes implements notes.v1.NotesService: the rules of a note, its errors as gRPC status codes.
type Notes struct {
	notesv1.UnimplementedNotesServiceServer
	Repo NotesRepository
	Log  *slog.Logger
}

func (s Notes) CreateNote(ctx context.Context, req *notesv1.CreateNoteRequest) (*notesv1.Note, error) {
	title := strings.TrimSpace(req.GetTitle())
	switch {
	case title == "":
		return nil, status.Error(codes.InvalidArgument, "title is required")
	case utf8.RuneCountInString(title) > 200:
		return nil, status.Error(codes.InvalidArgument, "title is longer than 200 characters")
	case utf8.RuneCountInString(req.GetBody()) > 10000:
		return nil, status.Error(codes.InvalidArgument, "body is longer than 10000 characters")
	}
	n, err := s.Repo.Insert(ctx, title, req.GetBody())
	if err != nil {
		return nil, s.internal(ctx, err)
	}
	return toProto(n), nil
}

func (s Notes) GetNote(ctx context.Context, req *notesv1.GetNoteRequest) (*notesv1.Note, error) {
	n, err := s.Repo.Get(ctx, req.GetId())
	if errors.Is(err, store.ErrNotFound) {
		return nil, status.Errorf(codes.NotFound, "no note has the id %d", req.GetId())
	}
	if err != nil {
		return nil, s.internal(ctx, err)
	}
	return toProto(n), nil
}

func (s Notes) ListNotes(ctx context.Context, req *notesv1.ListNotesRequest) (*notesv1.ListNotesResponse, error) {
	limit := int(req.GetLimit())
	if limit == 0 {
		limit = 20
	}
	if limit < 1 || limit > 100 {
		return nil, status.Error(codes.InvalidArgument, "limit must be between 1 and 100")
	}
	notes, err := s.Repo.List(ctx, limit+1, req.GetBefore())
	if err != nil {
		return nil, s.internal(ctx, err)
	}
	res := &notesv1.ListNotesResponse{}
	if len(notes) > limit {
		notes = notes[:limit]
		res.NextBefore = notes[limit-1].ID
	}
	for _, n := range notes {
		res.Notes = append(res.Notes, toProto(n))
	}
	return res, nil
}

func toProto(n store.Note) *notesv1.Note {
	return &notesv1.Note{Id: n.ID, Title: n.Title, Body: n.Body, CreateTime: timestamppb.New(n.CreateTime)}
}

// internal is the status of an unexpected error: a cancelled or expired call keeps its own code; anything else is
// INTERNAL, its cause logged here and never sent to the caller.
func (s Notes) internal(ctx context.Context, err error) error {
	if ctx.Err() != nil {
		return status.FromContextError(ctx.Err()).Err()
	}
	s.Log.ErrorContext(ctx, "call failed", "err", err)
	return status.Error(codes.Internal, "the call could not be completed")
}
