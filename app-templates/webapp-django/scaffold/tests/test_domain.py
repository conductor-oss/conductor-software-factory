import pytest

from notes.domain import InvalidNote, clean_title, count_words, digest_input
from workflow.worker import note_word_count


def test_a_title_is_trimmed() -> None:
    assert clean_title("  Groceries ") == "Groceries"


def test_a_blank_title_is_refused() -> None:
    with pytest.raises(InvalidNote, match="needs a title"):
        clean_title("   ")


def test_a_title_over_200_characters_is_refused() -> None:
    with pytest.raises(InvalidNote):
        clean_title("x" * 201)


def test_words_are_counted_on_whitespace() -> None:
    assert count_words("  one two\nthree\tfour ") == 4
    assert note_word_count("one two three") == {"words": 3}


def test_a_digest_carries_the_note_id_and_body() -> None:
    assert digest_input(7, "hi") == {"noteId": 7, "body": "hi"}
