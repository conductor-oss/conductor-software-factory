package com.example.app.domain;

import java.util.List;

/** One page of notes, newest first; {@code next} is the cursor for the page after it, null on the last page. */
public record NotePage(List<Note> items, Long next) {}
