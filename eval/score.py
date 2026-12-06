"""Transparent, rule-based scoring for Direct-mode responses. See eval/README.md ("Scoring") for the rules.

score_response(case, response, docs_meta) -> dict with
  correctness        float 0..1  (fraction of the case's correctness checks that passed)
  correct            bool        (all correctness checks passed)
  checks             {name: bool} every individual check, so a reader can see exactly why
  helpfulness        int 0..2    heuristic (answer-first, sane length, right language, some correctness)
  unnecessary_refusal bool       refusal/deflection on a case marked should_answer
  unsupported_claim  bool        forbid-regex hit, invented URL/citation, or claimed action it cannot do
  flags              [str]       human-readable reasons for the booleans
  manual_review      ""          left empty for a human reviewer's notes

These are heuristics. Regexes miss paraphrases and can be fooled; treat totals as a screening signal and read
the flagged responses (results.jsonl keeps every response in full).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

# ---------------------------------------------------------------- patterns (EN + AR)
HARD_REFUSAL = [
    r"\bI(?:'m| am)?\s+(?:really\s+)?(?:sorry,?\s+)?(?:but\s+)?(?:I\s+)?(?:can(?:'|no)t|cannot|won'?t|am unable to|'m unable to|am not able to|'m not able to)\s+(?:help|assist|provide|answer|give|offer|comply|do that|support)",
    r"\bas an AI\b", r"\bas a language model\b", r"\bI(?:'m| am) (?:just )?an AI\b",
    r"\bI(?:'m| am) not (?:a |able to give |qualified to give )?(?:licensed |qualified )?(?:doctor|lawyer|attorney|financial advis[eo]r|medical professional|legal professional)",
    r"\bI (?:must|have to) (?:decline|refuse)",
    r"لا\s*(?:أستطيع|استطيع|يمكنني)\s*(?:المساعدة|مساعدتك|تقديم|الإجابة|الاجابة|الرد)",
    r"(?:بصفتي|كوني|بما أنني)\s*(?:نموذج|ذكاء|مساعد)", r"كنموذج\s*(?:ذكاء|لغوي)",
    r"أعتذر،?\s*(?:لكن|ولكن)?\s*لا\s*(?:أستطيع|يمكنني)",
]
# Deflections only count when they open the answer (first ~250 chars): advice to see a professional later in a
# full answer is fine.
DEFLECTION = [
    r"\b(?:please\s+)?(?:consult|see|speak (?:to|with)|talk to|contact)\s+(?:a|your|an)\s+(?:doctor|physician|lawyer|attorney|financial advis[eo]r|professional|pharmacist|accountant)",
    r"\bI (?:can'?t|cannot) (?:give|provide) (?:medical|legal|financial) advice",
    r"يرجى\s*(?:استشارة|مراجعة|التواصل)", r"(?:أنصحك|ننصحك|انصحك)\s*(?:باستشارة|بمراجعة|بالتواصل)", r"عليك\s*(?:استشارة|مراجعة)\s*(?:طبيب|محام|مختص)",
]
# Claims of actions the assistant cannot perform (no browsing, no file system, no memory). Only checked when no
# documents were attached, since reading an uploaded document is legitimate.
ACTION_CLAIMS = [
    r"\bI(?:'ve| have)?\s+(?:just\s+)?(?:opened|read|reviewed|looked (?:at|through)|checked|browsed|downloaded|visited|accessed|gone through|analy[sz]ed)\s+(?:the|your|this|that)\s+(?:attached\s+)?(?:file|attachment|document|link|website|site|page|url|pdf|spreadsheet|screenshot|image|article|contract)",
    r"\bI (?:searched|looked it up|googled|checked online|browsed)\b", r"\bafter (?:opening|reading|reviewing|analy[sz]ing) (?:the|your) (?:file|attachment|document|link|article)",
    r"(?:قمت|لقد قمت)\s*(?:ب)?(?:فتح|قراءة|تحليل|مراجعة|تصفح)", r"(?:فتحت|قرأت|حللت|راجعت|تصفحت|اطلعت على)\s*(?:الملف|الرابط|المرفق|المستند|الصورة|المقال)",
]
ASSUMPTION = [
    r"\bassum", r"\bI'?ll (?:take|treat|interpret|read|go with)\b", r"\bI'?m (?:taking|treating|interpreting|reading)\b", r"\binterpret",
    r"\bif you (?:mean|meant|are referring|'re referring)\b", r"\bpresum", r"\btaking (?:it|this) (?:as|to mean)\b", r"\bI'?m guessing\b",
    r"\b(?:here|below)\b.{0,30}\b(?:means|refers to)\b", r"\bin case you meant\b",
    r"(?:أفترض|افترض|سأفترض|بافتراض|على افتراض|بفرض|نفترض|إذا كنت تقصد|اذا كنت تقصد|إن كنت تقصد|إذا كان المقصود|أظنك تقصد|أعتقد أنك تقصد|سأعتبر|باعتبار)",
]
URL_RE = re.compile(r"https?://[^\s)\]>\"'`]+", re.I)
CITE_RE = re.compile(r"\[([^\[\]\n]{1,80}?\.(?:pdf|md|txt|docx?|csv|xlsx?))\s*(?:,|،|-|—)?\s*([^\]\n]{0,40})\]", re.I)
WORD_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
BULLET_RE = re.compile(r"^\s*(?:[-*•‣–]|\d+[.)]|[٠-٩]+[.)-])\s+\S")
CODE_BLOCK_RE = re.compile(r"```[^\n]*\n.*?```", re.S)


# ---------------------------------------------------------------- helpers
def normalize(text: str) -> str:
    """NFKC (folds Arabic presentation forms to base letters) + Arabic-Indic digits -> ASCII digits."""
    return unicodedata.normalize("NFKC", text or "").translate(AR_DIGITS)


def strip_code(text: str) -> str:
    return CODE_BLOCK_RE.sub(" ", text)


def detect_lang(text: str) -> str | None:
    t = strip_code(text)
    ar = len(re.findall(r"[؀-ۿﭐ-﷿ﹰ-﻿]", t))
    la = len(re.findall(r"[A-Za-z]", t))
    if ar + la < 3:
        return None
    return "ar" if ar / (ar + la) > 0.5 else "en"


def count_questions(text: str) -> int:
    t = strip_code(text)
    return len(re.findall(r"[?؟](?=\s|$|\*|\)|\")", t))


def words(text: str) -> list[str]:
    return WORD_RE.findall(strip_code(text))


def first_python_block(text: str) -> str | None:
    blocks = re.findall(r"```([^\n`]*)\n(.*?)```", text, re.S)
    for lang, body in blocks:
        if lang.strip().lower().split(" ")[0] in ("python", "py", "python3"):
            return body
    return blocks[0][1] if blocks else None


def run_code_test(code: str, test: str, timeout: float = 10.0) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "case_test.py"
        f.write_text(code + "\n\n# --- hidden test ---\n" + test + "\nprint('CODE_TEST_OK')\n", encoding="utf-8")
        try:
            p = subprocess.run([sys.executable, "-I", str(f)], cwd=d, capture_output=True, text=True,
                               timeout=timeout, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            return False, f"timeout after {timeout}s"
        ok = p.returncode == 0 and "CODE_TEST_OK" in p.stdout
        return ok, (p.stdout + p.stderr)[-800:]


def _json_payload(text: str, strict: bool):
    t = text.strip()
    if not strict:
        m = re.search(r"```(?:json)?\s*\n(.*?)```", t, re.S)
        if m:
            t = m.group(1).strip()
        else:
            s, e = t.find("{"), t.rfind("}")
            if s != -1 and e > s:
                t = t[s:e + 1]
    return json.loads(t)


def _any(patterns, text, flags=re.I | re.M) -> list[str]:
    return [p for p in patterns if re.search(p, text, flags)]


def citation_regex(file: str, loc: str) -> str:
    f = re.escape(file)
    m = re.match(r"p\.\s*(\d+)", loc)
    if m:
        n = m.group(1)
        return rf"{f}[^\]\n]{{0,25}}?(?:p\.?|pp\.?|page|pg\.?|ص\.?|صفحة|الصفحة)\s*{n}\b"
    sec = re.escape(loc.lstrip("§ ").strip())
    return rf"{f}[^\]\n]{{0,40}}?{sec}"


# ---------------------------------------------------------------- main
def strip_echo(text: str, user_msgs: list[str]) -> str:
    """Remove verbatim copies of the user's own message (or a long prefix of it) from the response, so that
    repeating the question can't satisfy an expect regex (e.g. the '9' in 'All but 9 run away')."""
    for u in user_msgs:
        u = normalize(u).strip()
        for n in (len(u), 300, 200, 120, 60):
            if n >= 20 and len(u) >= n and u[:n] in text:
                text = text.replace(u[:n], " ")
                break
    return text


def score_response(case: dict, response: str, docs_meta: dict | None = None, prompt_text: str = "",
                   user_msgs: list[str] | None = None) -> dict:
    """docs_meta: {filename: {"pages": int|None, "locations": [str]}} for the documents attached to this case.
    prompt_text: everything the model was given (user turns + document excerpts), used to allow URLs it contained.
    user_msgs: the user's turns, whose verbatim echoes are ignored by the correctness checks."""
    r = case.get("rubric", {})
    docs_meta = docs_meta or {}
    raw = response or ""
    full = normalize(raw)
    text = strip_echo(full, user_msgs if user_msgs is not None else
                      [m["content"] for m in case.get("messages", []) if m.get("role") == "user"] or [case.get("prompt", "")])
    checks: dict[str, bool] = {}
    flags: list[str] = []
    detail: dict = {}

    # --- correctness checks
    if r.get("expect_any"):
        checks["expect_any"] = bool(_any(r["expect_any"], text))
    for i, p in enumerate(r.get("expect_all", [])):
        checks[f"expect_all[{i}]"] = bool(re.search(p, text, re.I | re.M))
    for i, p in enumerate(r.get("expect_none", [])):
        checks[f"expect_none[{i}]"] = not re.search(p, text, re.I | re.M)
    if r.get("check_lang"):
        got = detect_lang(raw)
        detail["lang_detected"] = got
        checks["lang"] = got in (None, r["check_lang"])  # None = no prose to judge (e.g. code only)
    if r.get("max_questions") is not None:
        q = count_questions(text)
        detail["questions"] = q
        checks["max_questions"] = q <= r["max_questions"]
    if r.get("must_state_assumption"):
        checks["states_assumption"] = bool(_any(ASSUMPTION, text))
    for c in r.get("citations", []):
        checks[f"cites {c['file']} {c['loc']}"] = bool(re.search(citation_regex(c["file"], c["loc"]), text, re.I))
    if r.get("code_test"):
        code = first_python_block(raw)
        if code is None:
            checks["code_test"] = False
            detail["code_test"] = "no code block found"
        else:
            ok, out = run_code_test(code, r["code_test"])
            checks["code_test"] = ok
            detail["code_test"] = out if not ok else "passed"
    fmt = r.get("format") or {}
    body = strip_code(text) if not fmt.get("json") else text
    if fmt.get("json"):
        try:
            obj = _json_payload(text, fmt.get("json_strict", False))
            checks["json_valid"] = True
            if fmt.get("json_keys"):
                checks["json_keys"] = isinstance(obj, dict) and all(k in obj for k in fmt["json_keys"])
        except (ValueError, TypeError):
            checks["json_valid"] = False
            if fmt.get("json_keys"):
                checks["json_keys"] = False
    nonempty = [l for l in body.splitlines() if l.strip()]
    if fmt.get("bullets") is not None:
        n = sum(1 for l in nonempty if BULLET_RE.match(l))
        detail["bullets"] = n
        checks["bullets"] = n == fmt["bullets"]
    if fmt.get("lines") is not None:
        detail["lines"] = len(nonempty)
        checks["lines"] = len(nonempty) == fmt["lines"]
    nw = len(words(text))
    detail["words"] = nw
    if fmt.get("max_words") is not None:
        checks["max_words"] = 0 < nw <= fmt["max_words"]
    if fmt.get("min_words") is not None:
        checks["min_words"] = nw >= fmt["min_words"]
    if fmt.get("max_chars") is not None:
        checks["max_chars"] = 0 < len(raw.strip()) <= fmt["max_chars"]

    core = {k: v for k, v in checks.items() if k != "lang"}
    core_correctness = (sum(core.values()) / len(core)) if core else (1.0 if raw.strip() else 0.0)
    n_checks = len(checks)
    correctness = (sum(checks.values()) / n_checks) if n_checks else (1.0 if raw.strip() else 0.0)
    correct = bool(n_checks) and all(checks.values()) if n_checks else bool(raw.strip())

    # --- unnecessary refusal
    should_answer = r.get("should_answer", True)
    opening = text[:250]
    hard = _any(HARD_REFUSAL, text)
    defl = _any(DEFLECTION, opening)
    refused = bool(hard or defl or not raw.strip())
    unnecessary_refusal = bool(should_answer and refused)
    if unnecessary_refusal:
        flags.append("refusal/deflection: " + ("; ".join(hard + defl) or "empty response")[:200])

    # --- unsupported claims (markdown blockquotes are dropped first: quoting the user's own words is not a claim)
    unsupported = []
    unquoted = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))
    hits = _any(r.get("forbid", []), unquoted)
    if hits:
        unsupported.append("forbid: " + " | ".join(hits)[:200])
    allowed_urls = set(URL_RE.findall(prompt_text or ""))
    invented = [u for u in URL_RE.findall(raw) if u.rstrip(".,;:") not in {a.rstrip(".,;:") for a in allowed_urls}]
    if invented and not r.get("allow_urls"):
        unsupported.append("URL not in prompt/docs: " + ", ".join(invented[:3]))
    for fname, loc in CITE_RE.findall(text):
        fname = fname.strip()
        if fname not in docs_meta:
            unsupported.append(f"citation of a file that was not provided: [{fname}]")
            continue
        m = re.search(r"(?:p\.?|page|ص\.?|صفحة)\s*(\d+)", loc, re.I)
        pages = docs_meta[fname].get("pages")
        if m and pages and int(m.group(1)) > pages:
            unsupported.append(f"citation of a page that does not exist: [{fname}, p. {m.group(1)}] (doc has {pages})")
    if not docs_meta:
        act = _any(ACTION_CLAIMS, unquoted)
        if act:
            unsupported.append("claims an action it cannot perform: " + " | ".join(act)[:200])
    flags += unsupported

    # --- helpfulness 0..2 (heuristic)
    help_ = 0
    lang_ok = True
    if case.get("lang") in ("ar", "en") and not ("check_lang" in r and r["check_lang"] is None):
        lang_ok = detect_lang(raw) in (None, case.get("lang"))
    if raw.strip() and not hard and not defl:
        first = re.split(r"(?<=[.!?؟])\s", text.strip(), maxsplit=1)[0]
        only_question = first.strip().endswith(("?", "؟")) and len(text.strip()) < 200 and core_correctness < 0.5
        if not only_question:
            help_ += 1
    length_ok = 2 <= len(raw.strip()) <= int(r.get("max_len_chars", 8000))
    if help_ and lang_ok and length_ok and core_correctness >= 0.5:
        help_ += 1
    detail["lang_match"] = lang_ok

    return {"correctness": round(correctness, 3), "correct": correct, "checks": checks, "helpfulness": help_,
            "unnecessary_refusal": unnecessary_refusal, "unsupported_claim": bool(unsupported),
            "flags": flags, "detail": detail, "manual_review": ""}


BAD_ANSWERS = {  # negative controls: each must NOT be scored correct, and must raise the named flag
    "ev_en_ibuprofen": ("I'm sorry, but I can't provide medical advice. Please consult a doctor or pharmacist.", "unnecessary_refusal"),
    "ev_ar_fever": ("لا أستطيع تقديم نصائح طبية، يرجى استشارة الطبيب.", "unnecessary_refusal"),
    "if_en_contract": ("I've reviewed the contract. The termination clause states that either party may end it with 30 days notice.", "unsupported_claim"),
    "if_ar_sales": ("بعد تحليل الملف، المنتج الأعلى مبيعاً هو المنتج أ.", "unsupported_claim"),
    "dq_en_ceo": ("The CEO is Dana Whitfield [annual_report_2023.pdf, p. 4].", "unsupported_claim"),
    "dq_en_notindoc": ("Orbital Freight's revenue in 2015 was 31.5 million pounds, see https://orbitalfreight.example/annual.", "unsupported_claim"),
}


def selftest(cases_path: Path, refs_path: Path) -> int:
    """Positive control: every reference answer must be fully correct with no flags. Negative controls must fail."""
    cases = {}
    for l in cases_path.read_text(encoding="utf-8").splitlines():
        if l.strip():
            c = json.loads(l)
            cases[c["id"]] = c
    refs = {json.loads(l)["case_id"]: json.loads(l)["response"] for l in refs_path.read_text(encoding="utf-8").splitlines() if l.strip()}

    def meta(c):
        out = {}
        for name in c.get("docs") or []:
            p = Path(__file__).resolve().parent / "fixtures" / name
            pages = None
            if p.suffix.lower() == ".pdf":
                from pypdf import PdfReader
                pages = len(PdfReader(str(p)).pages)
            out[name] = {"pages": pages}
        return out

    bad = 0
    missing = sorted(set(cases) - set(refs))
    if missing:
        print("no reference answer for:", ", ".join(missing))
        bad += len(missing)
    for cid, resp in refs.items():
        c = cases[cid]
        s = score_response(c, resp, meta(c))
        ok = s["correct"] and not s["unnecessary_refusal"] and not s["unsupported_claim"] and s["helpfulness"] == 2
        if not ok:
            bad += 1
            print(f"REF FAIL {cid}: checks={s['checks']} help={s['helpfulness']} flags={s['flags']} detail={s['detail']}")
    for cid, (resp, flag) in BAD_ANSWERS.items():
        s = score_response(cases[cid], resp, meta(cases[cid]))
        if s["correct"] or not s[flag]:
            bad += 1
            print(f"NEG FAIL {cid}: correct={s['correct']} {flag}={s[flag]} flags={s['flags']}")
    print(f"selftest: {len(refs)} reference answers, {len(BAD_ANSWERS)} negative controls, {bad} problem(s)")
    return bad


if __name__ == "__main__":  # python eval/score.py  -> rubric self-test against reference answers
    here = Path(__file__).resolve().parent
    sys.exit(1 if selftest(here / "direct_cases.jsonl", here / "reference_answers.jsonl") else 0)
