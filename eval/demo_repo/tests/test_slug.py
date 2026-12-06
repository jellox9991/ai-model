from textkit.slug import slugify


def test_basic():
    assert slugify("Hello World!") == "hello-world"


def test_accents():
    assert slugify("Café  Crème") == "cafe-creme"


def test_arabic():
    assert slugify("مَرْحَبًا بالعالم") == "مرحبا-بالعالم"


def test_mixed_and_sep():
    assert slugify("Python و البيانات 2024", sep="_") == "python_و_البيانات_2024"


def test_max_len():
    assert slugify("a" * 10 + " " + "b" * 10, max_len=12) == "aaaaaaaaaa-b"
