package com.example.app.persistence;

import java.nio.file.Path;
import javax.sql.DataSource;
import org.junit.jupiter.api.io.TempDir;
import org.sqlite.SQLiteDataSource;

/** The repository on SQLite, the default database: a fresh file per test, as Database.resolve opens it. */
class JdbcNoteStoreSqliteTest extends JdbcNoteStoreContract {
  @TempDir Path dir;

  @Override
  DataSource dataSource() {
    SQLiteDataSource ds = new SQLiteDataSource();
    ds.setUrl(Database.resolve(name -> name.equals("DATA_DIR") ? dir.toString() : null).url());
    return ds;
  }

  @Override
  String vendor() {
    return "sqlite";
  }
}
