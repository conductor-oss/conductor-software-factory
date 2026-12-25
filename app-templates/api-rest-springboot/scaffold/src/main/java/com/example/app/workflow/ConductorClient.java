package com.example.app.workflow;

import com.example.app.domain.Workflows;
import java.net.http.HttpClient;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.MediaType;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/**
 * Talks to Conductor over its REST API (CONDUCTOR_SERVER_URL): starts workflows, polls for tasks and reports their
 * results. Every workflow and task it names is defined in workflows/. With no CONDUCTOR_SERVER_URL the service still
 * runs (./start.sh needs no Conductor): starting a workflow then fails with that reason, which NoteService logs, and
 * the workers do not poll.
 *
 * <p>A small client of three endpoints instead of conductor-client: that SDK brings OkHttp with its default call
 * deadlines, Guava, Jackson 2 with the Kotlin module, and Nashorn. This service adds no request deadlines; only a poll
 * is bounded (see {@link #POLL_GRACE}).
 */
@Component
public class ConductorClient implements Workflows {
  /** How long the server holds a poll open for a task to arrive. */
  static final int POLL_WAIT_MS = 1000;
  /**
   * The wait for a poll's response beyond the server's long-poll wait. The server always answers within that wait, so
   * a response that never comes (a dropped connection the OS has not noticed) would otherwise park the poller forever
   * while its queue fills. It bounds the poll alone; starting a workflow and reporting a result carry no deadline.
   */
  static final Duration POLL_GRACE = Duration.ofSeconds(30);

  private final RestClient http;
  private final RestClient poll;
  private final boolean configured;

  public ConductorClient(@Value("${conductor.server-url:}") String serverUrl) {
    this.configured = serverUrl != null && !serverUrl.isBlank();
    HttpClient jdk = HttpClient.newHttpClient();
    this.http = RestClient.builder().baseUrl(serverUrl).requestFactory(new JdkClientHttpRequestFactory(jdk)).build();
    JdkClientHttpRequestFactory polling = new JdkClientHttpRequestFactory(jdk);
    polling.setReadTimeout(Duration.ofMillis(POLL_WAIT_MS).plus(POLL_GRACE));
    this.poll = RestClient.builder().baseUrl(serverUrl).requestFactory(polling).build();
  }

  /** Whether CONDUCTOR_SERVER_URL names a server. */
  public boolean configured() {
    return configured;
  }

  @Override
  public String start(String name, Map<String, Object> input) {
    if (!configured) {
      throw new IllegalStateException("CONDUCTOR_SERVER_URL is not set: workflow " + name + " was not started");
    }
    String id = http.post().uri("/workflow/{name}", name).contentType(MediaType.APPLICATION_JSON).body(input)
        .retrieve().body(String.class);
    return id == null ? "" : id.strip();
  }

  /** A polled task: the part a worker reads. */
  public record Task(String taskId, String workflowInstanceId, Map<String, Object> inputData) {}

  /** A task's result: status is COMPLETED, FAILED or FAILED_WITH_TERMINAL_ERROR. */
  public record Result(String taskId, String workflowInstanceId, String workerId, String status,
      Map<String, Object> outputData, String reasonForIncompletion) {}

  /** Up to one task of the type, waiting on the server up to POLL_WAIT_MS for one to arrive. */
  public List<Task> poll(String taskType, String workerId) {
    List<Task> tasks = poll.get()
        .uri("/tasks/poll/batch/{type}?workerid={w}&count=1&timeout={t}", taskType, workerId, POLL_WAIT_MS)
        .retrieve().body(new ParameterizedTypeReference<List<Task>>() {});
    return tasks == null ? List.of() : tasks;
  }

  public void update(Result result) {
    http.post().uri("/tasks").contentType(MediaType.APPLICATION_JSON).body(result).retrieve().toBodilessEntity();
  }
}
