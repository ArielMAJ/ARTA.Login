"""Recognizes a key that can't protect the logins."""

MIN_LENGTH = 32


def is_weak(key: str | None) -> bool:
    return not key or len(key) < MIN_LENGTH
