// Package http is the transport: routes, request decoding, responses and problem details. It holds no rules (those
// are in internal/domain) and no SQL (internal/store). Every route here is in api/openapi.yaml.
package http

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"strconv"
	"time"

	"example.com/app/internal/domain"
)

// maxBody is the largest request body read, in bytes: a size limit, not a deadline.
const maxBody = 1 << 20

// Handler serves the API.
type Handler struct {
	Notes *domain.Notes
	// Ready answers whether the service can take traffic (the database answers); /readyz reports it.
	Ready func(ctx context.Context) error
	Log   *slog.Logger
}

// Routes returns the service's router: Go 1.22 method and path patterns on the standard library's ServeMux.
func (h *Handler) Routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", h.health)
	mux.HandleFunc("GET /readyz", h.ready)
	mux.HandleFunc("POST /api/v1/notes", h.createNote)
	mux.HandleFunc("GET /api/v1/notes", h.listNotes)
	mux.HandleFunc("GET /api/v1/notes/{id}", h.getNote)
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		writeProblem(w, r, http.StatusNotFound, "no such route", "")
	})
	return h.logRequests(mux)
}

func (h *Handler) health(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

func (h *Handler) ready(w http.ResponseWriter, r *http.Request) {
	if err := h.Ready(r.Context()); err != nil {
		h.Log.Warn("not ready", "err", err)
		writeProblem(w, r, http.StatusServiceUnavailable, "the database does not answer", "")
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "ready"})
}

func (h *Handler) createNote(w http.ResponseWriter, r *http.Request) {
	var in domain.NewNote
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxBody))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&in); err != nil {
		writeProblem(w, r, http.StatusBadRequest, "the body is not a valid note: "+err.Error(), "")
		return
	}
	note, err := h.Notes.Create(r.Context(), in)
	if err != nil {
		writeError(w, r, h.Log, err)
		return
	}
	w.Header().Set("Location", "/api/v1/notes/"+strconv.FormatInt(note.ID, 10))
	writeJSON(w, http.StatusCreated, note)
}

func (h *Handler) listNotes(w http.ResponseWriter, r *http.Request) {
	limit := 20
	if s := r.URL.Query().Get("limit"); s != "" {
		n, err := strconv.Atoi(s)
		if err != nil {
			writeProblem(w, r, http.StatusBadRequest, "limit is not a number", "limit")
			return
		}
		limit = n
	}
	var before *int64
	if s := r.URL.Query().Get("before"); s != "" {
		n, err := strconv.ParseInt(s, 10, 64)
		if err != nil {
			writeProblem(w, r, http.StatusBadRequest, "before is not a note id", "before")
			return
		}
		before = &n
	}
	page, err := h.Notes.List(r.Context(), limit, before)
	if err != nil {
		writeError(w, r, h.Log, err)
		return
	}
	writeJSON(w, http.StatusOK, page)
}

func (h *Handler) getNote(w http.ResponseWriter, r *http.Request) {
	id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
	if err != nil {
		writeProblem(w, r, http.StatusBadRequest, "id is not a note id", "id")
		return
	}
	note, err := h.Notes.Get(r.Context(), id)
	if err != nil {
		writeError(w, r, h.Log, err)
		return
	}
	writeJSON(w, http.StatusOK, note)
}

type statusRecorder struct {
	http.ResponseWriter
	status int
}

func (s *statusRecorder) WriteHeader(code int) {
	s.status = code
	s.ResponseWriter.WriteHeader(code)
}

// logRequests logs one line per request: method, path, status and duration. Never a body, a header or a query value.
func (h *Handler) logRequests(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		rec := &statusRecorder{ResponseWriter: w, status: http.StatusOK}
		defer func() {
			if p := recover(); p != nil {
				if err, ok := p.(error); ok && errors.Is(err, http.ErrAbortHandler) {
					panic(p)
				}
				h.Log.Error("handler panicked", "method", r.Method, "path", r.URL.Path, "panic", p)
				writeProblem(rec, r, http.StatusInternalServerError, "the request could not be completed", "")
			}
			h.Log.Info("request", "method", r.Method, "path", r.URL.Path, "status", rec.status,
				"durationMs", time.Since(start).Milliseconds())
		}()
		next.ServeHTTP(rec, r)
	})
}
