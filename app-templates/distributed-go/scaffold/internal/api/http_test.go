package api

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"example.com/store/internal/storage"
)

func TestAValuePutOverHTTPIsReadBack(t *testing.T) {
	srv := httptest.NewServer(Handler(storage.NewMemory(), NewMetrics()))
	defer srv.Close()
	req, _ := http.NewRequest(http.MethodPut, srv.URL+"/kv/a", strings.NewReader("1"))
	if res, err := http.DefaultClient.Do(req); err != nil || res.StatusCode != http.StatusNoContent {
		t.Fatalf("put: %v %v", res, err)
	}
	res, err := http.Get(srv.URL + "/kv/a")
	if err != nil || res.StatusCode != http.StatusOK {
		t.Fatalf("get: %v %v", res, err)
	}
}

func TestAMissingKeyIs404(t *testing.T) {
	srv := httptest.NewServer(Handler(storage.NewMemory(), NewMetrics()))
	defer srv.Close()
	res, _ := http.Get(srv.URL + "/kv/none")
	if res.StatusCode != http.StatusNotFound {
		t.Fatalf("got %d", res.StatusCode)
	}
}
