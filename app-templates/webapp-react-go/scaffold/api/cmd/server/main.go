// The service's entry: it reads the configuration, migrates the database, serves the API and runs the Conductor
// workers, and on SIGTERM or SIGINT stops taking requests and tasks, then waits for those in flight to finish.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"syscall"

	"example.com/app/internal/conductor"
	"example.com/app/internal/config"
	"example.com/app/internal/domain"
	api "example.com/app/internal/http"
	"example.com/app/internal/store"
)

func main() {
	if err := run(); err != nil {
		slog.Error("stopped", "err", err)
		os.Exit(1)
	}
}

func run() error {
	cfg, err := config.FromEnv()
	if err != nil {
		return err
	}
	log := slog.New(slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{Level: cfg.LogLevel}))
	slog.SetDefault(log)

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()

	db, err := store.Open(cfg.DatabaseURL, cfg.DataDir)
	if err != nil {
		return err
	}
	defer func() { _ = db.Close() }()
	applied, err := store.Migrate(ctx, db)
	if err != nil {
		return err
	}
	log.Info("migrated", "dialect", db.Dialect, "applied", applied)

	notes := &domain.Notes{Repo: store.Notes{DB: db}, Log: log}
	var workers sync.WaitGroup
	if cfg.ConductorServerURL == "" {
		log.Warn("CONDUCTOR_SERVER_URL is not set: notes are stored but their indexing workflow is not started")
	} else {
		client := conductor.New(cfg.ConductorServerURL)
		notes.Workflows = client
		host, _ := os.Hostname()
		w := &conductor.Worker{Client: client, TaskType: conductor.CountWordsTask, WorkerID: host,
			Execute: conductor.CountWords(notes), Log: log}
		workers.Add(1)
		go func() { defer workers.Done(); w.Run(ctx) }()
	}

	h := &api.Handler{Notes: notes, Ready: db.Ping, Log: log}
	srv := &http.Server{Addr: ":" + cfg.Port, Handler: h.Routes(), ReadHeaderTimeout: cfg.ReadHeaderTimeout}
	served := make(chan error, 1)
	go func() { served <- srv.ListenAndServe() }()
	log.Info("serving", "addr", srv.Addr)

	select {
	case err := <-served:
		return err
	case <-ctx.Done():
	}
	log.Info("shutting down: waiting for requests and tasks in flight")
	// No deadline: Shutdown closes the listener and waits until every request in flight has finished.
	if err := srv.Shutdown(context.Background()); err != nil {
		return err
	}
	if err := <-served; err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	workers.Wait()
	log.Info("stopped")
	return nil
}
