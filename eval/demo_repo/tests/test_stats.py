from textkit.stats import mean_word_length, top_words, word_count, words


def test_word_count_basic():
    assert word_count("Hello, world! It's a test.") == 5


def test_word_count_arabic():
    assert word_count("مرحبا بالعالم، كيف الحال؟") == 4


def test_word_count_empty():
    assert word_count("   ") == 0


def test_words_keeps_apostrophes():
    assert words("don't stop") == ["don't", "stop"]


def test_mean_word_length():
    assert mean_word_length("ab abcd") == 3.0
    assert mean_word_length("") == 0.0


def test_top_words_counts():
    assert top_words("a b a c a b", n=2) == [("a", 3), ("b", 2)]


def test_top_words_ties_alphabetical():
    # pear, apple and fig all appear twice: ties must be broken alphabetically
    text = "pear apple fig pear apple fig kiwi"
    assert top_words(text, n=3) == [("apple", 2), ("fig", 2), ("pear", 2)]
