import pytest

from textkit.parse import parse_csv_line


def test_simple():
    assert parse_csv_line("a, b ,c") == ["a", "b", "c"]


def test_quoted_delimiter():
    assert parse_csv_line('name,"Smith, John",42') == ["name", "Smith, John", "42"]


def test_empty_fields():
    assert parse_csv_line("a,,c,") == ["a", "", "c", ""]


def test_other_delimiter():
    assert parse_csv_line("x;y;z", delimiter=";") == ["x", "y", "z"]


def test_unterminated():
    with pytest.raises(ValueError):
        parse_csv_line('a,"oops')
