package com.example.app.domain;

import java.util.List;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

/** The notes service: every rule about notes, with no HTTP and no SQL. */
@Service
public class NoteService {
  public static final int MAX_TITLE = 200;
  public static final int MAX_BODY = 10_000;
  public static final int MAX_PAGE = 100;
  /** The Conductor workflow started for every new note (workflows/notes_indexing.json). */
  public static final String INDEX_WORKFLOW = "notes_indexing";

  private static final Logger log = LoggerFactory.getLogger(NoteService.class);
  private final NoteStore store;
  private final Workflows workflows;

  public NoteService(NoteStore store, Workflows workflows) {
    this.store = store;
    this.workflows = workflows;
  }

  /** Trims a new note and checks it against the rules. */
  public static NewNote validate(NewNote in) {
    String title = in.title() == null ? "" : in.title().strip();
    String body = in.body() == null ? "" : in.body();
    if (title.isEmpty()) {
      throw new InvalidNoteException("title", "is required");
    }
    if (title.codePointCount(0, title.length()) > MAX_TITLE) {
      throw new InvalidNoteException("title", "is longer than 200 characters");
    }
    if (body.codePointCount(0, body.length()) > MAX_BODY) {
      throw new InvalidNoteException("body", "is longer than 10000 characters");
    }
    return new NewNote(title, body);
  }

  /**
   * Stores a note and starts its indexing workflow. The note is created even when Conductor cannot be reached: the
   * failure is logged with the note's id, and the note keeps a null wordCount until it is indexed.
   */
  public Note create(NewNote in) {
    Note note = store.insert(validate(in));
    try {
      String workflowId = workflows.start(INDEX_WORKFLOW, Map.of("noteId", note.id()));
      log.info("indexing workflow started noteId={} workflowId={}", note.id(), workflowId);
    } catch (RuntimeException e) {
      log.error("indexing workflow not started noteId={}", note.id(), e);
    }
    return note;
  }

  public Note get(long id) {
    return store.find(id).orElseThrow(() -> new NoteNotFoundException(id));
  }

  /** A page of notes, newest first, starting below the cursor. */
  public NotePage list(int limit, Long before) {
    if (limit < 1 || limit > MAX_PAGE) {
      throw new InvalidNoteException("limit", "must be between 1 and 100");
    }
    List<Note> notes = store.list(limit + 1, before);
    if (notes.size() <= limit) {
      return new NotePage(notes, null);
    }
    List<Note> page = notes.subList(0, limit);
    return new NotePage(List.copyOf(page), page.get(limit - 1).id());
  }

  /** The rule the indexing workflow applies: words are runs of non-space characters. */
  public static int countWords(String body) {
    String s = body == null ? "" : body.strip();
    return s.isEmpty() ? 0 : s.split("\\s+").length;
  }

  /** Counts a note's words and stores the count: the work of the notes_count_words task. */
  public int index(long id) {
    int words = countWords(get(id).body());
    if (!store.setWordCount(id, words)) {
      throw new NoteNotFoundException(id);
    }
    return words;
  }
}
