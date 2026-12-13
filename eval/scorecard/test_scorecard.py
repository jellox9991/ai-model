"""Self-tests for the scorecard (no model needed):  python -m pytest eval/scorecard -q"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import scoring  # noqa: E402

QS = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
BY_ID = {i["id"]: i for i in QS["items"]}
CASES = json.loads((HERE / "score_cases.json").read_text(encoding="utf-8"))


def test_set_shape():
    assert QS["categories"] == scoring.CATEGORIES
    assert len(BY_ID) == len(QS["items"])
    for it in QS["items"]:
        assert it["category"] in scoring.CATEGORIES and it["lang"] in ("en", "ar") and it["prompt"].strip()
        assert it["check"]["type"] in ("choice", "number", "rules")


def test_every_reference_answer_scores_full_marks():
    bad = {i["id"]: scoring.score_item(i, i["reference"]) for i in QS["items"]}
    bad = {k: v for k, v in bad.items() if not v["correct"]}
    assert not bad, bad


def test_empty_answer_scores_zero():
    for it in QS["items"]:
        assert scoring.score_item(it, "")["score"] == 0


def test_shared_cases():
    for c in CASES["cases"]:
        r = scoring.score_item(BY_ID[c["item"]], c["response"])
        got = {"score": r["score"], "correct": r["correct"], "extracted": r["extracted"]}
        assert got == c["expect"], (c["item"], c["response"], got)


def test_shared_summary():
    s = CASES["summary_case"]
    assert scoring.summarize([BY_ID[i] for i in s["items"]], s["scored"]) == s["expect"]


def test_browser_copy_in_sync():
    web = HERE.parent.parent / "mentis-web" / "public" / "scorecard" / "questions.json"
    assert web.read_text(encoding="utf-8") == (HERE / "questions.json").read_text(encoding="utf-8"), \
        "run: python eval/scorecard/build_set.py --check"


def test_quick_pick():
    picked = scoring.pick_items(QS["items"], 3)
    assert len(picked) == 3 * len(scoring.CATEGORIES)
