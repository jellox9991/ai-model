"""Document ingestion (PDF / text / Markdown), chunking with locations, and BM25 retrieval.

Locations are human-readable and are what the model is told to cite:
  PDF        -> "p. 3"
  Markdown   -> "§ Heading name" (falls back to line range)
  plain text -> "lines 10-42"
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css", ".xml", ".yaml", ".yml", ".log", ".rst", ".tex"}
MAX_UPLOAD_BYTES = 50 * 1024 * 1024


class UnsupportedFile(ValueError):
    pass


# ---------------------------------------------------------------- extraction

def extract_units(path: Path, filename: str) -> tuple[str, list[tuple[str, str]]]:
    """Return (kind, [(location, text), ...]) where each unit is a page/section/line block."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return "pdf", _pdf_units(path)
    if ext in TEXT_EXTS or ext == "":
        text = _read_text(path)
        if ext in {".md", ".markdown"}:
            return "markdown", _markdown_units(text)
        return "text", _line_units(text)
    raise UnsupportedFile(f"Unsupported file type '{ext}'. Upload PDF or text files.")


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1256", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


_PRES_FORMS = re.compile("[\ufb50-\ufdff\ufe70-\ufeff]+")
_ARABIC = re.compile("[\u0600-\u06ff]")
_NUM_RUN = re.compile(r"([0-9\u0660-\u0669]+(?:[.,/:\-][0-9\u0660-\u0669]+)*)")


def _visual_runs_to_logical(line: str) -> str:
    """Reverse run order in an Arabic line that also holds numbers (e.g. '.2021 مارس15 افتتحت' ->
    'افتتحت 15 مارس 2021.'). Lines without both Arabic and digits are returned unchanged."""
    if not _ARABIC.search(line) or not _NUM_RUN.search(line):
        return line
    runs = [r.strip() for r in _NUM_RUN.split(line) if r.strip()]
    out = " ".join(reversed(runs))
    return re.sub(r"\s+([.,،؛:!?؟])", r"\1", out)


def _pdf_units(path: Path) -> list[tuple[str, str]]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    units = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text() or ""
        except Exception:  # damaged page: skip but keep numbering
            txt = ""
        # pypdf often returns Arabic as presentation-form glyphs (U+FB50-FDFF, U+FE70-FEFF); fold to normal letters.
        # Such PDFs were drawn in visual order, so mixed Arabic/number lines come out with their runs in
        # left-to-right display order; put them back in reading order.
        if _PRES_FORMS.search(txt):
            txt = _PRES_FORMS.sub(lambda m: unicodedata.normalize("NFKC", m.group()), txt)
            txt = "\n".join(_visual_runs_to_logical(line) for line in txt.split("\n"))
        txt = _clean(txt)
        if txt:
            units.append((f"p. {i}", txt))
    if not units:
        raise UnsupportedFile("No extractable text found in this PDF (it may be scanned images; OCR is not included).")
    return units


def _markdown_units(text: str) -> list[tuple[str, str]]:
    units, heading, buf = [], None, []
    start = 1
    for n, line in enumerate(text.splitlines(), start=1):
        m = re.match(r"^\s{0,3}#{1,6}\s+(.*)", line)
        if m:
            if "".join(buf).strip():
                units.append((f"§ {heading}" if heading else f"lines {start}-{n-1}", _clean("\n".join(buf))))
            heading, buf, start = m.group(1).strip(), [line], n
        else:
            buf.append(line)
    if "".join(buf).strip():
        units.append((f"§ {heading}" if heading else f"lines {start}-{start+len(buf)-1}", _clean("\n".join(buf))))
    return units or [("lines 1-1", "")]


def _line_units(text: str, lines_per_unit: int = 40) -> list[tuple[str, str]]:
    lines = text.splitlines()
    units = []
    for s in range(0, len(lines), lines_per_unit):
        block = "\n".join(lines[s:s + lines_per_unit])
        if block.strip():
            units.append((f"lines {s+1}-{min(s+lines_per_unit, len(lines))}", _clean(block)))
    return units


def _clean(t: str) -> str:
    t = t.replace("\x00", "")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def chunk_units(units: list[tuple[str, str]], chunk_chars: int = 1200, overlap: int = 150) -> list[tuple[str, str]]:
    """Split long units into overlapping chunks that keep the unit's location label."""
    out = []
    for loc, text in units:
        if len(text) <= chunk_chars:
            out.append((loc, text))
            continue
        paras = re.split(r"(?<=[.!?؟\n])\s+", text)
        buf = ""
        for p in paras:
            if len(buf) + len(p) + 1 > chunk_chars and buf:
                out.append((loc, buf.strip()))
                buf = buf[-overlap:] + " " + p
            else:
                buf = (buf + " " + p) if buf else p
            while len(buf) > chunk_chars * 1.5:  # a single huge "sentence"
                out.append((loc, buf[:chunk_chars]))
                buf = buf[chunk_chars - overlap:]
        if buf.strip():
            out.append((loc, buf.strip()))
    return out


# ---------------------------------------------------------------- retrieval

_AR_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_TOKEN = re.compile(r"[\w؀-ۿ]+", re.UNICODE)
_STOP = set("""the a an and or of to in on for is are was were be been it this that with as by at from what which who how when where why do does did
من في على إلى الى عن ما ماذا هل هو هي هذا هذه ذلك التي الذي و أو او ثم كان كانت مع كم لماذا كيف متى أين اين""".split())


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = _AR_DIACRITICS.sub("", text)
    text = re.sub("[إأآٱ]", "ا", text)
    text = text.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    return text


def tokenize(text: str) -> list[str]:
    toks = []
    for t in _TOKEN.findall(normalize(text)):
        if t in _STOP or len(t) < 2:
            continue
        # light Arabic prefix stripping: al-, wal-, bil-, etc.
        if re.match(r"^[؀-ۿ]", t):
            t = re.sub(r"^(وال|بال|كال|فال|لل|ال)(?=..)", "", t)
        toks.append(t)
    return toks


def bm25_rank(query: str, docs: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    q = tokenize(query)
    tdocs = [tokenize(d) for d in docs]
    N = len(tdocs)
    if not N or not q:
        return [0.0] * N
    avgdl = sum(len(d) for d in tdocs) / N or 1
    df = Counter()
    for d in tdocs:
        df.update(set(d))
    scores = []
    for d in tdocs:
        tf = Counter(d)
        s = 0.0
        for term in q:
            if term not in tf:
                continue
            idf = math.log(1 + (N - df[term] + 0.5) / (df[term] + 0.5))
            s += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * len(d) / avgdl))
        scores.append(s)
    return scores


def build_context(query: str, chunks: list[dict], max_chars: int = 24000, top_k: int = 6) -> tuple[str, list[dict]]:
    """Choose document excerpts for the prompt. Small documents are included whole."""
    if not chunks:
        return "", []
    total = sum(len(c["text"]) for c in chunks)
    if total <= max_chars:
        chosen = chunks
    else:
        scores = bm25_rank(query, [c["filename"] + " " + c["text"] for c in chunks])
        order = sorted(range(len(chunks)), key=lambda i: -scores[i])
        chosen, used = [], 0
        for i in order[: max(top_k, 1) * 3]:
            if len(chosen) >= top_k or used + len(chunks[i]["text"]) > max_chars:
                continue
            chosen.append(chunks[i])
            used += len(chunks[i]["text"])
        if not chosen:  # nothing matched: give the beginning of each document
            chosen = chunks[:top_k]
        chosen.sort(key=lambda c: (c["doc_id"], c["idx"]))
    parts = [f"[Source: {c['filename']}, {c['location']}]\n{c['text']}" for c in chosen]
    return "\n\n---\n\n".join(parts), chosen
