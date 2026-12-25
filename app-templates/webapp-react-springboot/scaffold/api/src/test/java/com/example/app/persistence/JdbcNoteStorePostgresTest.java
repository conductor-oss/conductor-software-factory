package com.example.app.persistence;

import static org.junit.jupiter.api.Assumptions.assumeTrue;

import javax.sql.DataSource;
import org.postgresql.ds.PGSimpleDataSource;

/**
 * The repository on PostgreSQL. Run under scripts/with-postgres.sh, which exports JDBC_DATABASE_URL and PGUSER;
 * without it these tests are skipped, and scripts/check.sh says so.
 */
class JdbcNoteStorePostgresTest extends JdbcNoteStoreContract {
  @Override
  DataSource dataSource() {
    String url = System.getenv("JDBC_DATABASE_URL");
    assumeTrue(url != null && !url.isBlank(), "JDBC_DATABASE_URL is not set: run under scripts/with-postgres.sh");
    PGSimpleDataSource ds = new PGSimpleDataSource();
    ds.setUrl(url);
    ds.setUser(System.getenv().getOrDefault("PGUSER", "app"));
    return ds;
  }

  @Override
  String vendor() {
    return "postgresql";
  }
}
