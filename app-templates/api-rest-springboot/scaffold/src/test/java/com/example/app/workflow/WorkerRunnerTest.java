package com.example.app.workflow;

import static org.assertj.core.api.Assertions.assertThat;

import com.example.app.domain.InMemoryNoteStore;
import com.example.app.domain.NewNote;
import com.example.app.domain.Note;
import com.example.app.domain.NoteService;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.atomic.AtomicBoolean;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

/** The worker loop against a stand-in of the Conductor endpoints it uses: one queued task, then none. */
class WorkerRunnerTest {
  HttpServer server;
  final BlockingQueue<String> results = new ArrayBlockingQueue<>(4);

  String conductor(String task) throws IOException {
    AtomicBoolean taken = new AtomicBoolean();
    server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext("/api/tasks/poll/batch/", ex -> {
      byte[] body = (taken.getAndSet(true) ? "[]" : "[" + task + "]").getBytes(StandardCharsets.UTF_8);
      ex.getResponseHeaders().add("Content-Type", "application/json");
      ex.sendResponseHeaders(200, body.length);
      ex.getResponseBody().write(body);
      ex.close();
    });
    server.createContext("/api/tasks", ex -> {
      results.add(new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
      ex.sendResponseHeaders(200, -1);
      ex.close();
    });
    server.start();
    return "http://127.0.0.1:" + server.getAddress().getPort() + "/api";
  }

  @AfterEach
  void stop() {
    if (server != null) {
      server.stop(0);
    }
  }

  @Test
  void theCountWordsTaskIsExecutedAndReportedCompletedWithTheCount() throws Exception {
    InMemoryNoteStore store = new InMemoryNoteStore();
    NoteService notes = new NoteService(store, (name, input) -> "wf-1");
    Note n = notes.create(new NewNote("t", "one two three"));
    String url = conductor("{\"taskId\":\"t1\",\"workflowInstanceId\":\"wf-1\",\"inputData\":{\"noteId\":" + n.id() + "}}");
    WorkerRunner runner = new WorkerRunner(new ConductorClient(url), List.of(new CountWordsWorker(notes)), true);
    runner.start();
    String result = results.take();
    runner.stop();
    assertThat(result).contains("\"status\":\"COMPLETED\"", "\"taskId\":\"t1\"", "\"wordCount\":3");
    assertThat(store.find(n.id())).get().extracting(Note::wordCount).isEqualTo(3);
  }

  @Test
  void aTaskWhoseNoteIsMissingIsReportedFailedWithItsReason() throws Exception {
    NoteService notes = new NoteService(new InMemoryNoteStore(), (name, input) -> "wf-1");
    String url = conductor("{\"taskId\":\"t2\",\"workflowInstanceId\":\"wf-2\",\"inputData\":{\"noteId\":99}}");
    WorkerRunner runner = new WorkerRunner(new ConductorClient(url), List.of(new CountWordsWorker(notes)), true);
    runner.start();
    String result = results.take();
    runner.stop();
    assertThat(result).contains("\"status\":\"FAILED\"", "note 99 not found");
  }
}
