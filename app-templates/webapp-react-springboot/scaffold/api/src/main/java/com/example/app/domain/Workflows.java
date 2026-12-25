package com.example.app.domain;

import java.util.Map;

/** Starts Conductor workflows (workflow.ConductorClient). The domain sees no HTTP. */
public interface Workflows {
  /** Starts the workflow by name and returns its id. */
  String start(String name, Map<String, Object> input);
}
