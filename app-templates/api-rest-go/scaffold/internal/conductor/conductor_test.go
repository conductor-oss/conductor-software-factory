package conductor_test

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"

	"example.com/app/internal/conductor"
)

// fakeServer is the three Conductor endpoints the client uses, holding one queued task.
type fakeServer struct {
	mu      sync.Mutex
	queued  []conductor.Task
	results []conductor.Result
	started []map[string]any
	done    chan struct{}
}

func (f *fakeServer) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /workflow/{name}", func(w http.ResponseWriter, r *http.Request) {
		var in map[string]any
		_ = json.NewDecoder(r.Body).Decode(&in)
		f.mu.Lock()
		f.started = append(f.started, map[string]any{"name": r.PathValue("name"), "input": in})
		f.mu.Unlock()
		_, _ = io.WriteString(w, "wf-123")
	})
	mux.HandleFunc("GET /tasks/poll/batch/{type}", func(w http.ResponseWriter, _ *http.Request) {
		f.mu.Lock()
		tasks := f.queued
		f.queued = nil
		f.mu.Unlock()
		_ = json.NewEncoder(w).Encode(tasks)
	})
	mux.HandleFunc("POST /tasks", func(w http.ResponseWriter, r *http.Request) {
		var res conductor.Result
		_ = json.NewDecoder(r.Body).Decode(&res)
		f.mu.Lock()
		f.results = append(f.results, res)
		f.mu.Unlock()
		f.done <- struct{}{}
	})
	return mux
}

func TestStartingAWorkflowPostsItsInputAndReturnsItsId(t *testing.T) {
	f := &fakeServer{done: make(chan struct{}, 1)}
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	id, err := conductor.New(srv.URL).Start(context.Background(), "notes_indexing", map[string]any{"noteId": 7})
	if err != nil || id != "wf-123" {
		t.Fatalf("id %q err %v", id, err)
	}
	if f.started[0]["name"] != "notes_indexing" {
		t.Fatalf("started %v", f.started)
	}
}

func runWorker(t *testing.T, execute conductor.Execute) conductor.Result {
	t.Helper()
	f := &fakeServer{done: make(chan struct{}, 1),
		queued: []conductor.Task{{TaskID: "t1", WorkflowInstanceID: "wf-1", InputData: map[string]any{"noteId": 7.0}}}}
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	ctx, cancel := context.WithCancel(context.Background())
	w := &conductor.Worker{Client: conductor.New(srv.URL), TaskType: "notes_count_words", WorkerID: "test",
		Execute: execute, Log: slog.New(slog.NewTextHandler(io.Discard, nil))}
	stopped := make(chan struct{})
	go func() { w.Run(ctx); close(stopped) }()
	<-f.done
	cancel()
	<-stopped
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.results[0]
}

func TestAWorkerReportsItsOutputAsACompletedTask(t *testing.T) {
	r := runWorker(t, func(_ context.Context, in map[string]any) (map[string]any, error) {
		return map[string]any{"saw": in["noteId"]}, nil
	})
	if r.Status != "COMPLETED" || r.TaskID != "t1" || r.WorkflowInstanceID != "wf-1" || r.OutputData["saw"] != 7.0 {
		t.Fatalf("result %+v", r)
	}
}

func TestAWorkerReportsAnErrorAsAFailedTaskWithItsReason(t *testing.T) {
	r := runWorker(t, func(context.Context, map[string]any) (map[string]any, error) {
		return nil, errors.New("note not found")
	})
	if r.Status != "FAILED" || r.ReasonForIncompletion != "note not found" {
		t.Fatalf("result %+v", r)
	}
}
