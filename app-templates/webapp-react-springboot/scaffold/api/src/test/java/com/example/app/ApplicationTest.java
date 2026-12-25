package com.example.app;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

/**
 * The whole service with no setup, as ./start.sh runs it: no DATABASE_URL, so SQLite in a fresh DATA_DIR, migrated at
 * start; no Conductor, so a note is created and its workflow is not started.
 */
@SpringBootTest
@AutoConfigureMockMvc
class ApplicationTest {
  static final Path DATA = tempDir();

  @Autowired MockMvc mvc;

  @DynamicPropertySource
  static void sqlite(DynamicPropertyRegistry props) {
    props.add("DATABASE_URL", () -> "");
    props.add("SPRING_DATASOURCE_URL", () -> "");
    props.add("DATA_DIR", DATA::toString);
    props.add("CONDUCTOR_SERVER_URL", () -> "");
  }

  static Path tempDir() {
    try {
      return Files.createTempDirectory("app-test-data");
    } catch (IOException e) {
      throw new UncheckedIOException(e);
    }
  }

  @Test
  void withNoDatabaseUrlTheServiceKeepsNotesInSqliteAndIsReady() throws Exception {
    String location = mvc.perform(post("/api/v1/notes").contentType(MediaType.APPLICATION_JSON)
            .content("{\"title\":\"Groceries\",\"body\":\"milk eggs\"}"))
        .andExpect(status().isCreated())
        .andReturn().getResponse().getHeader("Location");
    mvc.perform(get(location))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.title").value("Groceries"))
        .andExpect(jsonPath("$.createdAt").isNotEmpty());
    mvc.perform(get("/api/v1/notes")).andExpect(status().isOk()).andExpect(jsonPath("$.items[0].title").value("Groceries"));
    mvc.perform(get("/actuator/health/readiness")).andExpect(status().isOk());
    assertThat(DATA.resolve("app.db")).exists();
  }
}
