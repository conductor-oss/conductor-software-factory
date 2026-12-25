package com.example.app.persistence;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.function.UnaryOperator;

/**
 * Which database the service uses, from the environment:
 *
 * <ul>
 *   <li>{@code DATABASE_URL} when set: {@code postgres://user:password@host:5432/db} (what docker compose and most
 *       hosts give), or a {@code jdbc:} URL;
 *   <li>else {@code SPRING_DATASOURCE_URL}, a {@code jdbc:} URL, with {@code DATABASE_USER} and
 *       {@code DATABASE_PASSWORD};
 *   <li>else SQLite in {@code $DATA_DIR/app.db} (default {@code .run/data}), the folder created when missing: the
 *       service runs with no setup at all, and Flyway creates the schema on first start.
 * </ul>
 *
 * <p>SQLite waits for a lock as long as it takes (busy_timeout 24 h, like Hikari's connection wait) instead of failing a
 * write after its 3 s default, and keeps its journal in WAL mode so readers do not wait for a writer.
 */
public record Database(String url, String username, String password) {
  static final String SQLITE_OPTIONS = "?journal_mode=WAL&busy_timeout=86400000&foreign_keys=true";

  /** The vendor Flyway's {@code {vendor}} location names: {@code sqlite} or {@code postgresql} (or another driver). */
  public String vendor() {
    String rest = url.substring("jdbc:".length());
    return rest.substring(0, rest.indexOf(':'));
  }

  public static Database resolve(UnaryOperator<String> env) {
    String user = blankToNull(env.apply("DATABASE_USER"));
    String password = blankToNull(env.apply("DATABASE_PASSWORD"));
    String databaseUrl = blankToNull(env.apply("DATABASE_URL"));
    if (databaseUrl != null) {
      if (databaseUrl.startsWith("jdbc:")) {
        return new Database(databaseUrl, user, password);
      }
      if (databaseUrl.startsWith("postgres://") || databaseUrl.startsWith("postgresql://")) {
        return postgres(databaseUrl, user, password);
      }
      throw new IllegalArgumentException(
          "DATABASE_URL must be a postgres://user:password@host:port/db URL or a jdbc: URL");
    }
    String jdbcUrl = blankToNull(env.apply("SPRING_DATASOURCE_URL"));
    if (jdbcUrl != null) {
      return new Database(jdbcUrl, user, password);
    }
    String dataDir = blankToNull(env.apply("DATA_DIR"));
    Path dir = Path.of(dataDir == null ? ".run/data" : dataDir).toAbsolutePath();
    try {
      Files.createDirectories(dir);
    } catch (IOException e) {
      throw new UncheckedIOException("DATA_DIR " + dir + " cannot be created", e);
    }
    return new Database("jdbc:sqlite:" + dir.resolve("app.db") + SQLITE_OPTIONS, null, null);
  }

  private static Database postgres(String url, String user, String password) {
    URI u = URI.create(url);
    String info = u.getRawUserInfo();
    if (info != null) {
      int colon = info.indexOf(':');
      user = decode(colon < 0 ? info : info.substring(0, colon));
      password = colon < 0 ? password : decode(info.substring(colon + 1));
    }
    String jdbc = "jdbc:postgresql://" + u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "") + u.getRawPath()
        + (u.getRawQuery() == null ? "" : "?" + u.getRawQuery());
    return new Database(jdbc, user, password);
  }

  private static String decode(String s) {
    return URLDecoder.decode(s, StandardCharsets.UTF_8);
  }

  private static String blankToNull(String s) {
    return s == null || s.isBlank() ? null : s.strip();
  }
}
