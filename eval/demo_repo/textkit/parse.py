"""A tiny CSV line parser (one line, no embedded newlines)."""
from __future__ import annotations

_EOL = "\r\n"


def parse_csv_line(line: str, delimiter: str = ",") -> list[str]:
    """Split one CSV line into fields.

    Fields may be wrapped in double quotes; a quoted field can contain the delimiter.
    Whitespace around unquoted fields is stripped.
    """
    fields: list[str] = []
    buf: list[str] = []
    in_quotes = False
    quoted = False
    text = line.rstrip(_EOL)
    for ch in text:
        if in_quotes:
            if ch == '"':
                in_quotes = False
            else:
                buf.append(ch)
        elif ch == '"':
            in_quotes = True
            quoted = True
        elif ch == delimiter:
            fields.append(_finish(buf, quoted))
            buf, quoted = [], False
        else:
            buf.append(ch)
    if in_quotes:
        raise ValueError("unterminated quoted field")
    fields.append(_finish(buf, quoted))
    return fields


def _finish(buf: list[str], quoted: bool) -> str:
    s = "".join(buf)
    return s if quoted else s.strip()
