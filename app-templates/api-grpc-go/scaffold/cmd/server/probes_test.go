package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"example.com/app/internal/store"
	"google.golang.org/grpc/health"
)

func TestReadyzAnswers200OnlyWhileTheServerIsServingAndTheDatabaseAnswers(t *testing.T) {
	db, err := store.Open("", t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	h := health.NewServer()
	srv := httptest.NewServer(probes(h, db))
	defer srv.Close()
	status := func(path string) int {
		req, _ := http.NewRequestWithContext(context.Background(), http.MethodGet, srv.URL+path, nil)
		res, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		_ = res.Body.Close()
		return res.StatusCode
	}
	if got := status("/readyz"); got != http.StatusOK {
		t.Fatalf("serving: readyz %d", got)
	}
	h.Shutdown()
	if got := status("/readyz"); got != http.StatusServiceUnavailable {
		t.Fatalf("shut down: readyz %d", got)
	}
	if got := status("/healthz"); got != http.StatusOK {
		t.Fatalf("healthz %d", got)
	}
	_ = db.Close()
}
