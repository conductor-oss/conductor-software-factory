import pytest

from mylib import greet


def test_greet_greets_by_name():
    assert greet("Ada") == "Hello, Ada"


def test_greet_without_a_name_is_an_error():
    with pytest.raises(ValueError):
        greet("")
