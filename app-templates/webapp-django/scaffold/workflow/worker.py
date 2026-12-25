"""The Conductor worker's tasks: each a thin call into a domain module."""

from notes.domain import count_words


def note_word_count(body: str) -> dict[str, int]:
    """Task `note_word_count` of workflow `note_digest`: the number of words in the note's body."""
    return {"words": count_words(body or "")}


WORKERS = {"note_word_count": note_word_count}
