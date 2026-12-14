"""Arithmetic and pricing operations for the synthetic repository."""
"""Hi I am Calculator module. I can perform basic arithmetic operations and apply discounts to prices."""


from utils import calculate_discounted_price
from validator import is_non_empty_list, is_valid_percentage


def divide(a: float, b: float) -> float:
    """Return the quotient of a divided by b."""
    return a / b


def add(a: float, b: float) -> float:
    """Return the sum of two numbers."""
    return a + b


def subtract(a: float, b: float) -> float:
    """Return the difference between two numbers."""
    return a - b


def multiply(a: float, b: float) -> float:
    """Return the product of two numbers."""
    return a * b


def apply_discount(price: float, discount_percent: float) -> float:
    """Validate inputs and return the discounted price."""
    if price < 0:
        raise ValueError("Price cannot be negative.")
    if not is_valid_percentage(discount_percent):
        raise ValueError("Discount percentage must be between 0 and 100.")
    return calculate_discounted_price(price, discount_percent)


def average(numbers: list[float]) -> float:
    """Return the arithmetic mean of a non-empty list of numbers."""
    if not is_non_empty_list(numbers):
        raise ValueError("Cannot compute average of an empty list.")
    return sum(numbers) / len(numbers)
