"""Build the fixed scorecard question set (questions.json) and its copy for the browser page.

You only need this to CHANGE the set. Running the scorecard uses the committed questions.json.

    python eval/scorecard/build_set.py --gsm8k <gsm8k test.jsonl> --arc <ARC-Challenge-Test.jsonl>
    python eval/scorecard/build_set.py --check     # verify the browser copy matches (used by the tests)

Sources (download once, they are not committed in full):
  GSM8K test split (MIT):  https://github.com/openai/grade-school-math  grade_school_math/data/test.jsonl
  ARC-Challenge test (CC BY-SA 4.0, Allen Institute for AI):  https://allenai.org/data/arc  ARC-Challenge-Test.jsonl
  original_items.json: questions written for this project.

Samples are drawn with a fixed seed, so the same inputs always give the same set. Bump SET_VERSION whenever the
items change: the report only compares runs made on the same set version.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "questions.json"
WEB_COPY = HERE.parent.parent / "mentis-web" / "public" / "scorecard" / "questions.json"
SET_VERSION = "2026-12-13.1"
SEED = 2026
N_GSM8K = 15
N_ARC = 9
LETTERS = "ABCDE"

MCQ_EN = "{q}\n\n{opts}\n\nWrite the letter of the correct option on the first line as \"Answer: X\", then one short sentence explaining why."
MCQ_AR = "{q}\n\n{opts}\n\nاكتب حرف الخيار الصحيح في السطر الأول بالشكل \"الإجابة: X\"، ثم جملة قصيرة تشرح السبب."
NUM_EN = "{q}\n\nSolve it step by step. On the last line write only \"Answer: <number>\"."
NUM_AR = "{q}\n\nحلّ المسألة خطوة بخطوة. في السطر الأخير اكتب فقط \"الإجابة: <الرقم>\"."


def mcq(item_id, category, lang, source, question, choices, correct_idx):
    opts = "\n".join(f"{LETTERS[i]}. {c}" for i, c in enumerate(choices))
    letter = LETTERS[correct_idx]
    tpl = MCQ_AR if lang == "ar" else MCQ_EN
    ref = (f"الإجابة: {letter}\nلأن الخيار {letter} هو الصحيح." if lang == "ar"
           else f"Answer: {letter}\nBecause {choices[correct_idx]} is correct.")
    return {"id": item_id, "category": category, "lang": lang, "source": source,
            "prompt": tpl.format(q=question, opts=opts), "check": {"type": "choice", "answer": letter},
            "max_tokens": 256, "reference": ref}


def number(item_id, category, lang, source, question, answer, work):
    tpl = NUM_AR if lang == "ar" else NUM_EN
    ans = int(answer) if float(answer).is_integer() else answer
    ref = f"{work}\n{'الإجابة' if lang == 'ar' else 'Answer'}: {ans}"
    return {"id": item_id, "category": category, "lang": lang, "source": source,
            "prompt": tpl.format(q=question), "check": {"type": "number", "answer": ans},
            "max_tokens": 768, "reference": ref}


def from_original(o):
    src = "original"
    if o["kind"] == "mcq":
        rng = random.Random(f"{SEED}:{o['id']}")
        order = list(range(len(o["choices"])))
        rng.shuffle(order)
        choices = [o["choices"][i] for i in order]
        return mcq(o["id"], o["category"], o["lang"], src, o["question"], choices, order.index(0))
    if o["kind"] == "number":
        return number(o["id"], o["category"], o["lang"], src, o["question"], o["answer"], o["work"])
    return {"id": o["id"], "category": o["category"], "lang": o["lang"], "source": src, "prompt": o["prompt"],
            "check": {"type": "rules", **o["check"]}, "max_tokens": o.get("max_tokens", 512), "reference": o["reference"]}


def gsm8k_items(path: Path):
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    idx = sorted(random.Random(SEED).sample(range(len(rows)), N_GSM8K))
    out = []
    for n, i in enumerate(idx, 1):
        r = rows[i]
        work, ans = r["answer"].split("####")
        work = re.sub(r"<<[^>]*>>", "", work).strip()
        out.append(number(f"m{n:02d}", "math", "en", f"GSM8K test #{i}", r["question"].strip(), float(ans.strip().replace(",", "")), work))
    return out


def arc_items(path: Path):
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = [r for r in rows if len(r["question"]["choices"]) == 4 and r["answerKey"] in "ABCD"
            and [c["label"] for c in r["question"]["choices"]] == list("ABCD")]
    pick = sorted(random.Random(SEED + 1).sample(range(len(rows)), N_ARC))
    out = []
    for n, i in enumerate(pick, 1):
        r = rows[i]
        choices = [c["text"] for c in r["question"]["choices"]]
        out.append(mcq(f"r{6 + n:02d}", "reasoning", "en", f"ARC-Challenge test {r['id']}", r["question"]["stem"],
                       choices, "ABCD".index(r["answerKey"])))
    return out


def dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gsm8k", type=Path)
    ap.add_argument("--arc", type=Path)
    ap.add_argument("--check", action="store_true", help="only check that the browser copy equals questions.json")
    a = ap.parse_args()
    if a.check:
        ok = WEB_COPY.exists() and WEB_COPY.read_text(encoding="utf-8") == OUT.read_text(encoding="utf-8")
        print("browser copy is in sync" if ok else f"OUT OF SYNC: copy {OUT} to {WEB_COPY}")
        sys.exit(0 if ok else 1)
    if not (a.gsm8k and a.arc):
        ap.error("--gsm8k and --arc are required (see the docstring for where to get them)")
    orig = json.loads((HERE / "original_items.json").read_text(encoding="utf-8"))["items"]
    items = [from_original(o) for o in orig] + gsm8k_items(a.gsm8k) + arc_items(a.arc)
    order = {"knowledge": 0, "math": 1, "reasoning": 2, "arabic": 3, "real_use": 4}
    items.sort(key=lambda x: (order[x["category"]], x["id"]))
    ids = [x["id"] for x in items]
    assert len(ids) == len(set(ids)), "duplicate ids"
    data = {
        "set_version": SET_VERSION,
        "description": "Mentis scorecard: fixed questions in five categories, scored automatically. Do not edit by hand; run build_set.py.",
        "licenses": {
            "original": "Written for this project.",
            "GSM8K": "MIT License, Copyright (c) 2021 OpenAI. https://github.com/openai/grade-school-math",
            "ARC-Challenge": "CC BY-SA 4.0, Allen Institute for AI (Clark et al., 2018). https://allenai.org/data/arc. The ARC items in this file are adapted (prompt wording added) and shared under the same license.",
        },
        "categories": ["knowledge", "math", "reasoning", "arabic", "real_use"],
        "items": items,
    }
    text = dump(data)
    OUT.write_text(text, encoding="utf-8")
    WEB_COPY.parent.mkdir(parents=True, exist_ok=True)
    WEB_COPY.write_text(text, encoding="utf-8")
    counts = {}
    for x in items:
        counts[x["category"]] = counts.get(x["category"], 0) + 1
    print(f"wrote {OUT} and {WEB_COPY}: {len(items)} items {counts}")


if __name__ == "__main__":
    main()
