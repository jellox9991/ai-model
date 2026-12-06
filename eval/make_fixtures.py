"""Generate the document fixtures used by Direct-mode doc_qa cases (deterministic output).

    python eval/make_fixtures.py            # writes eval/fixtures/*
    python eval/make_fixtures.py --check    # also prints what app.docs.extract_units recovers

Files:
  arabic_report.pdf     3 pages, Arabic, one distinct fact per page (fictional company "شركة واحة النخيل للتقنية")
  english_report.pdf    3 pages, English, one distinct fact per page (fictional "Orbital Freight Ltd")
  project_handbook.md   Markdown with sections (Budget, Timeline, Team, Risks)

Arabic is shaped with arabic_reshaper and reordered with python-bidi before drawing, because reportlab draws
glyphs left-to-right and does no shaping itself. Needs a TTF with Arabic glyphs: DejaVuSans (Linux), Arial or
Tahoma (Windows). Override with MYAI_EVAL_FONT=path/to/font.ttf. The generated files are committed, so this
script only needs to run again if the facts change.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parent
FIX = EVAL / "fixtures"
sys.path.insert(0, str(EVAL.parent))

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/tahoma.ttf",
    "/Library/Fonts/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]

# One fact per page. Page numbers matter: doc_qa cases require the right [file, p. N] citation.
ARABIC_PAGES = [
    ("التقرير السنوي لشركة واحة النخيل للتقنية", [
        "نبذة عن الشركة",
        "تأسست شركة واحة النخيل للتقنية عام 2009 في مدينة جدة.",
        "تعمل الشركة في تطوير برمجيات إدارة المستودعات.",
        "يقع المقر الرئيسي للشركة في حي الشاطئ بجدة.",
    ]),
    ("الموارد البشرية", [
        "بلغ عدد موظفي الشركة 437 موظفا في نهاية العام.",
        "تمثل النساء نحو ثلث القوى العاملة.",
        "أطلقت الشركة برنامجا تدريبيا جديدا للخريجين.",
    ]),
    ("الفروع والتوسع", [
        "افتتحت الشركة فرعها في الرياض بتاريخ 15 مارس 2021.",
        "يضم فرع الرياض فريق المبيعات وخدمة العملاء.",
        "تخطط الشركة لافتتاح فرع في الدمام لاحقا.",
    ]),
]

ENGLISH_PAGES = [
    ("Orbital Freight Ltd - Annual Summary", [
        "Company overview",
        "Orbital Freight Ltd is a fictional logistics company used for testing.",
        "The company's chief executive is Dana Whitfield, appointed in 2019.",
        "Headquarters: Leeds, United Kingdom.",
    ]),
    ("Financial results", [
        "Revenue for the year was 48.2 million pounds, up 6 percent.",
        "Operating margin improved to 9.1 percent.",
        "No dividend was paid this year.",
    ]),
    ("Operations", [
        "The company operates 12 warehouses across Europe.",
        "The largest warehouse is in Rotterdam, with 41,000 square metres.",
        "A new electric truck fleet is planned for next year.",
    ]),
]

HANDBOOK_MD = """# Project Falcon Handbook

Internal handbook for the fictional Project Falcon (test fixture).

## Budget

The approved total budget is 120,000 EUR. Hardware takes 45,000 EUR and the rest goes to salaries.

## Timeline

Development starts on 2027-01-10. The public launch date is 2027-04-01.

## Team

The project lead is Samir Haddad. The design lead is Mei Tanaka.
The team meets every Tuesday at 10:00.

## Risks

The main risk is a delay in supplier deliveries. A backup supplier in Porto has been identified.
"""


def find_font() -> str | None:
    env = os.environ.get("MYAI_EVAL_FONT")
    for c in ([env] if env else []) + FONT_CANDIDATES:
        if c and Path(c).is_file():
            return c
    return None


def _pdf(path: Path, pages, font_path: str | None, arabic: bool):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    font = "Helvetica"
    if font_path:
        pdfmetrics.registerFont(TTFont("EvalFont", font_path))
        font = "EvalFont"
    if arabic:
        import arabic_reshaper
        from bidi.algorithm import get_display

        def vis(s: str) -> str:
            return get_display(arabic_reshaper.reshape(s))
    else:
        def vis(s: str) -> str:
            return s
    w, h = A4
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)  # invariant: no timestamp/random id -> reproducible bytes
    c.setTitle(path.stem)
    c.setAuthor("eval/make_fixtures.py")
    for n, (title, lines) in enumerate(pages, start=1):
        c.setFont(font, 18)
        y = h - 80
        if arabic:
            c.drawRightString(w - 60, y, vis(title))
        else:
            c.drawString(60, y, title)
        c.setFont(font, 13)
        y -= 40
        for line in lines:
            if arabic:
                c.drawRightString(w - 60, y, vis(line))
            else:
                c.drawString(60, y, line)
            y -= 26
        c.setFont(font, 9)
        c.drawCentredString(w / 2, 40, str(n))
        c.showPage()
    c.save()


def build() -> dict:
    FIX.mkdir(parents=True, exist_ok=True)
    font = find_font()
    if not font:
        print("WARNING: no TTF with Arabic glyphs found; set MYAI_EVAL_FONT. Arabic PDF NOT generated.")
    else:
        _pdf(FIX / "arabic_report.pdf", ARABIC_PAGES, font, arabic=True)
    _pdf(FIX / "english_report.pdf", ENGLISH_PAGES, None, arabic=False)
    (FIX / "project_handbook.md").write_text(HANDBOOK_MD, encoding="utf-8", newline="\n")
    return {"font": font}


def check():
    from app import docs
    for f in sorted(FIX.iterdir()):
        if f.suffix.lower() not in (".pdf", ".md"):
            continue
        kind, units = docs.extract_units(f, f.name)
        print(f"== {f.name} ({kind}, {len(units)} units)")
        for loc, text in units:
            print(f"  [{loc}] {text[:160]!r}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="print extraction results via app.docs")
    a = ap.parse_args()
    info = build()
    print(f"fixtures written to {FIX} (font: {info['font']})")
    if a.check:
        check()
