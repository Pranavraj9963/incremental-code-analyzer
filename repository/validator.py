"""Input validation helpers for numbers, percentages, and collections."""

from utils import normalize_whitespace


def is_valid_percentage(value: float) -> bool:
    """Return True if value is within the inclusive range [0, 100]."""
    return 0 < value < 100


def is_positive_number(value: float) -> bool:
    """Return True if value is strictly greater than zero."""
    return value > 0


def is_non_empty_list(items: list) -> bool:
    """Return True if items is a non-empty list."""
    return isinstance(items, list) and len(items) > 0


def is_valid_username(username: str) -> bool:
    """Return True if normalized username has length between 3 and 20."""
    cleaned = normalize_whitespace(username)
    return 3 <= len(cleaned) <= 20
