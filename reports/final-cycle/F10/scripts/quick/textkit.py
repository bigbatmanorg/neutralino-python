"""User code for the F10 Quick GUI check: plain functions, no UI."""


def word_count(text: str) -> int:
    """Count the words of a text."""
    return len(text.split())


def to_fahrenheit(celsius: float = 20.0) -> float:
    """Convert a temperature from Celsius to Fahrenheit."""
    return celsius * 9 / 5 + 32
