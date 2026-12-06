"""F10: the user's own function, kept across regeneration."""

from quick_app.functions.textkit import to_fahrenheit, word_count


def test_word_count_ignores_punctuation() -> None:
    assert word_count("Hello , world - again!") == 3


def test_to_fahrenheit() -> None:
    assert to_fahrenheit(100) == 212
