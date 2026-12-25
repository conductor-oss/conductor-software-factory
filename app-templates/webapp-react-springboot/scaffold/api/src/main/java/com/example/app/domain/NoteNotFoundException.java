package com.example.app.domain;

/** No note has the id asked for. */
public class NoteNotFoundException extends RuntimeException {
  public NoteNotFoundException(long id) {
    super("note " + id + " not found");
  }
}
