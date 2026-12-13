"""Scorecard scoring rules. Pure functions, no model needed.

The same rules are implemented in JavaScript in mentis-web/src/scorecard-lib.js (used by the in-browser scorecard).
eval/scorecard/score_cases.json holds shared examples that both implementations must score identically:
`python -m pytest eval/scorecard` and `node mentis-web/tests/unit.mjs` check them. Change both files together.

Item check types (see questions.json):
  {"type": "choice", "answer": "C"}            first answer letter the reply commits to must equal "C"
  {"type": "number", "answer": 18}             "Answer: <n>" (or the last number in the reply) must equal 18
  {"type": "rules", ...}                       each rule is one check; score = share passed:
      expect_all [regex...]   each must match       expect_any [regex...]  at least one must match
      expect_none [regex...]  none may match        lang "en"|"ar"         main language of the reply
      max_words / min_words   word count            bullets N              exactly N bullet/numbered lines
      lines N                 exactly N non-empty lines                    json_keys [...]  JSON object with these keys
Regexes are case-insensitive and multiline (^ and $ match at line breaks).
"""
from __future__ import annotations

import json
import math
import re
import statistics
import unicodedata

CATEGORIES = ["knowledge", "math", "reasoning", "arabic", "real_use"]
CATEGORY_LABELS = {"knowledge": "Knowledge", "math": "Math", "reasoning": "Reasoning", "arabic": "Arabic",
                   "real_use": "Real use"}

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_TASHKEEL = re.compile("[\u064B-\u0652\u0670\u0640]")  # harakat, superscript alef, tatweel
_THINK = re.compile(r"<think>[\s\S]*?(</think>|$)")
_CODE = re.compile(r"```[\s\S]*?(```|$)")
_FLAGS = re.I | re.M


def normalize(text: str) -> str:
    """NFKC (folds Arabic presentation forms and full-width chars), Arabic-Indic digits -> 0-9, no tashkeel/tatweel,
    hidden <think> blocks removed, Arabic punctuation mapped to ASCII, CRLF -> LF."""
    t = unicodedata.normalize("NFKC", text or "")
    t = _THINK.sub("", t)
    t = t.translate(_AR_DIGITS)
    t = _TASHKEEL.sub("", t)
    t = t.replace("\u066B", ".").replace("\u066C", ",").replace("\u060C", ",").replace("\r\n", "\n")
    return t.strip()


def _strip_md(t: str) -> str:
    return re.sub(r"[*_`]", "", t)


_ANSWER_WORD = r"(?:[Aa]nswer|ANSWER|[Ff]inal answer|الإجابة|الاجابة|الجواب|الإجابة الصحيحة|الخيار الصحيح)"


def extract_choice(text: str) -> str | None:
    """The option letter (A-E) the reply commits to, or None."""
    t = _strip_md(normalize(text))
    m = re.search(_ANSWER_WORD + r"\s*(?:is|هي|هو)?\s*[:：]?\s*(?:option\s*)?\(?([A-E])\)?(?![A-Za-z])", t)
    if m:
        return m.group(1)
    m = re.match(r"\s*\(?([A-E])\)?(?:[.):،,\n]|\s*$|\s+[-–—])", t)
    if m:
        return m.group(1)
    m = re.search(r"(?:[Oo]ption|[Cc]hoice|الخيار)\s*\(?([A-E])\)?(?![A-Za-z])", t)
    if m:
        return m.group(1)
    m = re.search(r"(?:correct|right) (?:answer|option|choice) is\s*\(?([A-E])\)?(?![A-Za-z])", t)
    return m.group(1) if m else None


_NUM = r"-?\d[\d,]*(?:\.\d+)?|-?\.\d+"


def _to_float(s: str) -> float | None:
    s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def extract_number(text: str) -> float | None:
    """The final numeric answer: the last 'Answer: <n>' if there is one, else the last number in the reply."""
    t = _strip_md(normalize(text))
    hits = list(re.finditer(_ANSWER_WORD + r"\s*(?:is|هي|هو)?\s*[:：=]?\s*[$€£]?\s*(" + _NUM + ")", t))
    if hits:
        return _to_float(hits[-1].group(1))
    m = re.search(r"\\boxed\{\s*[$]?(" + _NUM + r")", t)
    if m:
        return _to_float(m.group(1))
    nums = re.findall(_NUM, t)
    return _to_float(nums[-1]) if nums else None


def arabic_ratio(text: str) -> float | None:
    t = _CODE.sub("", text)
    ar = len(re.findall(r"[\u0600-\u06FF]", t))
    lat = len(re.findall(r"[A-Za-z]", t))
    return ar / (ar + lat) if ar + lat else None


def word_count(text: str) -> int:
    return len([w for w in re.split(r"\s+", text) if re.search(r"[^\W_]", w)])


def bullet_count(text: str) -> int:
    return len(re.findall(r"^\s*(?:[-*•–]|\d+[.)])\s+\S", text, re.M))


def line_count(text: str) -> int:
    return len([l for l in text.split("\n") if l.strip()])


def find_json(text: str):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        if not cand:
            continue
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
        except ValueError:
            pass
    return None


def _re(p: str, t: str) -> bool:
    return re.search(p, t, _FLAGS) is not None


def score_item(item: dict, response: str) -> dict:
    """-> {score 0..1, correct bool, checks {name: bool}, extracted}"""
    chk = item["check"]
    t = normalize(response)
    checks: dict[str, bool] = {}
    extracted = None
    if chk["type"] == "choice":
        extracted = extract_choice(t)
        checks["answer"] = extracted == chk["answer"]
    elif chk["type"] == "number":
        extracted = extract_number(t)
        want = float(chk["answer"])
        checks["answer"] = extracted is not None and abs(extracted - want) <= 1e-6 * max(1.0, abs(want))
    elif chk["type"] == "rules":
        for i, p in enumerate(chk.get("expect_all", [])):
            checks[f"expect_all[{i}]"] = _re(p, t)
        if chk.get("expect_any"):
            checks["expect_any"] = any(_re(p, t) for p in chk["expect_any"])
        for i, p in enumerate(chk.get("expect_none", [])):
            checks[f"expect_none[{i}]"] = not _re(p, t)
        if chk.get("lang"):
            r = arabic_ratio(t)
            checks["lang"] = r is not None and ((r > 0.5) if chk["lang"] == "ar" else (r < 0.5))
        if "max_words" in chk:
            checks["max_words"] = word_count(t) <= chk["max_words"]
        if "min_words" in chk:
            checks["min_words"] = word_count(t) >= chk["min_words"]
        if "bullets" in chk:
            checks["bullets"] = bullet_count(t) == chk["bullets"]
        if "lines" in chk:
            checks["lines"] = line_count(t) == chk["lines"]
        if "json_keys" in chk:
            obj = find_json(t)
            checks["json_keys"] = obj is not None and all(k in obj for k in chk["json_keys"])
    else:
        raise ValueError(f"unknown check type {chk['type']!r} in {item.get('id')}")
    if not t:
        checks = {k: False for k in checks} or {"answer": False}
    passed = sum(checks.values())
    score = passed / len(checks) if checks else 0.0
    return {"score": _round(score, 4), "correct": passed == len(checks), "checks": checks, "extracted": extracted}


def _round(x: float, nd: int) -> float:
    """Round half up, like JavaScript's Math.round (Python's round() rounds half to even)."""
    f = 10 ** nd
    return math.floor(x * f + 0.5) / f


def _median(xs):
    xs = [x for x in xs if isinstance(x, (int, float)) and not isinstance(x, bool)]
    return _round(statistics.median(xs), 3) if xs else None


def pick_items(items: list[dict], per_category: int = 0) -> list[dict]:
    """All items, or the first `per_category` of each category (a quick run)."""
    if not per_category:
        return items
    seen: dict[str, int] = {}
    out = []
    for it in items:
        seen[it["category"]] = seen.get(it["category"], 0) + 1
        if seen[it["category"]] <= per_category:
            out.append(it)
    return out


def summarize(items: list[dict], scored: list[dict]) -> dict:
    """items: the question set rows that were run; scored: one dict per item with score/correct + speed fields.
    Overall = mean of the category scores (each category weighs the same), 0-100."""
    cats: dict[str, dict] = {}
    for it, s in zip(items, scored):
        c = cats.setdefault(it["category"], {"n": 0, "correct": 0, "sum": 0.0})
        c["n"] += 1
        c["correct"] += 1 if s.get("correct") else 0
        c["sum"] += s.get("score") or 0.0
    out = {}
    for name in CATEGORIES + sorted(set(cats) - set(CATEGORIES)):
        if name in cats:
            c = cats[name]
            out[name] = {"score": _round(100 * c["sum"] / c["n"], 1), "n": c["n"], "correct": c["correct"]}
    overall = _round(sum(v["score"] for v in out.values()) / len(out), 1) if out else None
    speed = {
        "ttft_p50_s": _median([s.get("ttft_s") for s in scored]),
        "tps_p50": _median([s.get("gen_tps") for s in scored]),
        "total_s": _round(sum(s.get("total_s") or 0 for s in scored), 1),
        "errors": sum(1 for s in scored if s.get("error")),
    }
    return {"overall": overall, "categories": out, "speed": speed, "n": len(scored)}
