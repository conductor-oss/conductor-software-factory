package com.example.app.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class NoteServiceTest {
  final InMemoryNoteStore store = new InMemoryNoteStore();
  final List<Map<String, Object>> started = new ArrayList<>();
  final NoteService notes = new NoteService(store, (name, input) -> {
    started.add(Map.of("name", name, "input", input));
    return "wf-1";
  });

  @Test
  void aNoteWithoutATitleIsRefused() {
    assertThatThrownBy(() -> notes.create(new NewNote("   ", "x")))
        .isInstanceOfSatisfying(InvalidNoteException.class, e -> assertThat(e.field()).isEqualTo("title"));
  }

  @Test
  void aTitleLongerThanTheLimitIsRefused() {
    assertThatThrownBy(() -> notes.create(new NewNote("a".repeat(NoteService.MAX_TITLE + 1), "")))
        .isInstanceOf(InvalidNoteException.class);
  }

  @Test
  void creatingANoteTrimsItsTitleAndStartsItsIndexingWorkflow() {
    Note n = notes.create(new NewNote("  Groceries ", "milk eggs"));
    assertThat(n.title()).isEqualTo("Groceries");
    assertThat(started).containsExactly(Map.of("name", NoteService.INDEX_WORKFLOW, "input", Map.of("noteId", n.id())));
  }

  @Test
  void aNoteIsStillCreatedWhenItsWorkflowCannotStart() {
    NoteService offline = new NoteService(store, (name, input) -> {
      throw new IllegalStateException("connection refused");
    });
    Note n = offline.create(new NewNote("Kept", null));
    assertThat(store.find(n.id())).isPresent();
  }

  @Test
  void listingPagesNewestFirstWithACursorToTheNextPage() {
    for (String t : List.of("one", "two", "three")) {
      notes.create(new NewNote(t, ""));
    }
    NotePage first = notes.list(2, null);
    assertThat(first.items()).extracting(Note::title).containsExactly("three", "two");
    NotePage second = notes.list(2, first.next());
    assertThat(second.items()).extracting(Note::title).containsExactly("one");
    assertThat(second.next()).isNull();
  }

  @Test
  void aPageLimitOutsideOneToOneHundredIsRefused() {
    assertThatThrownBy(() -> notes.list(0, null)).isInstanceOf(InvalidNoteException.class);
    assertThatThrownBy(() -> notes.list(101, null)).isInstanceOf(InvalidNoteException.class);
  }

  @Test
  void indexingCountsTheWordsOfTheBodyAndStoresTheCount() {
    Note n = notes.create(new NewNote("t", "  the quick\nbrown\tfox "));
    assertThat(notes.index(n.id())).isEqualTo(4);
    assertThat(notes.get(n.id()).wordCount()).isEqualTo(4);
  }

  @Test
  void indexingAMissingNoteIsNotFound() {
    assertThatThrownBy(() -> notes.index(42)).isInstanceOf(NoteNotFoundException.class);
  }
}
