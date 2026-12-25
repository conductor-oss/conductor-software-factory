package com.example.app.workflow;

import com.example.app.domain.NoteService;
import java.util.Map;
import org.springframework.stereotype.Component;

/** The notes_count_words task (workflows/tasks/notes_count_words.json) of the notes_indexing workflow. */
@Component
public class CountWordsWorker implements TaskWorker {
  private final NoteService notes;

  public CountWordsWorker(NoteService notes) {
    this.notes = notes;
  }

  @Override
  public String taskType() {
    return "notes_count_words";
  }

  @Override
  public Map<String, Object> execute(Map<String, Object> input) {
    if (!(input.get("noteId") instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue())) {
      throw new IllegalArgumentException("noteId must be a note id, got " + input.get("noteId"));
    }
    long id = n.longValue();
    return Map.of("noteId", id, "wordCount", notes.index(id));
  }
}
