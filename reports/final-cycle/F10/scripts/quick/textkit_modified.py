"""User code for the F10 Quick GUI check: plain functions, no UI."""

import re


def word_count(text: str) -> int:
    """Count the words of a text."""
    # User change after generation (F10): punctuation is not a word.
    return len(re.findall(r"[\w']+", text))


def to_fahrenheit(celsius: float = 20.0) -> float:
    """Convert a temperature from Celsius to Fahrenheit."""
    return celsius * 9 / 5 + 32
