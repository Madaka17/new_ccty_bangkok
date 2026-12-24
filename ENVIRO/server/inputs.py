"""Checks for values a request sends: numbers SQLite can store, and text that encodes as UTF-8."""

LIMIT = 1e12  # SQLite stores integers up to 2**63, and NaN or Infinity never pass the range test


class BadInput(Exception):
    pass


def num(value, cast=float):
    try:
        n = cast(value)
    except (ValueError, TypeError, OverflowError):
        raise BadInput() from None
    if not -LIMIT < n < LIMIT:
        raise BadInput()
    return n


def text(value):
    # A lone surrogate such as "\ud800" passes JSON but cannot be encoded for SQLite or the hash
    if not isinstance(value, str):
        raise BadInput()
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise BadInput() from None
    return value
