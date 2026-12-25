package com.example.app.domain;

/** A request broke a rule; {@link #field()} names the field it is about. */
public class InvalidNoteException extends RuntimeException {
  private final String field;

  public InvalidNoteException(String field, String message) {
    super(field + ": " + message);
    this.field = field;
  }

  public String field() {
    return field;
  }
}
