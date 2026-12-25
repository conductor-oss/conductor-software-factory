package com.example.app.persistence;

import com.example.app.domain.NewNote;
import com.example.app.domain.Note;
import com.example.app.domain.NoteStore;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/**
 * Notes over JdbcClient: the only class with SQL for notes, every value a bound parameter. The same SQL runs on SQLite
 * (the default) and PostgreSQL; where the two differ is the schema, one migration folder each (db/migration/{vendor}).
 */
@Repository
public class JdbcNoteStore implements NoteStore {
  private static final String COLUMNS = "id, title, body, word_count, created_at";
  private final JdbcClient jdbc;

  public JdbcNoteStore(JdbcClient jdbc) {
    this.jdbc = jdbc;
  }

  private static Note row(ResultSet rs, int n) throws SQLException {
    Object words = rs.getObject("word_count");
    return new Note(rs.getLong("id"), rs.getString("title"), rs.getString("body"),
        words == null ? null : ((Number) words).intValue(), time(rs.getObject("created_at")));
  }

  /** PostgreSQL gives a timestamptz as a Timestamp; SQLite keeps ISO-8601 text in UTC. */
  private static OffsetDateTime time(Object value) {
    if (value instanceof Timestamp t) {
      return t.toInstant().atOffset(ZoneOffset.UTC);
    }
    if (value instanceof OffsetDateTime t) {
      return t;
    }
    return OffsetDateTime.parse(value.toString());
  }

  @Override
  public Note insert(NewNote note) {
    return jdbc.sql("insert into notes (title, body) values (:title, :body) returning " + COLUMNS)
        .param("title", note.title()).param("body", note.body()).query(JdbcNoteStore::row).single();
  }

  @Override
  public Optional<Note> find(long id) {
    return jdbc.sql("select " + COLUMNS + " from notes where id = :id").param("id", id)
        .query(JdbcNoteStore::row).optional();
  }

  @Override
  public List<Note> list(int limit, Long before) {
    return jdbc.sql("select " + COLUMNS + " from notes where (cast(:before as bigint) is null or id < :before)"
            + " order by id desc limit :limit")
        .param("before", before, java.sql.Types.BIGINT).param("limit", limit).query(JdbcNoteStore::row).list();
  }

  @Override
  public boolean setWordCount(long id, int words) {
    return jdbc.sql("update notes set word_count = :words where id = :id")
        .param("words", words).param("id", id).update() == 1;
  }
}
