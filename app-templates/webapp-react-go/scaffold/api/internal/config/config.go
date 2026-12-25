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
	// Port is the HTTP port (API_PORT).
	Port string
	// DatabaseURL names the database (DATABASE_URL): postgres://... for PostgreSQL, sqlite:<path> for a SQLite file.
	// Empty is SQLite at DataDir/app.db, created and migrated at start: no setup.
	DatabaseURL string
	// DataDir is where the SQLite database lives when DATABASE_URL is empty (DATA_DIR; start.sh sets .run/data).
	DataDir string
	// ConductorServerURL is the Conductor API base, e.g. http://localhost:8080/api (CONDUCTOR_SERVER_URL).
	// Empty turns workflows off: notes are stored but not indexed, and the start says so.
	ConductorServerURL string
	// ReadHeaderTimeout bounds how long a client may take to send its request headers (HTTP_READ_HEADER_TIMEOUT).
	// It is a slowloris guard, applied before a request reaches a handler: it never stops a request that is running.
	ReadHeaderTimeout time.Duration
	// LogLevel is debug, info, warn or error (LOG_LEVEL).
	LogLevel slog.Level
}

// FromEnv reads the configuration; it fails on a value it cannot parse rather than guessing.
func FromEnv() (Config, error) {
	c := Config{
		Port:               envOr("API_PORT", "18100"),
		DatabaseURL:        os.Getenv("DATABASE_URL"),
		DataDir:            envOr("DATA_DIR", ".run/data"),
		ConductorServerURL: os.Getenv("CONDUCTOR_SERVER_URL"),
	}
	if _, err := strconv.ParseUint(c.Port, 10, 16); err != nil {
		return c, fmt.Errorf("API_PORT: %q is not a port", c.Port)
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
