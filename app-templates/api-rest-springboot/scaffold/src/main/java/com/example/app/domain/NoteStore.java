package com.example.app.domain;

import java.util.List;
import java.util.Optional;

/** Where notes are kept (persistence.JdbcNoteStore). The domain sees no SQL. */
public interface NoteStore {
  Note insert(NewNote note);

  Optional<Note> find(long id);

  /** Up to {@code limit} notes with an id below {@code before} (all when null), newest first. */
  List<Note> list(int limit, Long before);

  /** Sets a note's word count; false when there is no such note. */
  boolean setWordCount(long id, int words);
}
