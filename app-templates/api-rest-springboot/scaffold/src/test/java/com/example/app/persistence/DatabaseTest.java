package com.example.app.persistence;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class DatabaseTest {
  @TempDir Path dir;

  static Database resolve(Map<String, String> env) {
    return Database.resolve(env::get);
  }

  @Test
  void withNoDatabaseUrlTheDatabaseIsSqliteInDataDirWhichIsCreated() {
    Path data = dir.resolve("nested/data");
    Database db = resolve(Map.of("DATA_DIR", data.toString()));
    assertThat(db.url()).startsWith("jdbc:sqlite:" + data.resolve("app.db")).contains("busy_timeout=86400000");
    assertThat(db.vendor()).isEqualTo("sqlite");
    assertThat(Files.isDirectory(data)).isTrue();
  }

  @Test
  void aBlankDatabaseUrlStillMeansSqlite() {
    assertThat(resolve(Map.of("DATABASE_URL", " ", "DATA_DIR", dir.toString())).vendor()).isEqualTo("sqlite");
  }

  @Test
  void aPostgresDatabaseUrlBecomesAJdbcUrlWithItsCredentials() {
    String password = "@" + java.util.UUID.randomUUID();
    String encoded = java.net.URLEncoder.encode(password, java.nio.charset.StandardCharsets.UTF_8);
    Database db = resolve(Map.of("DATABASE_URL", "postgres://app:" + encoded + "@db.example:6543/notes?sslmode=require"));
    assertThat(db.url()).isEqualTo("jdbc:postgresql://db.example:6543/notes?sslmode=require");
    assertThat(db.username()).isEqualTo("app");
    assertThat(db.password()).isEqualTo(password);
    assertThat(db.vendor()).isEqualTo("postgresql");
  }

  @Test
  void aJdbcUrlIsUsedAsGivenWithTheDatabaseUserAndPassword() {
    Database db = resolve(Map.of("SPRING_DATASOURCE_URL", "jdbc:postgresql://h/app", "DATABASE_USER", "u",
        "DATABASE_PASSWORD", "p"));
    assertThat(db).isEqualTo(new Database("jdbc:postgresql://h/app", "u", "p"));
  }

  @Test
  void databaseUrlWinsOverSpringDatasourceUrl() {
    Database db = resolve(Map.of("DATABASE_URL", "postgresql://a@h/x", "SPRING_DATASOURCE_URL", "jdbc:sqlite:y"));
    assertThat(db.url()).isEqualTo("jdbc:postgresql://h/x");
  }

  @Test
  void anUnknownDatabaseUrlIsRefusedWithWhatItMustBe() {
    assertThatThrownBy(() -> resolve(Map.of("DATABASE_URL", "mysql://h/x")))
        .hasMessageContaining("postgres://");
  }
}
