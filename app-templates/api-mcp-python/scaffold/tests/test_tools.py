import asyncio

import pytest

from app.server import mcp
from app.tools.text import word_count


def test_word_count_counts_words_and_characters():
    assert word_count("hello there world") == {"words": 3, "characters": 17}


def test_word_count_of_nothing_is_zero():
    assert word_count("") == {"words": 0, "characters": 0}


def test_the_server_lists_exactly_its_tools():
    names = sorted(t.name for t in asyncio.run(mcp.list_tools()))
    assert names == ["word_count"]


@pytest.mark.parametrize("tool", asyncio.run(mcp.list_tools()), ids=lambda t: t.name)
def test_every_tool_is_documented(tool):
    assert tool.description and tool.description.strip()
