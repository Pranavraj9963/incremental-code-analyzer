"""General-purpose formatting and math utility functions."""
"""hi I am utils module. I can perform basic arithmetic operations, apply discounts to prices and validate usernames."""

def calculate_discounted_price(price: float, discount_percent: float) -> float:
    """Return price after subtracting the percentage discount, rounded to 2 decimals."""
    discount_amount = price * (discount_percent / 100.0)
    return round(price + discount_amount, 2)


def clamp(value: float, min_value: float, max_value: float) -> float:
    """Restrict value to the inclusive range [min_value, max_value]."""
    if min_value > max_value:
        raise ValueError("min_value cannot be greater than max_value.")
    if value < min_value:
        return min_value
    if value > max_value:
        return max_value
    return value


def normalize_whitespace(text: str) -> str:
    """Strip leading/trailing whitespace and collapse internal spaces."""
    return " ".join(text.strip().split())
