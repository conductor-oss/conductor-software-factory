// Package config reads the service's settings from the environment. Every variable is listed in .env.example.
package config

import (
	"fmt"
	"log/slog"
	"os"
	"strconv"
	"time"
)

// Config is every setting the service reads.
type Config struct {
	// GRPCPort is the gRPC port (GRPC_PORT).
	GRPCPort string
	// HTTPPort is the HTTP health endpoint's port (HTTP_PORT): GET /healthz and GET /readyz.
	HTTPPort string
	// DatabaseURL names the database (DATABASE_URL): postgres://... for PostgreSQL, sqlite:<path> for a SQLite file.
	// Empty is SQLite at DataDir/app.db, created and migrated at start: no setup.
	DatabaseURL string
	// DataDir is where the SQLite database lives when DATABASE_URL is empty (DATA_DIR; start.sh sets .run/data).
	DataDir string
	// ReadHeaderTimeout bounds how long an HTTP client may take to send its request headers (HTTP_READ_HEADER_TIMEOUT):
	// a slowloris guard on the health endpoint that never stops a request that is running.
	ReadHeaderTimeout time.Duration
	// LogLevel is debug, info, warn or error (LOG_LEVEL).
	LogLevel slog.Level
}

// FromEnv reads the configuration; it fails on a value it cannot parse rather than guessing.
func FromEnv() (Config, error) {
	c := Config{
		GRPCPort:    envOr("GRPC_PORT", "18200"),
		HTTPPort:    envOr("HTTP_PORT", "18201"),
		DatabaseURL: os.Getenv("DATABASE_URL"),
		DataDir:     envOr("DATA_DIR", ".run/data"),
	}
	for name, port := range map[string]string{"GRPC_PORT": c.GRPCPort, "HTTP_PORT": c.HTTPPort} {
		if _, err := strconv.ParseUint(port, 10, 16); err != nil {
			return c, fmt.Errorf("%s: %q is not a port", name, port)
		}
	}
	d, err := time.ParseDuration(envOr("HTTP_READ_HEADER_TIMEOUT", "10s"))
	if err != nil {
		return c, fmt.Errorf("HTTP_READ_HEADER_TIMEOUT: %w", err)
	}
	c.ReadHeaderTimeout = d
	if err := c.LogLevel.UnmarshalText([]byte(envOr("LOG_LEVEL", "info"))); err != nil {
		return c, fmt.Errorf("LOG_LEVEL: %w", err)
	}
	return c, nil
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}
