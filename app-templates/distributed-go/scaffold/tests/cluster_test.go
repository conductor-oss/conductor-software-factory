package tests

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"example.com/store/internal/api"
	"example.com/store/internal/storage"
)

// A node that restarts comes back serving: the starting point the fault-injection tests grow from.
func TestANodeServesHealthAfterARestart(t *testing.T) {
	for i := 0; i < 2; i++ {
		srv := httptest.NewServer(api.Handler(storage.NewMemory(), api.NewMetrics()))
		res, err := http.Get(srv.URL + "/healthz")
		if err != nil || res.StatusCode != http.StatusOK {
			t.Fatalf("start %d: %v %v", i, res, err)
		}
		srv.Close()
	}
}
