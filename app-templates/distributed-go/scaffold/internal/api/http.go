// Package api serves the client protocol (HTTP and JSON to start with) over a storage engine.
package api

import (
	"errors"
	"io"
	"net/http"
	"strings"

	"example.com/store/internal/storage"
)

// Handler serves GET/PUT/DELETE /kv/{key}, GET /healthz and GET /metrics.
func Handler(e storage.Engine, m *Metrics) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) { _, _ = io.WriteString(w, "ok") })
	mux.HandleFunc("GET /metrics", m.Serve)
	mux.HandleFunc("/kv/", func(w http.ResponseWriter, r *http.Request) {
		key := strings.TrimPrefix(r.URL.Path, "/kv/")
		if key == "" {
			http.Error(w, "a key is required", http.StatusBadRequest)
			return
		}
		m.Inc(r.Method)
		switch r.Method {
		case http.MethodGet:
			v, err := e.Get(key)
			if errors.Is(err, storage.ErrNotFound) {
				http.Error(w, "not found", http.StatusNotFound)
				return
			}
			if err != nil {
				http.Error(w, err.Error(), http.StatusInternalServerError)
				return
			}
			_, _ = w.Write(v)
		case http.MethodPut:
			body, err := io.ReadAll(r.Body)
			if err == nil {
				err = e.Put(key, body)
			}
			if err != nil {
				http.Error(w, err.Error(), http.StatusInternalServerError)
				return
			}
			w.WriteHeader(http.StatusNoContent)
		case http.MethodDelete:
			if err := e.Delete(key); err != nil {
				http.Error(w, err.Error(), http.StatusInternalServerError)
				return
			}
			w.WriteHeader(http.StatusNoContent)
		default:
			http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		}
	})
	return mux
}
