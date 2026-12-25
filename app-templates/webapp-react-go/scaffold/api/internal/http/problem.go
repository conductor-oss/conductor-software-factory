package http

import (
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"

	"example.com/app/internal/domain"
)

// Problem is an RFC 9457 problem details body (application/problem+json).
type Problem struct {
	Type     string `json:"type"`
	Title    string `json:"title"`
	Status   int    `json:"status"`
	Detail   string `json:"detail,omitempty"`
	Instance string `json:"instance,omitempty"`
	// Field names the request field a validation problem is about.
	Field string `json:"field,omitempty"`
}

func writeProblem(w http.ResponseWriter, r *http.Request, status int, detail, field string) {
	w.Header().Set("Content-Type", "application/problem+json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(Problem{
		Type: "about:blank", Title: http.StatusText(status), Status: status,
		Detail: detail, Instance: r.URL.Path, Field: field,
	})
}

// writeError maps a domain error to its status; anything unexpected is a 500 whose cause is logged, not sent.
func writeError(w http.ResponseWriter, r *http.Request, log *slog.Logger, err error) {
	var v *domain.ValidationError
	switch {
	case errors.As(err, &v):
		writeProblem(w, r, http.StatusUnprocessableEntity, v.Error(), v.Field)
	case errors.Is(err, domain.ErrNotFound):
		writeProblem(w, r, http.StatusNotFound, err.Error(), "")
	default:
		log.Error("request failed", "method", r.Method, "path", r.URL.Path, "err", err)
		writeProblem(w, r, http.StatusInternalServerError, "the request could not be completed", "")
	}
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}
