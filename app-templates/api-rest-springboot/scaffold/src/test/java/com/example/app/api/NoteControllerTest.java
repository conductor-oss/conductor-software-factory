package com.example.app.api;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.example.app.domain.InvalidNoteException;
import com.example.app.domain.Note;
import com.example.app.domain.NoteNotFoundException;
import com.example.app.domain.NotePage;
import com.example.app.domain.NoteService;
import java.time.OffsetDateTime;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

@WebMvcTest(NoteController.class)
class NoteControllerTest {
  @Autowired MockMvc mvc;
  @MockitoBean NoteService notes;

  static final Note NOTE = new Note(1, "Groceries", "milk eggs", null, OffsetDateTime.parse("2026-01-01T00:00:00Z"));

  @Test
  void creatingANoteAnswers201WithItsLocation() throws Exception {
    when(notes.create(any())).thenReturn(NOTE);
    mvc.perform(post("/api/v1/notes").contentType(MediaType.APPLICATION_JSON)
            .content("{\"title\":\"Groceries\",\"body\":\"milk eggs\"}"))
        .andExpect(status().isCreated())
        .andExpect(header().string("Location", "/api/v1/notes/1"))
        .andExpect(jsonPath("$.title").value("Groceries"))
        .andExpect(jsonPath("$.wordCount").isEmpty());
  }

  @Test
  void anInvalidNoteIsA422ProblemNamingTheField() throws Exception {
    when(notes.create(any())).thenThrow(new InvalidNoteException("title", "is required"));
    mvc.perform(post("/api/v1/notes").contentType(MediaType.APPLICATION_JSON).content("{\"title\":\"\"}"))
        .andExpect(status().isUnprocessableContent())
        .andExpect(content().contentType(MediaType.APPLICATION_PROBLEM_JSON))
        .andExpect(jsonPath("$.status").value(422))
        .andExpect(jsonPath("$.field").value("title"))
        .andExpect(jsonPath("$.instance").value("/api/v1/notes"));
  }

  @Test
  void aMalformedBodyIsA400Problem() throws Exception {
    mvc.perform(post("/api/v1/notes").contentType(MediaType.APPLICATION_JSON).content("{not json"))
        .andExpect(status().isBadRequest())
        .andExpect(content().contentType(MediaType.APPLICATION_PROBLEM_JSON));
  }

  @Test
  void aMissingNoteIsA404Problem() throws Exception {
    when(notes.get(42)).thenThrow(new NoteNotFoundException(42));
    mvc.perform(get("/api/v1/notes/42"))
        .andExpect(status().isNotFound())
        .andExpect(content().contentType(MediaType.APPLICATION_PROBLEM_JSON))
        .andExpect(jsonPath("$.detail").value("note 42 not found"));
  }

  @Test
  void aNonNumericIdIsA400Problem() throws Exception {
    mvc.perform(get("/api/v1/notes/abc"))
        .andExpect(status().isBadRequest())
        .andExpect(content().contentType(MediaType.APPLICATION_PROBLEM_JSON));
  }

  @Test
  void listingReturnsAPageWithItsCursor() throws Exception {
    when(notes.list(1, null)).thenReturn(new NotePage(List.of(NOTE), 1L));
    mvc.perform(get("/api/v1/notes").param("limit", "1"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.items[0].id").value(1))
        .andExpect(jsonPath("$.next").value(1));
  }

  @Test
  void anUnexpectedFailureIsA500ProblemThatDoesNotSendItsCause() throws Exception {
    when(notes.get(7)).thenThrow(new IllegalStateException("password=secret"));
    mvc.perform(get("/api/v1/notes/7"))
        .andExpect(status().isInternalServerError())
        .andExpect(jsonPath("$.detail").value("the request could not be completed"));
  }
}
