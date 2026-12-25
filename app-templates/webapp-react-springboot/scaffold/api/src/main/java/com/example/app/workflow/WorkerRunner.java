package com.example.app.workflow;

import java.net.InetAddress;
import java.net.UnknownHostException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.SmartLifecycle;
import org.springframework.stereotype.Component;

/**
 * Polls Conductor for each {@link TaskWorker}'s task type on its own thread while the application runs. On shutdown
 * it stops polling and waits, with no deadline, for the task in flight to finish and its result to be reported.
 * Turned off by CONDUCTOR_WORKERS_ENABLED=false (tests, or an instance that only serves the API), and off while
 * CONDUCTOR_SERVER_URL is not set.
 */
@Component
public class WorkerRunner implements SmartLifecycle {
  /** The polling interval after a failed poll or update, before trying again. */
  private static final Duration ERROR_PAUSE = Duration.ofSeconds(1);
  private static final Logger log = LoggerFactory.getLogger(WorkerRunner.class);

  private final ConductorClient conductor;
  private final List<TaskWorker> workers;
  private final boolean enabled;
  private final String workerId;
  private final List<Thread> threads = new ArrayList<>();
  private volatile boolean running;

  public WorkerRunner(ConductorClient conductor, List<TaskWorker> workers,
      @Value("${conductor.workers-enabled}") boolean enabled) {
    this.conductor = conductor;
    this.workers = workers;
    this.enabled = enabled;
    this.workerId = hostname();
  }

  @Override
  public void start() {
    running = true;
    if (!enabled) {
      log.warn("Conductor workers are off (CONDUCTOR_WORKERS_ENABLED=false)");
      return;
    }
    if (!conductor.configured()) {
      log.warn("Conductor workers are off: CONDUCTOR_SERVER_URL is not set");
      return;
    }
    for (TaskWorker w : workers) {
      threads.add(Thread.ofVirtual().name("worker-" + w.taskType()).start(() -> loop(w)));
    }
  }

  @Override
  public void stop() {
    running = false;
    for (Thread t : threads) {
      try {
        t.join();
      } catch (InterruptedException e) {
        Thread.currentThread().interrupt();
        return;
      }
    }
  }

  @Override
  public boolean isRunning() {
    return running;
  }

  private void loop(TaskWorker w) {
    while (running) {
      List<ConductorClient.Task> tasks;
      try {
        tasks = conductor.poll(w.taskType(), workerId);
      } catch (RuntimeException e) {
        log.warn("poll failed taskType={}: {}", w.taskType(), e.toString());
        pause();
        continue;
      }
      for (ConductorClient.Task t : tasks) {
        runOne(w, t);
      }
    }
  }

  private void runOne(TaskWorker w, ConductorClient.Task t) {
    ConductorClient.Result result;
    try {
      Map<String, Object> out = w.execute(t.inputData() == null ? Map.of() : t.inputData());
      result = new ConductorClient.Result(t.taskId(), t.workflowInstanceId(), workerId, "COMPLETED", out, null);
    } catch (RuntimeException e) {
      log.warn("task failed taskType={} taskId={}: {}", w.taskType(), t.taskId(), e.toString());
      result = new ConductorClient.Result(t.taskId(), t.workflowInstanceId(), workerId, "FAILED", Map.of(),
          e.getMessage());
    }
    // A task taken is reported even during shutdown, until the server has it.
    while (true) {
      try {
        conductor.update(result);
        return;
      } catch (RuntimeException e) {
        log.warn("task result not reported taskId={}; reporting again: {}", t.taskId(), e.toString());
        pause();
      }
    }
  }

  private static void pause() {
    try {
      Thread.sleep(ERROR_PAUSE);
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
    }
  }

  private static String hostname() {
    try {
      return InetAddress.getLocalHost().getHostName();
    } catch (UnknownHostException e) {
      return "app";
    }
  }
}
