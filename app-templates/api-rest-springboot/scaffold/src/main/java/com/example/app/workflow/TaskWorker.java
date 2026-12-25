package com.example.app.workflow;

import java.util.Map;

/**
 * One Conductor task type this service executes. A worker only translates the task's input and output and calls the
 * domain for the work; a thrown exception fails the task, and Conductor retries it as its task definition says.
 */
public interface TaskWorker {
  String taskType();

  Map<String, Object> execute(Map<String, Object> input);
}
