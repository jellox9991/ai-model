"""Build the scorecard report from saved runs.

    python eval/scorecard/report.py                  # reads eval/scorecard/runs/*.json
    python eval/scorecard/report.py --runs <folder>  # or another folder (e.g. runs downloaded from the browser page)

Writes REPORT.md and report.html next to the runs. Every run is RE-SCORED with the current rules and questions, so
runs from the browser page, older runs and new runs are all scored the same way. Changes between two runs of the same
model are computed on the questions both runs answered.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import scoring  # noqa: E402

QUESTIONS = HERE / "questions.json"
CATS = scoring.CATEGORIES
LABEL = scoring.CATEGORY_LABELS


def load_runs(folder: Path, qs: dict) -> list[dict]:
    by_id = {i["id"]: i for i in qs["items"]}
    runs = []
    for p in sorted(folder.glob("*.json")):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            print(f"skipping {p.name}: not valid JSON")
            continue
        if not isinstance(r, dict) or "items" not in r or "model" not in r:
            continue
        same_set = r.get("set_version") == qs["set_version"]
        if not same_set:
            # Answers to an older question set can't be re-scored against today's questions (an id may now hold a
            # different question). Keep the run's own saved scores and leave it out of the latest/change tables.
            summ = r.get("summary")
            if not summ:
                continue
            runs.append({"file": p.name, "raw": r, "rows": {}, "summary": summ, "model": r["model"].get("id"),
                         "label": r["model"].get("label") or r["model"].get("id"), "created": r.get("created", ""),
                         "runner": r.get("runner", "?"), "same_set": False, "note": r.get("label", "")})
            continue
        rows, items = [], []
        for row in r["items"]:
            it = by_id.get(row.get("id"))
            if not it:
                continue
            s = scoring.score_item(it, row.get("response") or "") if not row.get("error") else \
                {"score": 0.0, "correct": False, "checks": {}, "extracted": None}
            rows.append({**row, **s})
            items.append(it)
        if not rows:
            continue
        summ = scoring.summarize(items, rows)
        summ["speed"]["load_s"] = (r.get("summary") or {}).get("speed", {}).get("load_s")
        runs.append({"file": p.name, "raw": r, "rows": {x["id"]: x for x in rows}, "summary": summ,
                     "model": r["model"].get("id"), "label": r["model"].get("label") or r["model"].get("id"),
                     "created": r.get("created", ""), "runner": r.get("runner", "?"),
                     "same_set": True, "note": r.get("label", "")})
    runs.sort(key=lambda x: x["created"])
    return runs


def fmt(v, nd=0, suffix=""):
    if v is None:
        return "-"
    return f"{v:.{nd}f}{suffix}"


def delta(a, b):
    if a is None or b is None:
        return "-"
    d = b - a
    return f"{d:+.1f}" if abs(d) >= 0.05 else "0"


def compare(prev: dict, last: dict, qs_by_id: dict) -> dict:
    """Score both runs on the questions they share, so a quick run and a full run can still be compared."""
    common_ids = [i for i in prev["rows"] if i in last["rows"]]
    items = [qs_by_id[i] for i in common_ids]
    a = scoring.summarize(items, [prev["rows"][i] for i in common_ids])
    b = scoring.summarize(items, [last["rows"][i] for i in common_ids])
    up = [i for i in common_ids if last["rows"][i]["correct"] and not prev["rows"][i]["correct"]]
    down = [i for i in common_ids if prev["rows"][i]["correct"] and not last["rows"][i]["correct"]]
    cats = {c: (a["categories"].get(c, {}).get("score"), b["categories"].get(c, {}).get("score")) for c in CATS}
    return {"n": len(common_ids), "a": a, "b": b, "up": up, "down": down, "cats": cats}


def what_went_wrong(run: dict, qs_by_id: dict, limit: int = 40) -> list[list]:
    out = []
    for i, row in run["rows"].items():
        if row["correct"]:
            continue
        it = qs_by_id[i]
        chk = it["check"]
        if row.get("error"):
            got = "error: " + row["error"][:80]
        elif chk["type"] in ("choice", "number"):
            got = f"answered {row['extracted'] if row['extracted'] is not None else 'nothing clear'}"
        else:
            got = "failed " + ", ".join(k for k, v in row["checks"].items() if not v)
        want = chk.get("answer", "see rules") if chk["type"] != "rules" else "rules"
        reply = " ".join((row.get("response") or "").split())[:140]
        out.append([i, LABEL.get(it["category"], it["category"]), str(want), got, reply])
        if len(out) >= limit:
            break
    return out


def build(folder: Path, out_dir: Path | None = None) -> tuple[Path, Path]:
    qs = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    qs_by_id = {i["id"]: i for i in qs["items"]}
    runs = load_runs(folder, qs)
    out_dir = out_dir or folder
    out_dir.mkdir(parents=True, exist_ok=True)
    sections = []  # (title, intro, headers, rows)

    current = [r for r in runs if r["same_set"]]  # only runs on today's questions are compared
    latest = {}
    for r in current:
        latest[r["model"]] = r
    rows = []
    for m, r in sorted(latest.items(), key=lambda kv: -(kv[1]["summary"]["overall"] or 0)):
        s = r["summary"]
        rows.append([r["label"], r["runner"], r["created"][:16].replace("T", " "), s["n"], fmt(s["overall"], 1)] +
                    [fmt(s["categories"].get(c, {}).get("score")) for c in CATS] +
                    [fmt(s["speed"]["ttft_p50_s"], 2, " s"), fmt(s["speed"]["tps_p50"], 1), fmt(s["speed"].get("load_s"), 1, " s")])
    sections.append(("Latest score per model",
                     "Scores are 0-100. Overall is the average of the five categories, so each category counts the same. "
                     "Speed: median time to the first word, median words-per-second the model writes (tokens/s), and the "
                     "time to load the model for the first question.",
                     ["Model", "Where", "Run", "Questions", "Overall"] + [LABEL[c] for c in CATS] +
                     ["First token", "Tokens/s", "Load"], rows))

    rows = []
    by_model: dict[str, list] = {}
    for r in current:
        by_model.setdefault(r["model"], []).append(r)
    for m, rs in by_model.items():
        if len(rs) < 2:
            continue
        prev, last = rs[-2], rs[-1]
        c = compare(prev, last, qs_by_id)
        cat_txt = ", ".join(f"{LABEL[k]} {delta(*v)}" for k, v in c["cats"].items() if v[0] is not None and delta(*v) != "0")
        rows.append([last["label"], f"{prev['created'][:10]} → {last['created'][:10]}", c["n"],
                     f"{fmt(c['a']['overall'], 1)} → {fmt(c['b']['overall'], 1)} ({delta(c['a']['overall'], c['b']['overall'])})",
                     cat_txt or "no change", " ".join(c["up"]) or "-", " ".join(c["down"]) or "-",
                     f"{fmt(c['a']['speed']['tps_p50'], 1)} → {fmt(c['b']['speed']['tps_p50'], 1)}"])
    sections.append(("Change since the previous run",
                     "For each model, its last two runs scored on the questions both answered. A change of a few points "
                     "can be noise: one question is worth 5-7 points in its category.",
                     ["Model", "Runs", "Questions", "Overall", "By category", "Now right", "Now wrong", "Tokens/s"], rows))

    rows = []
    for r in runs:
        s = r["summary"]
        rows.append([r["created"][:16].replace("T", " "), r["label"], r["runner"], s["n"], fmt(s["overall"], 1)] +
                    [fmt(s["categories"].get(c, {}).get("score")) for c in CATS] +
                    [fmt((s.get("speed") or {}).get("tps_p50"), 1),
                     r["note"] + ("" if r["same_set"] else f" (question set {r['raw'].get('set_version')}, saved scores)"), r["file"]])
    sections.append(("All runs", "Runs made on an older question set show the scores saved at the time and are not "
                     "compared with newer runs.", ["Run", "Model", "Where", "Questions", "Overall"] + [LABEL[c] for c in CATS] +
                     ["Tokens/s", "Note", "File"], rows))

    for m, r in sorted(latest.items()):
        wrong = what_went_wrong(r, qs_by_id)
        sections.append((f"Missed in the latest run: {r['label']}", f"{len(wrong)} question(s). Open questions.json to see each one.",
                         ["Question", "Category", "Expected", "Got", "Reply (start)"], wrong))

    head = (f"Question set {qs['set_version']}, {len(qs['items'])} questions. Generated "
            f"{time.strftime('%Y-%m-%d %H:%M')} from {len(runs)} run(s) in {folder}.")
    md_path, html_path = out_dir / "REPORT.md", out_dir / "report.html"
    md_path.write_text(render_md(head, sections), encoding="utf-8")
    html_path.write_text(render_html(head, sections), encoding="utf-8")
    return md_path, html_path


def render_md(head, sections):
    out = ["# Mentis scorecard", "", head, ""]
    for title, intro, headers, rows in sections:
        out += [f"## {title}", ""]
        if intro:
            out += [intro, ""]
        if not rows:
            out += ["Nothing yet.", ""]
            continue
        out += ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
        out += ["| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |" for r in rows]
        out.append("")
    return "\n".join(out)


def render_html(head, sections):
    e = html.escape
    body = [f"<h1>Mentis scorecard</h1><p class=muted>{e(head)}</p>"]
    for title, intro, headers, rows in sections:
        body.append(f"<h2>{e(title)}</h2>")
        if intro:
            body.append(f"<p class=muted>{e(intro)}</p>")
        if not rows:
            body.append("<p>Nothing yet.</p>")
            continue
        th = "".join(f"<th>{e(h)}</th>" for h in headers)
        tr = "".join("<tr>" + "".join(f"<td dir=auto>{e(str(c))}</td>" for c in r) + "</tr>" for r in rows)
        body.append(f"<div class=scroll><table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>")
    css = ("body{font:14px/1.5 system-ui,sans-serif;margin:24px auto;max-width:1200px;padding:0 16px;color:#1d1d1f}"
           "h1{font-size:22px}h2{font-size:17px;margin-top:28px}.muted{color:#666}.scroll{overflow-x:auto}"
           "table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid #e5e5e5;padding:6px 8px;text-align:left;"
           "vertical-align:top;font-variant-numeric:tabular-nums}th{background:#f6f6f6;font-weight:600}"
           "@media (prefers-color-scheme:dark){body{background:#141414;color:#eee}th{background:#222}td,th{border-color:#333}.muted{color:#aaa}}")
    return f"<!doctype html><html lang=en><meta charset=utf-8><title>Mentis scorecard</title><style>{css}</style><body>{''.join(body)}</body></html>\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, default=HERE / "runs")
    ap.add_argument("--out", type=Path, help="where to write REPORT.md and report.html (default: the runs folder)")
    a = ap.parse_args()
    if not a.runs.exists():
        sys.exit(f"no runs folder {a.runs}: run eval/scorecard/run.py first")
    md, h = build(a.runs, a.out)
    print(f"wrote {md}\n      {h}")


if __name__ == "__main__":
    main()
