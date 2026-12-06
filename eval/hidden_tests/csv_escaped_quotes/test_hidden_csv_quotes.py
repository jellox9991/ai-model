from textkit.parse import parse_csv_line


def test_escaped_quotes_hidden():
    assert parse_csv_line('1,"He said ""no""",x') == ["1", 'He said "no"', "x"]


def test_only_escaped_quotes():
    assert parse_csv_line('"""quoted"""') == ['"quoted"']


def test_empty_quoted_field():
    assert parse_csv_line('x,"",y') == ["x", "", "y"]


def test_old_behaviour_kept():
    assert parse_csv_line('name,"Smith, John",42') == ["name", "Smith, John", "42"]
    assert parse_csv_line("a, b ,c") == ["a", "b", "c"]
