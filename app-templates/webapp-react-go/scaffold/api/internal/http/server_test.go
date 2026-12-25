package http_test

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"example.com/app/internal/domain"
	"example.com/app/internal/domain/domaintest"
	api "example.com/app/internal/http"
)

func server(t *testing.T, ready error) (*httptest.Server, *domaintest.Workflows) {
	t.Helper()
	log := slog.New(slog.NewTextHandler(io.Discard, nil))
	wf := &domaintest.Workflows{}
	h := &api.Handler{
		Notes: &domain.Notes{Repo: domaintest.NewRepo(), Workflows: wf, Log: log},
		Ready: func(context.Context) error { return ready },
		Log:   log,
	}
	srv := httptest.NewServer(h.Routes())
	t.Cleanup(srv.Close)
	return srv, wf
}

// reply is what a test reads of a response: do has closed its body already.
type reply struct {
	StatusCode int
	Header     http.Header
}

func do(t *testing.T, method, url, body string) (reply, map[string]any) {
	t.Helper()
	req, err := http.NewRequest(method, url, strings.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	res, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = res.Body.Close() }()
	var out map[string]any
	_ = json.NewDecoder(res.Body).Decode(&out)
	return reply{res.StatusCode, res.Header}, out
}

func TestCreatingANoteAnswers201WithItsLocationAndStartsItsWorkflow(t *testing.T) {
	srv, wf := server(t, nil)
	res, note := do(t, "POST", srv.URL+"/api/v1/notes", `{"title":"Groceries","body":"milk eggs"}`)
	if res.StatusCode != http.StatusCreated {
		t.Fatalf("status %d %v", res.StatusCode, note)
	}
	if res.Header.Get("Location") != "/api/v1/notes/1" || note["title"] != "Groceries" || note["wordCount"] != nil {
		t.Fatalf("location %q note %v", res.Header.Get("Location"), note)
	}
	if len(wf.Started) != 1 || wf.Started[0].Name != domain.IndexWorkflow {
		t.Fatalf("started %+v", wf.Started)
	}
}

func TestACreatedNoteCanBeReadAndListed(t *testing.T) {
	srv, _ := server(t, nil)
	do(t, "POST", srv.URL+"/api/v1/notes", `{"title":"one"}`)
	do(t, "POST", srv.URL+"/api/v1/notes", `{"title":"two"}`)
	res, note := do(t, "GET", srv.URL+"/api/v1/notes/1", "")
	if res.StatusCode != http.StatusOK || note["title"] != "one" {
		t.Fatalf("status %d %v", res.StatusCode, note)
	}
	res, page := do(t, "GET", srv.URL+"/api/v1/notes?limit=1", "")
	items, _ := page["items"].([]any)
	if res.StatusCode != http.StatusOK || len(items) != 1 || page["next"] == nil {
		t.Fatalf("status %d %v", res.StatusCode, page)
	}
}

func TestAnInvalidNoteIsA422ProblemNamingTheField(t *testing.T) {
	srv, _ := server(t, nil)
	res, p := do(t, "POST", srv.URL+"/api/v1/notes", `{"title":""}`)
	if res.StatusCode != http.StatusUnprocessableEntity || res.Header.Get("Content-Type") != "application/problem+json" {
		t.Fatalf("status %d type %q", res.StatusCode, res.Header.Get("Content-Type"))
	}
	if p["field"] != "title" || p["status"] != float64(422) || p["instance"] != "/api/v1/notes" {
		t.Fatalf("problem %v", p)
	}
}

func TestABodyWithAnUnknownFieldIsA400Problem(t *testing.T) {
	srv, _ := server(t, nil)
	res, p := do(t, "POST", srv.URL+"/api/v1/notes", `{"title":"x","colour":"red"}`)
	if res.StatusCode != http.StatusBadRequest || p["title"] != "Bad Request" {
		t.Fatalf("status %d %v", res.StatusCode, p)
	}
}

func TestAMissingNoteIsA404Problem(t *testing.T) {
	srv, _ := server(t, nil)
	res, p := do(t, "GET", srv.URL+"/api/v1/notes/42", "")
	if res.StatusCode != http.StatusNotFound || res.Header.Get("Content-Type") != "application/problem+json" {
		t.Fatalf("status %d %v", res.StatusCode, p)
	}
}

func TestANonNumericIdOrLimitIsA400Problem(t *testing.T) {
	srv, _ := server(t, nil)
	for _, path := range []string{"/api/v1/notes/abc", "/api/v1/notes?limit=x", "/api/v1/notes?limit=500"} {
		res, _ := do(t, "GET", srv.URL+path, "")
		if res.StatusCode != http.StatusBadRequest && res.StatusCode != http.StatusUnprocessableEntity {
			t.Fatalf("%s: status %d", path, res.StatusCode)
		}
	}
}

func TestAnUnknownRouteIsA404Problem(t *testing.T) {
	srv, _ := server(t, nil)
	res, _ := do(t, "GET", srv.URL+"/api/v1/nothing", "")
	if res.StatusCode != http.StatusNotFound || res.Header.Get("Content-Type") != "application/problem+json" {
		t.Fatalf("status %d", res.StatusCode)
	}
}

func TestHealthIsAlwaysOkAndReadinessFollowsTheDatabase(t *testing.T) {
	up, _ := server(t, nil)
	down, _ := server(t, errors.New("connection refused"))
	if res, _ := do(t, "GET", down.URL+"/healthz", ""); res.StatusCode != http.StatusOK {
		t.Fatalf("healthz %d", res.StatusCode)
	}
	if res, _ := do(t, "GET", up.URL+"/readyz", ""); res.StatusCode != http.StatusOK {
		t.Fatalf("readyz up %d", res.StatusCode)
	}
	if res, _ := do(t, "GET", down.URL+"/readyz", ""); res.StatusCode != http.StatusServiceUnavailable {
		t.Fatalf("readyz down %d", res.StatusCode)
	}
}
