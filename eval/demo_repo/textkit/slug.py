"""URL slugs that keep Arabic (and other) letters."""
from __future__ import annotations

import re
import unicodedata

_AR_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")


def slugify(text: str, sep: str = "-", max_len: int = 60) -> str:
    """Lowercase slug: letters and digits from any script, other runs replaced by `sep`.

    Latin accents are removed ("Café" -> "cafe"); Arabic letters are kept, but harakat and
    tatweel are dropped ("مَرْحَبًا بالعالم" -> "مرحبا-بالعالم").
    """
    text = _AR_DIACRITICS.sub("", text)
    out = []
    for ch in unicodedata.normalize("NFKD", text):
        if unicodedata.combining(ch):
            continue
        out.append(ch.lower() if ch.isalnum() else " ")
    slug = sep.join("".join(out).split())
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip(sep)
    return slug
