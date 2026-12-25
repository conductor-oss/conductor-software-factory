package main

import (
	"log/slog"
	"net/http"
	"os"

	"example.com/store/internal/api"
	"example.com/store/internal/storage"
)

func main() {
	// start.sh sets these per node of the local cluster (N1_PORT, N2_PORT, N3_PORT); docker-compose.yml per container.
	id, addr := envOr("NODE_ID", "n1"), envOr("NODE_ADDR", "127.0.0.1:18301")
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil)).With("node", id)
	log.Info("serving", "addr", addr, "peers", os.Getenv("NODE_PEERS"))
	if err := http.ListenAndServe(addr, api.Handler(storage.NewMemory(), api.NewMetrics())); err != nil {
		log.Error("serve", "err", err)
		os.Exit(1)
	}
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}
