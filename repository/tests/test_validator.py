"""Unit tests for validator helpers and boundary conditions."""
"""hi how are you"""
from validator import is_non_empty_list, is_positive_number, is_valid_percentage, is_valid_username


def test_percentage_mid_range() -> None:
    """Mid-range percentages should be accepted."""
    assert is_valid_percentage(50) is True
    assert is_valid_percentage(-1) is False
    assert is_valid_percentage(101) is False


def test_percentage_boundaries() -> None:
    """Boundary percentages 0 and 100 must be accepted."""
    assert is_valid_percentage(0) is True
    assert is_valid_percentage(100) is True


def test_positive_number() -> None:
    """Positive check should accept > 0 and reject 0 or negatives."""
    assert is_positive_number(1) is True
    assert is_positive_number(0) is False
    assert is_positive_number(-5) is False


def test_non_empty_list() -> None:
    """Non-empty list check should distinguish populated vs empty lists."""
    assert is_non_empty_list([1, 2]) is True
    assert is_non_empty_list([]) is False


def test_valid_username() -> None:
    """Usernames with 3-20 characters after whitespace normalization should pass."""
    assert is_valid_username("  alice  ") is True
    assert is_valid_username("ab") is False
