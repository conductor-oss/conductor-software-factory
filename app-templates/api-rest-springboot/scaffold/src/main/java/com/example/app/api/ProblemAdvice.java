package com.example.app.api;

import com.example.app.domain.InvalidNoteException;
import com.example.app.domain.NoteNotFoundException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.mvc.method.annotation.ResponseEntityExceptionHandler;

/**
 * Every error as an RFC 9457 problem (ProblemDetail, application/problem+json). Spring's own errors (a malformed body,
 * a parameter of the wrong type, an unknown route) come from ResponseEntityExceptionHandler; the domain's are mapped
 * here; anything else is a 500 whose cause is logged, never sent.
 */
@RestControllerAdvice
public class ProblemAdvice extends ResponseEntityExceptionHandler {
  private static final Logger log = LoggerFactory.getLogger(ProblemAdvice.class);

  @ExceptionHandler(InvalidNoteException.class)
  ProblemDetail invalid(InvalidNoteException e) {
    ProblemDetail p = ProblemDetail.forStatusAndDetail(HttpStatus.UNPROCESSABLE_CONTENT, e.getMessage());
    p.setProperty("field", e.field());
    return p;
  }

  @ExceptionHandler(NoteNotFoundException.class)
  ProblemDetail notFound(NoteNotFoundException e) {
    return ProblemDetail.forStatusAndDetail(HttpStatus.NOT_FOUND, e.getMessage());
  }

  @ExceptionHandler(Exception.class)
  ProblemDetail unexpected(Exception e) {
    log.error("request failed", e);
    return ProblemDetail.forStatusAndDetail(HttpStatus.INTERNAL_SERVER_ERROR, "the request could not be completed");
  }
}
