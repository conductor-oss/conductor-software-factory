"""Text tools (an example group: replace with the server's own)."""


def word_count(text: str) -> dict[str, int]:
    """Count the words and characters of a text.

    Args:
        text: the text to count.

    Returns:
        {"words": number of words, "characters": number of characters}.
    """
    return {"words": len(text.split()), "characters": len(text)}
