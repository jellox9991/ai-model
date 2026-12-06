import pytest

from textkit.stats import reading_time


def test_empty_is_zero():
    assert reading_time("") == 0


def test_rounds_up():
    assert reading_time("word " * 200) == 1
    assert reading_time("word " * 201) == 2
    assert reading_time("one") == 1


def test_custom_wpm():
    assert reading_time("w " * 250, wpm=100) == 3


def test_returns_int():
    assert isinstance(reading_time("a b c"), int)


def test_bad_wpm():
    with pytest.raises(ValueError):
        reading_time("a b", wpm=0)
