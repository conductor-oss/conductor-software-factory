def summarize(text: str) -> dict:
    """Count the lines and whitespace-separated words in text."""
    return {"lines": len(text.splitlines()), "words": len(text.split())}
