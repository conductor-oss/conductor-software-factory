package com.example.app.persistence;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.example.app.domain.NewNote;
import com.example.app.domain.Note;
import java.util.List;
import javax.sql.DataSource;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * The repository against a real database with the real migrations: the same tests on SQLite (the default,
 * {@link JdbcNoteStoreSqliteTest}) and on PostgreSQL ({@link JdbcNoteStorePostgresTest}), so the SQL and both
 * migration folders stay in step.
 */
abstract class JdbcNoteStoreContract {
  JdbcNoteStore store;

  /** The database to test, and its Flyway vendor folder (db/migration/{vendor}). */
  abstract DataSource dataSource();

  abstract String vendor();

  @BeforeEach
  void database() {
    DataSource ds = dataSource();
    Flyway.configure().dataSource(ds).locations("classpath:db/migration/" + vendor()).load().migrate();
    JdbcClient jdbc = JdbcClient.create(ds);
    jdbc.sql("delete from notes").update();
    store = new JdbcNoteStore(jdbc);
  }

  @Test
  void aNoteIsStoredReadBackAndCounted() {
    Note n = store.insert(new NewNote("Groceries", "milk eggs"));
    assertThat(n.id()).isPositive();
    assertThat(n.wordCount()).isNull();
    assertThat(n.createdAt()).isNotNull();
    assertThat(store.setWordCount(n.id(), 2)).isTrue();
    assertThat(store.find(n.id())).get().extracting(Note::wordCount).isEqualTo(2);
  }

  @Test
  void aMissingNoteIsNotFound() {
    assertThat(store.find(999_999)).isEmpty();
    assertThat(store.setWordCount(999_999, 1)).isFalse();
  }

  @Test
  void listingIsNewestFirstAndStartsBelowTheCursor() {
    for (String t : List.of("one", "two", "three")) {
      store.insert(new NewNote(t, ""));
    }
    List<Note> all = store.list(10, null);
    assertThat(all).extracting(Note::title).containsExactly("three", "two", "one");
    assertThat(store.list(10, all.get(0).id())).extracting(Note::title).containsExactly("two", "one");
  }

  @Test
  void theSchemaRefusesATitleTheDomainWouldRefuse() {
    assertThatThrownBy(() -> store.insert(new NewNote("", ""))).isInstanceOf(RuntimeException.class);
    assertThatThrownBy(() -> store.insert(new NewNote("a".repeat(201), ""))).isInstanceOf(RuntimeException.class);
  }
}
