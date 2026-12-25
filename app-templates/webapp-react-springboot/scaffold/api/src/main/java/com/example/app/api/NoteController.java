package com.example.app.api;

import com.example.app.domain.NewNote;
import com.example.app.domain.Note;
import com.example.app.domain.NotePage;
import com.example.app.domain.NoteService;
import java.net.URI;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** The notes routes of api/openapi.yaml. HTTP only: the rules are in NoteService, the SQL in persistence. */
@RestController
@RequestMapping("/api/v1/notes")
public class NoteController {
  private final NoteService notes;

  public NoteController(NoteService notes) {
    this.notes = notes;
  }

  @PostMapping
  public ResponseEntity<Note> create(@RequestBody NewNote in) {
    Note note = notes.create(in);
    return ResponseEntity.created(URI.create("/api/v1/notes/" + note.id())).body(note);
  }

  @GetMapping
  public NotePage list(@RequestParam(defaultValue = "20") int limit, @RequestParam(required = false) Long before) {
    return notes.list(limit, before);
  }

  @GetMapping("/{id}")
  public Note get(@PathVariable long id) {
    return notes.get(id);
  }
}
