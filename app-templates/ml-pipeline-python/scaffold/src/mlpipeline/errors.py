"""Errors that are facts about the data or the config: a retry fails the same way, so the workers report them as
terminal."""


class DataError(Exception):
    """The data cannot be trained, judged or scored as it is."""
