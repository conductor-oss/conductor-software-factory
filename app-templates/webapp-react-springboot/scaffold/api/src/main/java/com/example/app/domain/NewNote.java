package com.example.app.domain;

/** What a caller sends to create a note. */
public record NewNote(String title, String body) {}
