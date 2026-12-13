"""Run the scorecard against one or more local models and save each run.

    python eval/scorecard/run.py --models qwen3:8b                 # full set, ~80 questions
    python eval/scorecard/run.py --models qwen3:8b --quick 4       # 4 per category, a few minutes
    python eval/scorecard/run.py --models qwen3:8b,ollama:qwen2.5:1.5b-instruct
    python eval/scorecard/run.py --models mock                     # plumbing check, no model needed

Models are ids from config/models.json (or eval/models_extra.json), or `ollama:<tag>` for any pulled Ollama model
(for example `ollama:qwen2.5:1.5b-instruct`, the model Mentis web uses in the browser by default).

It goes through the app's own backend (app/llm.py) and, by default, the app's own system prompt, so the score is
what My AI really does. Generation is fixed (temperature 0, seed 42, thinking off) so runs are comparable.
Each run is saved as eval/scorecard/runs/<time>_<model>.json, then the report is rebuilt (report.py).
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # eval/ (common.py)
sys.path.insert(0, str(HERE))

import common  # noqa: E402

common.setup_env()

from app import config, prompts  # noqa: E402

import report  # noqa: E402
import scoring  # noqa: E402

RUNS = HERE / "runs"
QUESTIONS = HERE / "questions.json"
WARMUP = "Reply with one short sentence: what is 2 + 2?"


def add_adhoc_models(ids: list[str]):
    """Let `ollama:<tag>` work without editing config/models.json (this process only)."""
    adhoc = {}
    for mid in ids:
        if mid.startswith("ollama:"):
            tag = mid.split(":", 1)[1]
            adhoc[mid] = {"label": f"{tag} (Ollama)", "backend": "ollama", "ollama_tag": tag, "num_ctx": 8192,
                          "supports_thinking": tag.startswith("qwen3"), "sampling": {}}
    if not adhoc:
        return
    orig = config.load_registry

    def load_registry():
        return {**adhoc, **orig()}

    load_registry._eval_patched = True
    config.load_registry = load_registry


def run_one(backend, messages, max_tokens, seed, thinking):
    cancel = threading.Event()
    text, think_chars, stats, err, ttft = "", 0, {}, None, None
    t0 = time.perf_counter()
    try:
        for ev in backend.stream(messages, cancel, max_tokens=max_tokens, seed=seed, thinking=thinking):
            if ev["type"] == "token":
                if ttft is None and ev["text"].strip():
                    ttft = time.perf_counter() - t0
                text += ev["text"]
            elif ev["type"] == "thinking":
                think_chars += len(ev["text"])
            elif ev["type"] == "done":
                stats = ev.get("stats") or {}
    except Exception as e:  # one failed question must not stop the run
        err = f"{type(e).__name__}: {e}"
    total = time.perf_counter() - t0
    tps = stats.get("gen_tps")
    if tps is None and stats.get("completion_tokens") and ttft is not None and total > ttft:
        tps = round(stats["completion_tokens"] / (total - ttft), 1)  # backends without exact token timing
    return {"response": text, "thinking_chars": think_chars, "ttft_s": round(ttft, 3) if ttft is not None else None,
            "gen_tps": tps, "completion_tokens": stats.get("completion_tokens"), "total_s": round(total, 3),
            "done_reason": stats.get("done_reason"), "error": err}


def run_model(model: str, items: list[dict], qs: dict, a) -> Path | None:
    settings = common.settings_for(model, prompt_mode=a.system, temperature=a.temperature, seed=a.seed,
                                   max_tokens=1024, thinking=a.thinking)
    backend, status = common.make_backend(settings)
    if not status.get("ok"):
        print(f"[{model}] skipped: {status.get('error')}")
        return None
    entry = config.model_entry(settings)
    print(f"[{model}] warming up (load time)...", flush=True)
    warm = run_one(backend, prompts.build_messages(settings, [{"role": "user", "content": WARMUP}]), 32, a.seed, a.thinking)
    rows = []
    for n, it in enumerate(items, 1):
        msgs = prompts.build_messages(settings, [{"role": "user", "content": it["prompt"]}])
        max_tok = it.get("max_tokens", 512) * (4 if a.thinking else 1)
        r = run_one(backend, msgs, max_tok, a.seed, a.thinking)
        s = scoring.score_item(it, r["response"]) if not r["error"] else {"score": 0.0, "correct": False, "checks": {}, "extracted": None}
        rows.append({"id": it["id"], "category": it["category"], "lang": it["lang"], **r, **s})
        mark = "ok " if s["correct"] else ("ERR" if r["error"] else "x  ")
        tps = f"{r['gen_tps']} tok/s" if r["gen_tps"] else ""
        print(f"[{model}] {n:>2}/{len(items)} {mark} {it['id']:<4} {it['category']:<9} {r['total_s']:>6.1f}s {tps}", flush=True)
    summary = scoring.summarize(items, rows)
    summary["speed"]["load_s"] = warm["total_s"]
    run = {
        "schema": 1, "set_version": qs["set_version"], "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "runner": "python", "quick": a.quick or 0,
        "model": {"id": model, "label": entry.get("label", model), "backend": entry.get("backend"),
                  "digest": status.get("digest"), "details": status.get("details")},
        "settings": {"temperature": a.temperature, "seed": a.seed, "thinking": a.thinking, "system_prompt": a.system},
        "env": common.env_info(), "summary": summary, "items": rows,
    }
    if a.label:
        run["label"] = a.label
    RUNS.mkdir(parents=True, exist_ok=True)
    safe = model.replace(":", "-").replace("/", "-")
    path = RUNS / f"{time.strftime('%Y%m%d-%H%M%S')}_{safe}.json"
    path.write_text(json.dumps(run, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    cats = "  ".join(f"{scoring.CATEGORY_LABELS.get(k, k)} {v['score']:.0f}" for k, v in summary["categories"].items())
    sp = summary["speed"]
    print(f"[{model}] SCORE {summary['overall']}/100   {cats}")
    print(f"[{model}] speed: first token {sp['ttft_p50_s']} s (median), {sp['tps_p50']} tokens/s, load {sp['load_s']} s")
    print(f"[{model}] saved {path}")
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="qwen3:8b", help="comma-separated model ids, or ollama:<tag>")
    ap.add_argument("--quick", type=int, default=0, help="only the first N questions of each category")
    ap.add_argument("--categories", help="comma-separated subset, e.g. math,arabic")
    ap.add_argument("--ids", help="comma-separated question ids")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--thinking", action="store_true", help="Qwen3 reasoning on (slower; off in the app by default)")
    ap.add_argument("--system", default="revised", choices=["revised", "model_default"],
                    help="revised = the app's system prompt (default); model_default = none")
    ap.add_argument("--label", help="a note saved with the run, e.g. 'new prompt v2'")
    a = ap.parse_args()
    qs = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    items = qs["items"]
    if a.categories:
        keep = set(a.categories.split(","))
        items = [i for i in items if i["category"] in keep]
    if a.ids:
        keep = set(a.ids.split(","))
        items = [i for i in items if i["id"] in keep]
    items = scoring.pick_items(items, a.quick)
    if not items:
        sys.exit("no questions selected")
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    add_adhoc_models(models)
    saved = [p for m in models if (p := run_model(m, items, qs, a))]
    if saved:
        md, html = report.build(RUNS)
        print(f"report: {md}\n        {html}")


if __name__ == "__main__":
    main()
