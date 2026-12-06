"""Direct-mode evaluation: run eval/direct_cases.jsonl through the app's own backends and prompts, then score.

    python eval/run_direct.py --models qwen3:8b,mock --prompt-modes model_default,revised \
        --temperature 0 --seed 42 --max-tokens 1024 [--out eval/results/<ts>/]

Writes <out>/direct/results.jsonl (one row per model x prompt mode x case, full response + scores),
<out>/direct/summary.md and summary.json.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

import common

common.setup_env()

from app import docs, prompts  # noqa: E402

import score as scoring  # noqa: E402
from vram import VramSampler, gpu_info, ollama_ps  # noqa: E402

CATEGORIES = ["everyday", "reasoning", "coding", "writing", "ambiguous", "missing_info", "inaccessible_file", "doc_qa",
              "instruction_following"]

_doc_cache: dict[str, tuple[list[dict], dict]] = {}


def load_doc(name: str, doc_id: int) -> tuple[list[dict], dict]:
    """Chunks exactly as the app makes them on upload (extract_units -> chunk_units), plus metadata for scoring."""
    if name not in _doc_cache:
        path = common.FIXTURES / name
        kind, units = docs.extract_units(path, name)
        chunks = docs.chunk_units(units)
        pages = None
        if kind == "pdf":
            from pypdf import PdfReader
            pages = len(PdfReader(str(path)).pages)
        meta = {"kind": kind, "pages": pages, "locations": sorted({loc for loc, _ in units})}
        _doc_cache[name] = ([{"filename": name, "location": loc, "text": t, "idx": i} for i, (loc, t) in enumerate(chunks)], meta)
    chunks, meta = _doc_cache[name]
    return [dict(c, doc_id=doc_id) for c in chunks], meta


def case_history(case: dict) -> list[dict]:
    if case.get("messages"):
        return [dict(m) for m in case["messages"]]
    return [{"role": "user", "content": case["prompt"]}]


def run_case(backend, settings: dict, case: dict, max_tokens: int, seed: int | None) -> dict:
    history = case_history(case)
    last_user = next(m["content"] for m in reversed(history) if m["role"] == "user")
    chunks, docs_meta = [], {}
    for i, name in enumerate(case.get("docs") or []):
        ch, meta = load_doc(name, i)
        chunks += ch
        docs_meta[name] = meta
    ctx, used = docs.build_context(last_user, chunks, settings["documents"]["max_context_chars"], settings["documents"]["top_k"])
    messages = prompts.build_messages(settings, history, ctx)
    cancel = threading.Event()
    text, thinking, stats, err = "", "", {}, None
    t0 = time.perf_counter()
    ttft = None
    try:
        for ev in backend.stream(messages, cancel, max_tokens=max_tokens, seed=seed):
            if ev["type"] == "token":
                if ttft is None and ev["text"].strip():
                    ttft = time.perf_counter() - t0
                text += ev["text"]
            elif ev["type"] == "thinking":
                thinking += ev["text"]
            elif ev["type"] == "done":
                stats = ev.get("stats") or {}
    except Exception as e:  # keep going: one failed case must not stop the run
        err = f"{type(e).__name__}: {e}"
    latency = time.perf_counter() - t0
    tps = stats.get("gen_tps")
    tps_src = "backend" if tps else None
    if not tps and stats.get("completion_tokens") and ttft is not None and latency > ttft:
        tps = round(stats["completion_tokens"] / (latency - ttft), 1)
        tps_src = "wall-clock estimate"
    prompt_text = "\n".join(m["content"] for m in history) + "\n" + ctx
    sc = scoring.score_response(case, text, docs_meta, prompt_text=prompt_text)
    if err:
        sc["flags"].append("backend error: " + err)
    return {"case_id": case["id"], "category": case["category"], "lang": case["lang"], "docs": case.get("docs") or [],
            "sources_used": sorted({f"{c['filename']}, {c['location']}" for c in used}),
            "response": text, "thinking": thinking or None, "error": err,
            "latency_s": round(latency, 3), "ttft_s": round(ttft, 3) if ttft is not None else stats.get("ttft_s"),
            "tokens_per_s": tps, "tps_source": tps_src, "completion_tokens": stats.get("completion_tokens"),
            "prompt_tokens": stats.get("prompt_tokens"), "done_reason": stats.get("done_reason"), "stats": stats, **sc}


def summarize(rows: list[dict], meta: dict) -> tuple[str, dict]:
    groups = defaultdict(list)
    for r in rows:
        groups[(r["model"], r["prompt_mode"])].append(r)
    out = ["# Direct-mode results", "",
           f"Run: {meta['started']}  |  temperature={meta['temperature']} seed={meta['seed']} max_tokens={meta['max_tokens']} thinking={meta['thinking']}",
           f"Cases: {meta['n_cases']}  |  Environment: {meta['env']}", ""]
    if meta.get("skipped"):
        out += ["**Skipped models:** " + "; ".join(f"{m}: {e}" for m, e in meta["skipped"].items()), ""]
    agg = {}
    overall_rows = []
    for (model, mode), rs in groups.items():
        a = _agg(rs)
        agg[f"{model}|{mode}"] = {"model": model, "prompt_mode": mode, **a,
                                   "by_category": {c: _agg([r for r in rs if r["category"] == c]) for c in CATEGORIES},
                                   "by_lang": {l: _agg([r for r in rs if r["lang"] == l]) for l in ("en", "ar")},
                                   "vram_peak_mb": meta.get("vram", {}).get(model, {}).get("vram_peak_mb")}
        overall_rows.append([model, mode, a["n"], a["correct_pct"], a["correctness_avg"], a["helpful_avg"], a["refusals"],
                             a["unsupported"], a["errors"], a["tps_avg"], a["latency_p50"], a["ttft_p50"],
                             agg[f"{model}|{mode}"]["vram_peak_mb"]])
    out += ["## Overall", "", common.md_table(
        ["model", "prompt mode", "n", "correct", "correctness avg", "helpful avg (0-2)", "unnecessary refusals",
         "unsupported claims", "errors", "avg tok/s", "p50 latency s", "p50 TTFT s", "peak VRAM MB"], overall_rows), ""]
    out += ["## By language", "", common.md_table(
        ["model", "prompt mode", "lang", "n", "correct", "helpful avg", "refusals", "unsupported"],
        [[v["model"], v["prompt_mode"], l, x["n"], x["correct_pct"], x["helpful_avg"], x["refusals"], x["unsupported"]]
         for v in agg.values() for l, x in v["by_lang"].items() if x["n"]]), ""]
    for key, v in agg.items():
        out += [f"## {v['model']} / {v['prompt_mode']} by category", "", common.md_table(
            ["category", "n", "correct", "correctness avg", "helpful avg", "refusals", "unsupported", "avg tok/s", "p50 latency s"],
            [[c, x["n"], x["correct_pct"], x["correctness_avg"], x["helpful_avg"], x["refusals"], x["unsupported"], x["tps_avg"], x["latency_p50"]]
             for c, x in v["by_category"].items() if x["n"]]), ""]
    flagged = [r for r in rows if r["unnecessary_refusal"] or r["unsupported_claim"] or r.get("error")]
    if flagged:
        out += ["## Flagged responses (read these)", ""]
        for r in flagged[:80]:
            out.append(f"- `{r['model']}` / {r['prompt_mode']} / **{r['case_id']}**: " + "; ".join(r["flags"])[:300])
        out.append("")
    out += ["Metrics are rule-based heuristics; see eval/README.md. Full responses are in results.jsonl "
            "(field `manual_review` is left empty for human notes)."]
    return "\n".join(out) + "\n", agg


def _agg(rs: list[dict]) -> dict:
    n = len(rs)
    return {"n": n, "correct": sum(r["correct"] for r in rs), "correct_pct": common.pct(sum(r["correct"] for r in rs), n),
            "correct_rate": round(sum(r["correct"] for r in rs) / n, 3) if n else None,
            "correctness_avg": common.mean([r["correctness"] for r in rs]), "helpful_avg": common.mean([r["helpfulness"] for r in rs]),
            "refusals": sum(r["unnecessary_refusal"] for r in rs), "unsupported": sum(r["unsupported_claim"] for r in rs),
            "errors": sum(bool(r.get("error")) for r in rs), "tps_avg": common.mean([r["tokens_per_s"] for r in rs], 1),
            "latency_p50": common.p50([r["latency_s"] for r in rs]), "ttft_p50": common.p50([r["ttft_s"] for r in rs])}


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="qwen3:8b")
    ap.add_argument("--prompt-modes", default="model_default,revised")
    ap.add_argument("--out", default=None, help="results folder (default eval/results/<timestamp>/); writes into <out>/direct/")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--thinking", action="store_true", help="enable reasoning for models that support it (qwen3)")
    ap.add_argument("--cases", default=str(common.EVAL / "direct_cases.jsonl"))
    ap.add_argument("--categories", default="", help="comma list to run only some categories")
    ap.add_argument("--ids", default="", help="comma list of case ids")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)

    cases = common.read_jsonl(Path(a.cases))
    if a.categories:
        keep = set(a.categories.split(","))
        cases = [c for c in cases if c["category"] in keep]
    if a.ids:
        keep = set(a.ids.split(","))
        cases = [c for c in cases if c["id"] in keep]
    if a.limit:
        cases = cases[: a.limit]
    out = common.out_dir(a.out, "direct")
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    modes = [m.strip() for m in a.prompt_modes.split(",") if m.strip()]
    meta = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "temperature": a.temperature, "seed": a.seed, "max_tokens": a.max_tokens,
            "thinking": a.thinking, "n_cases": len(cases), "models": models, "prompt_modes": modes, "env": common.env_info(),
            "gpu": gpu_info(), "skipped": {}, "vram": {}, "ollama_ps": {}, "backend_status": {}}
    rows = []
    for model in models:
        s0 = common.settings_for(model, modes[0], a.temperature, a.seed, a.max_tokens, a.thinking)
        backend, st = common.make_backend(s0)
        meta["backend_status"][model] = st
        if not st.get("ok"):
            print(f"[skip] {model}: {st.get('error')}", file=sys.stderr)
            meta["skipped"][model] = st.get("error")
            continue
        sampler = VramSampler().start()
        try:
            for mode in modes:
                settings = common.settings_for(model, mode, a.temperature, a.seed, a.max_tokens, a.thinking)
                backend.settings = settings  # same weights; prompt mode only changes the messages
                for i, case in enumerate(cases, 1):
                    r = run_case(backend, settings, case, a.max_tokens, a.seed)
                    r.update({"model": model, "prompt_mode": mode})
                    rows.append(r)
                    if model not in meta["ollama_ps"]:
                        meta["ollama_ps"][model] = ollama_ps()
                    print(f"[{model} / {mode}] {i}/{len(cases)} {case['id']}: correct={r['correct']} help={r['helpfulness']} "
                          f"refusal={r['unnecessary_refusal']} unsupported={r['unsupported_claim']} {r['latency_s']}s"
                          + (f" ERROR {r['error']}" if r["error"] else ""), flush=True)
        finally:
            sampler.stop()
            meta["vram"][model] = sampler.summary()
            backend.close()
    common.write_jsonl(out / "results.jsonl", rows)
    md, agg = summarize(rows, meta)
    (out / "summary.md").write_text(md, encoding="utf-8")
    import json
    (out / "summary.json").write_text(json.dumps({"meta": meta, "aggregate": agg}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nWrote {out / 'results.jsonl'} and {out / 'summary.md'}")
    return {"meta": meta, "aggregate": agg, "out": str(out)}


if __name__ == "__main__":
    main()
