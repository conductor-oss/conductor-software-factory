package api

import (
	"fmt"
	"net/http"
	"sort"
	"sync"
)

// Metrics counts requests by method and serves them in the Prometheus text format.
type Metrics struct {
	mu       sync.Mutex
	requests map[string]int64
}

func NewMetrics() *Metrics { return &Metrics{requests: map[string]int64{}} }

func (m *Metrics) Inc(method string) {
	m.mu.Lock()
	m.requests[method]++
	m.mu.Unlock()
}

func (m *Metrics) Serve(w http.ResponseWriter, _ *http.Request) {
	m.mu.Lock()
	defer m.mu.Unlock()
	methods := make([]string, 0, len(m.requests))
	for k := range m.requests {
		methods = append(methods, k)
	}
	sort.Strings(methods)
	w.Header().Set("Content-Type", "text/plain; version=0.0.4")
	fmt.Fprintln(w, "# TYPE store_requests_total counter")
	for _, k := range methods {
		fmt.Fprintf(w, "store_requests_total{method=%q} %d\n", k, m.requests[k])
	}
}
