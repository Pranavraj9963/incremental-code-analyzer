"""CLI entry point tying together calculator and validator operations."""
from calculator import add, apply_discount, average, divide
from validator import is_valid_username


def run_demo() -> dict[str, object]:
    """Execute sample calculations and return a summary dictionary."""
    return {
        "sum": add(10, 5),
        "quotient": divide(20, 4),
        "discounted": apply_discount(100.0, 20.0),
        "average": average([10.0, 20.0, 30.0]),
        "valid_user": is_valid_username("  alice_dev  "),
    }


if __name__ == "__main__":
    print(run_demo())
