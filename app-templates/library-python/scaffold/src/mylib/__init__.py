"""mylib: the library's public API is what this module exports."""

__all__ = ["greet"]
__version__ = "0.1.0"


def greet(name: str) -> str:
    """Return a greeting for ``name``.

    >>> greet("Ada")
    'Hello, Ada'
    """
    if not name:
        raise ValueError("name is required")
    return f"Hello, {name}"
