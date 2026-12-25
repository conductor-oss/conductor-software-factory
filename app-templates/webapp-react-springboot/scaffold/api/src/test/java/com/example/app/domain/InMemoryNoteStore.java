package com.example.app.domain;

import java.time.OffsetDateTime;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;

/** An in-memory NoteStore for tests only: the service keeps notes in SQLite or PostgreSQL (JdbcNoteStore). */
public class InMemoryNoteStore implements NoteStore {
  private final AtomicLong next = new AtomicLong();
  private final Map<Long, Note> notes = new ConcurrentHashMap<>();

  @Override
  public Note insert(NewNote n) {
    Note note = new Note(next.incrementAndGet(), n.title(), n.body(), null, OffsetDateTime.now());
    notes.put(note.id(), note);
    return note;
  }

  @Override
  public Optional<Note> find(long id) {
    return Optional.ofNullable(notes.get(id));
  }

  @Override
  public List<Note> list(int limit, Long before) {
    return notes.values().stream().filter(n -> before == null || n.id() < before)
        .sorted(Comparator.comparingLong(Note::id).reversed()).limit(limit).toList();
  }

  @Override
  public boolean setWordCount(long id, int words) {
    Note n = notes.get(id);
    if (n == null) {
      return false;
    }
    notes.put(id, new Note(n.id(), n.title(), n.body(), words, n.createdAt()));
    return true;
  }
}
