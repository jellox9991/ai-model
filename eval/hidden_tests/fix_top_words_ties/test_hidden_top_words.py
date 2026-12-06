from textkit.stats import top_words


def test_ties_alphabetical_hidden():
    assert top_words("zeta beta alpha zeta beta alpha", n=3) == [("alpha", 2), ("beta", 2), ("zeta", 2)]


def test_count_first_then_alpha():
    assert top_words("b c c a a a d b", n=4) == [("a", 3), ("b", 2), ("c", 2), ("d", 1)]


def test_case_insensitive_and_short_text():
    assert top_words("Dog dog CAT", n=5) == [("dog", 2), ("cat", 1)]


def test_arabic_ties():
    assert top_words("ب أ ب أ ت", n=2) == [("أ", 2), ("ب", 2)]
