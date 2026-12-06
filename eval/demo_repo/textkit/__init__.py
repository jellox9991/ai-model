"""textkit - small text utilities (word stats, slugs, CSV line parsing)."""
from .parse import parse_csv_line
from .slug import slugify
from .stats import mean_word_length, top_words, word_count

__all__ = ["word_count", "mean_word_length", "top_words", "slugify", "parse_csv_line"]
__version__ = "0.3.0"
