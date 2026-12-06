#!/usr/bin/env python3
"""Compare the base model with base+adapter on the held-out set, with identical settings, through local Ollama.

  python finetune/compare.py --base qwen3:8b --adapter myai-qwen3-8b-lora
  python finetune/compare.py --heldout finetune/data/heldout --base qwen3:8b --adapter myai-qwen3-8b-lora --seed 7

Both models get exactly the same prompts (every message of a row except its final assistant answer) and the same
options: temperature 0, fixed seed, same num_ctx / num_predict / top_k / top_p, same think setting.
Scoring per row:
  - if the row has an eval-style "rubric", eval/score.py's score_response() is used (imported lazily; optional);
  - otherwise similarity to the approved reference answer (difflib ratio + token F1). This is a rough signal:
    read the side-by-side report, not just the numbers.
Writes finetune/out/compare-<timestamp>/{results.jsonl, report.md}.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_URL = "http://127.0.0.1:11434"


def load_rows(p: Path) -> list[dict]:
    files = [p] if p.is_file() else sorted(p.glob("*.jsonl"))
    rows = []
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("_format_example"):
                    continue
                rows.append(r)
    return rows


def _scorer():
    """eval/score.py's score_response if it exists, else None."""
    try:
        sys.path.insert(0, str(ROOT))
        from eval.score import score_response  # type: ignore
        return score_response
    except Exception:
        return None


def _norm_words(t: str) -> list[str]:
    return re.findall(r"\w+", (t or "").lower())


def token_f1(a: str, b: str) -> float:
    ca, cb = Counter(_norm_words(a)), Counter(_norm_words(b))
    common = sum((ca & cb).values())
    if not common:
        return 0.0
    p, r = common / sum(ca.values()), common / sum(cb.values())
    return 2 * p * r / (p + r)


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, " ".join(_norm_words(a)), " ".join(_norm_words(b))).ratio()


class Ollama:
    def __init__(self, base: str):
        import httpx
        self.c = httpx.Client(base_url=base.rstrip("/"), timeout=httpx.Timeout(10.0, read=900.0), trust_env=False)

    def digest(self, tag: str) -> str | None:
        want = tag if ":" in tag else f"{tag}:latest"
        for m in self.c.get("/api/tags").json().get("models", []):
            if m.get("name") in (tag, want):
                return m.get("digest")
        return None

    def chat(self, model: str, messages: list[dict], options: dict, think) -> dict:
        body = {"model": model, "messages": messages, "stream": False, "options": options, "keep_alive": "10m"}
        if think is not None:
            body["think"] = think
        r = self.c.post("/api/chat", json=body)
        if r.status_code != 200:
            raise RuntimeError(f"{model}: HTTP {r.status_code} {r.text[:300]}")
        j = r.json()
        content = re.sub(r"<think>.*?</think>", "", (j.get("message") or {}).get("content") or "", flags=re.S).strip()
        return {"content": content, "eval_count": j.get("eval_count"), "total_s": (j.get("total_duration") or 0) / 1e9}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Base vs base+adapter on held-out rows, identical settings.")
    ap.add_argument("--heldout", type=Path, default=HERE / "data" / "heldout")
    ap.add_argument("--base", required=True, help="Ollama tag of the base model, e.g. qwen3:8b")
    ap.add_argument("--adapter", required=True, help="Ollama tag built from the adapter Modelfile")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--num-ctx", type=int, default=8192)
    ap.add_argument("--think", choices=["false", "true", "omit"], default="false",
                    help="Ollama 'think' flag for both models (omit for models without thinking support).")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--ollama-url", default=os.environ.get("MYAI_OLLAMA_URL", DEFAULT_URL))
    a = ap.parse_args(argv)

    rows = load_rows(a.heldout)
    rows = [r for r in rows if isinstance(r.get("messages"), list) and r["messages"] and r["messages"][-1].get("role") == "assistant"]
    if not rows:
        print(f"No held-out rows in {a.heldout} (FORMAT EXAMPLE rows are skipped).")
        return 1
    options = {"temperature": 0, "seed": a.seed, "num_predict": a.max_tokens, "num_ctx": a.num_ctx, "top_k": 1, "top_p": 1.0}
    think = None if a.think == "omit" else (a.think == "true")
    ol = Ollama(a.ollama_url)
    models = {"base": a.base, "adapter": a.adapter}
    digests = {k: ol.digest(v) for k, v in models.items()}
    for k, d in digests.items():
        if not d:
            print(f"ERROR: {models[k]} is not installed in Ollama ({a.ollama_url}).")
            return 1
    score_fn = _scorer()
    out = a.out or HERE / "out" / f"compare-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)

    results = []
    for i, r in enumerate(rows, 1):
        prompt, ref = r["messages"][:-1], r["messages"][-1]["content"]
        rec = {"id": r.get("id"), "behavior": r.get("behavior"), "reference": ref}
        for k, tag in models.items():
            resp = ol.chat(tag, prompt, options, think)
            if score_fn and r.get("rubric"):
                sc = score_fn({**r, "prompt": prompt[-1]["content"]}, resp["content"])
                score = float(sc.get("correctness", 0.0))
                rec[f"{k}_score_detail"] = sc
            else:
                score = round(0.5 * similarity(resp["content"], ref) + 0.5 * token_f1(resp["content"], ref), 4)
            rec[k] = resp["content"]
            rec[f"{k}_score"] = score
            rec[f"{k}_tokens"] = resp["eval_count"]
        rec["delta"] = round(rec["adapter_score"] - rec["base_score"], 4)
        results.append(rec)
        print(f"[{i}/{len(rows)}] {rec['id']}: base {rec['base_score']:.3f}  adapter {rec['adapter_score']:.3f}  delta {rec['delta']:+.3f}")

    n = len(results)
    mean = lambda k: sum(x[k] for x in results) / n  # noqa: E731
    wins = sum(x["delta"] > 0.02 for x in results)
    losses = sum(x["delta"] < -0.02 for x in results)
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
        for x in results:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    method = "eval/score.py rubric where present, else reference similarity" if score_fn else "reference similarity (difflib + token F1)"
    lines = [f"# Base vs adapter on held-out data ({dt.date.today().isoformat()})", "",
             "| | base | adapter |", "|---|---|---|",
             f"| Ollama tag | `{a.base}` | `{a.adapter}` |",
             f"| digest | `{(digests['base'] or '')[:12]}` | `{(digests['adapter'] or '')[:12]}` |",
             f"| mean score | {mean('base_score'):.3f} | {mean('adapter_score'):.3f} |", "",
             f"Rows: {n}. Adapter better on {wins}, worse on {losses}, tied (|delta| <= 0.02) on {n - wins - losses}.",
             f"Scoring: {method}. Identical settings for both: `{json.dumps(options)}`, think={a.think}.", "",
             "Small held-out sets are noisy: treat a difference of a few rows as inconclusive and read the answers below.", ""]
    for x in sorted(results, key=lambda x: x["delta"]):
        lines += [f"## {x['id']}  (delta {x['delta']:+.3f})", "", "**Reference**", "", x["reference"], "",
                  f"**Base** ({x['base_score']:.3f})", "", x["base"] or "(empty)", "",
                  f"**Adapter** ({x['adapter_score']:.3f})", "", x["adapter"] or "(empty)", ""]
        diff = list(difflib.unified_diff((x["base"] or "").splitlines(), (x["adapter"] or "").splitlines(),
                                         "base", "adapter", lineterm=""))
        if diff:
            lines += ["```diff", *diff[:80], "```", ""]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nMean score: base {mean('base_score'):.3f}, adapter {mean('adapter_score'):.3f}. Report: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
