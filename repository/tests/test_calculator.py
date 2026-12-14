"""Unit tests for calculator operations and seeded bug verification."""
"""hi how are you 
"""
import pytest

from calculator import add, apply_discount, average, divide, multiply, subtract


def test_basic_arithmetic() -> None:
    """Verify addition, subtraction, multiplication, and valid division."""
    assert add(2, 3) == 5
    assert subtract(10, 4) == 6
    assert multiply(3, 5) == 15
    assert divide(10, 2) == 5.0


def test_divide_by_zero_raises_value_error() -> None:
    """Division by zero should raise a clear ValueError rather than crashing."""
    with pytest.raises(ValueError, match="Cannot divide by zero"):
        divide(10, 0)


def test_apply_discount_valid() -> None:
    """Applying a 20% discount on 100.0 should return 80.0."""
    assert apply_discount(100.0, 20.0) == 80.0


def test_apply_discount_zero_percent() -> None:
    """Applying a 0% discount (boundary value) should return original price."""
    assert apply_discount(50.0, 0.0) == 50.0


def test_average() -> None:
    """Average of a non-empty list should match arithmetic mean."""
    assert average([2.0, 4.0, 6.0]) == 4.0


def test_average_empty_raises() -> None:
    """Average of an empty list should raise ValueError."""
    with pytest.raises(ValueError, match="empty"):
        average([])
