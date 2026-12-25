# mylib

A Python library.

## Install

    uv add mylib

## Use

    from mylib import greet
    greet("Ada")  # "Hello, Ada"

## Develop

    uv sync
    uv run ruff check . && uv run mypy src && uv run pytest

## Dependencies

None at run time.
