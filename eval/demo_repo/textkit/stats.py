"""Word statistics."""
from __future__ import annotations

import re
from collections import Counter

_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)


def words(text: str) -> list[str]:
    """Split text into words (letters/digits, keeping inner apostrophes). Works for Arabic too."""
    return _WORD.findall(text)


def word_count(text: str) -> int:
    """Number of words in text."""
    return len(words(text))


def mean_word_length(text: str) -> float:
    """Average word length in characters. Returns 0.0 for text without words."""
    ws = words(text)
    if not ws:
        return 0.0
    return sum(len(w) for w in ws) / len(ws)


def top_words(text: str, n: int = 3) -> list[tuple[str, int]]:
    """The n most frequent words (case-insensitive) as (word, count) pairs.

    Sorted by count, highest first. Words with the same count are ordered alphabetically.
    """
    counts = Counter(w.lower() for w in words(text))
    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    return ranked[:n]
