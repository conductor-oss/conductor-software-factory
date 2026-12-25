package com.example.app.domain;

import java.time.OffsetDateTime;

/** One note. {@code wordCount} is null until the notes_indexing workflow has counted it. */
public record Note(long id, String title, String body, Integer wordCount, OffsetDateTime createdAt) {}
