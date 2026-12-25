// The service's entry: it reads the configuration, opens and migrates the database, serves gRPC on GRPC_PORT (with
// grpc.health.v1 and reflection) and an HTTP health endpoint on HTTP_PORT (GET /healthz, GET /readyz) for probes
// that speak HTTP only, and on SIGTERM or SIGINT stops taking calls, then waits for those in flight to finish.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	greeterv1 "example.com/app/gen/greeter/v1"
	notesv1 "example.com/app/gen/notes/v1"
	"example.com/app/internal/config"
	"example.com/app/internal/service"
	"example.com/app/internal/store"
	"google.golang.org/grpc"
	"google.golang.org/grpc/health"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/reflection"
	"google.golang.org/grpc/status"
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

	lis, err := net.Listen("tcp", ":"+cfg.GRPCPort)
	if err != nil {
		return err
	}
	srv := grpc.NewServer(grpc.ChainUnaryInterceptor(logCalls(log)))
	greeterv1.RegisterGreeterServiceServer(srv, service.Greeter{})
	notesv1.RegisterNotesServiceServer(srv, service.Notes{Repo: store.Notes{DB: db}, Log: log})
	healthSrv := health.NewServer()
	healthpb.RegisterHealthServer(srv, healthSrv)
	reflection.Register(srv)

	web := &http.Server{Addr: ":" + cfg.HTTPPort, Handler: probes(healthSrv, db), ReadHeaderTimeout: cfg.ReadHeaderTimeout}
	errs := make(chan error, 2)
	go func() { errs <- srv.Serve(lis) }()
	go func() { errs <- web.ListenAndServe() }()
	log.Info("serving", "grpc", lis.Addr().String(), "http", web.Addr)

	select {
	case err := <-errs:
		return err
	case <-ctx.Done():
	}
	log.Info("shutting down: waiting for calls in flight")
	healthSrv.Shutdown()
	// No deadline: both wait until every call and request in flight has finished.
	srv.GracefulStop()
	if err := web.Shutdown(context.Background()); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	log.Info("stopped")
	return nil
}

// probes is the HTTP health endpoint: /healthz answers 200 while the process runs; /readyz answers 200 only while the
// gRPC server reports SERVING and the database answers, and 503 otherwise.
func probes(h *health.Server, db *store.DB) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status":"ok"}`))
	})
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		res, err := h.Check(r.Context(), &healthpb.HealthCheckRequest{})
		if err != nil || res.GetStatus() != healthpb.HealthCheckResponse_SERVING || db.Ping(r.Context()) != nil {
			w.WriteHeader(http.StatusServiceUnavailable)
			_, _ = w.Write([]byte(`{"status":"not ready"}`))
			return
		}
		_, _ = w.Write([]byte(`{"status":"ready"}`))
	})
	return mux
}

// logCalls logs one line per call: method, status code and duration. Never a request or a response.
func logCalls(log *slog.Logger) grpc.UnaryServerInterceptor {
	return func(ctx context.Context, req any, info *grpc.UnaryServerInfo, next grpc.UnaryHandler) (any, error) {
		start := time.Now()
		res, err := next(ctx, req)
		log.InfoContext(ctx, "call", "method", info.FullMethod, "code", status.Code(err).String(),
			"durationMs", time.Since(start).Milliseconds())
		return res, err
	}
}
