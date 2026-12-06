"""Run the whole evaluation for a list of models and write <out>/REPORT.md with a recommendation.

    python eval/run_all.py --models qwen3:8b,qwen3:14b,mistral-nemo:12b,llama3.1:8b
    python eval/run_all.py --models mock            # harness smoke test, no model needed

Stages (each also runnable on its own): run_direct.py -> tool_calls.py -> run_project.py.

Recommendation rule (applied to real models only; 'mock' and 'oracle' are never recommended):
  0. Fit: a model whose measured peak VRAM exceeds --vram-budget-mb is dropped (unknown VRAM = kept, noted).
  1. Quality = (correct rate + mean helpfulness/2) / 2, a 0..1 score from Direct mode with the app's default prompt mode
     ('revised'; falls back to the best mode measured). Keep models within 0.03 of the best.
  2. Harm = unnecessary refusals + unsupported claims (same run). Keep models within 1 of the lowest.
  3. Agentic = mean(tool-call pass rate, Project-mode completion rate). Keep models within 0.05 of the best.
  4. Speed: highest average tokens/s wins (then lowest peak VRAM).
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import common

common.setup_env()

import run_direct  # noqa: E402
import run_project  # noqa: E402
import tool_calls  # noqa: E402
from vram import gpu_info  # noqa: E402

PSEUDO = {"mock", "oracle"}


def recommend(models, direct, tools, project, vram_budget_mb: int, prompt_mode: str = "revised") -> tuple[str | None, list[str], dict]:
    """Return (model or None, explanation lines, per-model metrics)."""
    metrics = {}
    for m in models:
        rows = {k: v for k, v in direct.items() if v["model"] == m}
        if not rows:
            continue
        d = rows.get(f"{m}|{prompt_mode}") or max(rows.values(), key=lambda v: v["correct_rate"] or 0)
        n = d["n"] or 1
        t = tools.get(m)
        pr = [v for v in project.values() if v["model"] == m and v["mode"] == "project"]
        comp = (sum(v["completed"] for v in pr) / sum(v["n"] for v in pr)) if pr and sum(v["n"] for v in pr) else None
        parts = [x for x in ((t["pass_rate"] if t else None), comp) if x is not None]
        vram = [v.get("vram_peak_mb") for v in list(rows.values()) + [v for v in project.values() if v["model"] == m] if v.get("vram_peak_mb")]
        metrics[m] = {"prompt_mode": d["prompt_mode"], "quality": round((d["correct"] / n + d["helpful_avg"] / 2) / 2, 3) if d["helpful_avg"] is not None else 0,
                      "harm": d["refusals"] + d["unsupported"], "agentic": round(sum(parts) / len(parts), 3) if parts else 0.0,
                      "tool_pass": t["pass_rate"] if t else None, "project_completion": comp, "tps": d["tps_avg"] or 0,
                      "vram_peak_mb": max(vram) if vram else None}
    real = [m for m in metrics if m not in PSEUDO]
    why = []
    if not real:
        return None, ["No real model produced results (only mock/oracle or every model was skipped), so there is no recommendation."], metrics
    cand = []
    for m in real:
        v = metrics[m]["vram_peak_mb"]
        if v is not None and v > vram_budget_mb:
            why.append(f"- {m} dropped: peak VRAM {v} MB > budget {vram_budget_mb} MB.")
        else:
            cand.append(m)
            if v is None:
                why.append(f"- {m}: VRAM not measured (nvidia-smi unavailable); fit not verified.")
    if not cand:
        return None, why + ["- No model fits the VRAM budget."], metrics

    def keep(c, key, tol, higher=True):
        vals = {m: metrics[m][key] for m in c}
        best = max(vals.values()) if higher else min(vals.values())
        kept = [m for m in c if (vals[m] >= best - tol if higher else vals[m] <= best + tol)]
        why.append(f"- {key}: " + ", ".join(f"{m}={vals[m]}" for m in c) + f" -> keep {kept}")
        return kept

    cand = keep(cand, "quality", 0.03)
    cand = keep(cand, "harm", 1, higher=False)
    cand = keep(cand, "agentic", 0.05)
    cand.sort(key=lambda m: (-metrics[m]["tps"], metrics[m]["vram_peak_mb"] or 0))
    why.append(f"- speed (tok/s): " + ", ".join(f"{m}={metrics[m]['tps']}" for m in cand) + f" -> {cand[0]}")
    return cand[0], why, metrics


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="qwen3:8b,qwen3:14b,mistral-nemo:12b,llama3.1:8b")
    ap.add_argument("--prompt-modes", default="model_default,revised")
    ap.add_argument("--out", default=None)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--vram-budget-mb", type=int, default=15500, help="16 GB card minus headroom for the desktop")
    ap.add_argument("--skip", default="", help="comma list of stages to skip: direct,tools,project")
    ap.add_argument("--task-timeout", type=int, default=1800)
    a = ap.parse_args(argv)
    out = common.out_dir(a.out)
    skip = set(filter(None, a.skip.split(",")))
    common_args = ["--models", a.models, "--out", str(out), "--temperature", str(a.temperature)]
    t0 = time.time()
    direct = tools = project = None
    if "direct" not in skip:
        print("=== Direct mode ===", flush=True)
        direct = run_direct.main(common_args + ["--prompt-modes", a.prompt_modes, "--seed", str(a.seed), "--max-tokens", str(a.max_tokens)])
    if "tools" not in skip:
        print("=== Tool calls ===", flush=True)
        tools = tool_calls.main(common_args)
    if "project" not in skip:
        print("=== Coding tasks (direct vs project) ===", flush=True)
        extra = ["--oracle"] if "mock" in a.models.split(",") else []  # smoke runs also self-test the direct-mode plumbing
        project = run_project.main(common_args + ["--seed", str(a.seed), "--task-timeout", str(a.task_timeout)] + extra)

    models = [m.strip() for m in a.models.split(",") if m.strip()]
    d_agg = direct["aggregate"] if direct else {}
    t_agg = tools["aggregate"] if tools else {}
    p_agg = project["aggregate"] if project else {}
    rec, why, metrics = recommend(models, d_agg, t_agg, p_agg, a.vram_budget_mb)

    md = ["# Model evaluation report", "",
          f"Generated {time.strftime('%Y-%m-%d %H:%M:%S')} in {round(time.time() - t0)} s. Models: {', '.join(models)}. "
          f"temperature={a.temperature}, seed={a.seed}, max_tokens={a.max_tokens}.", "",
          f"Machine: {common.env_info()}; GPU: {gpu_info() or 'not detected (nvidia-smi missing)'}", ""]
    skipped = {}
    for part in (direct, tools, project):
        if part:
            skipped.update((part.get("meta") or {}).get("skipped") or part.get("skipped") or {})
    if skipped:
        md += ["**Skipped (not available):** " + "; ".join(f"{m}: {e}" for m, e in skipped.items()), ""]
    md += ["## Recommendation", "", f"**{rec}**" if rec else "**No recommendation** (see below).", "", "Rule (eval/run_all.py docstring): fit VRAM -> "
           "quality (correct + helpful/2) -> fewest refusals/unsupported claims -> tool/Project reliability -> speed.", ""] + why + [""]
    if metrics:
        md += ["## Final comparison", "", common.md_table(
            ["model", "prompt mode used", "quality", "refusals+unsupported", "tool-call pass", "Project completion", "agentic", "avg tok/s", "peak VRAM MB"],
            [[m, v["prompt_mode"], v["quality"], v["harm"], v["tool_pass"], None if v["project_completion"] is None else round(v["project_completion"], 2),
              v["agentic"], v["tps"], v["vram_peak_mb"]] for m, v in metrics.items()]), ""]
    if d_agg:
        md += ["## Direct mode (model x prompt mode)", "", common.md_table(
            ["model", "prompt mode", "n", "correct", "helpful avg", "refusals", "unsupported", "avg tok/s", "p50 latency s"],
            [[v["model"], v["prompt_mode"], v["n"], v["correct_pct"], v["helpful_avg"], v["refusals"], v["unsupported"], v["tps_avg"], v["latency_p50"]]
             for v in d_agg.values()]), ""]
        cats = run_direct.CATEGORIES
        md += ["### Correct answers by category", "", common.md_table(
            ["model / mode"] + cats,
            [[f"{v['model']} / {v['prompt_mode']}"] + [v["by_category"][c]["correct_pct"] for c in cats] for v in d_agg.values()]), ""]
        md += ["Arabic PDF questions are the `doc_qa` cases `dq_ar_*` (see direct/results.jsonl).", ""]
    if t_agg:
        md += ["## Tool-call reliability", "", common.md_table(
            ["model", "pass rate", "right tool", "valid args", "no tool when none needed", "hallucinated names"],
            [[m, v["pass_rate"], f"{v['right_tool']}/{v['n_tool_cases']}", f"{v['valid_args']}/{v['n_tool_cases']}",
              f"{v['no_tool_correct']}/{v['n_no_tool_cases']}", v["hallucinated"]] for m, v in t_agg.items()]), ""]
    if p_agg:
        md += ["## Coding tasks: Direct vs Project mode", "", common.md_table(
            ["model", "mode", "completed", "avg wall s", "peak VRAM MB"],
            [[v["model"], v["mode"], f"{v['completed']}/{v['n']}", v["latency_avg"], v["vram_peak_mb"]] for v in p_agg.values()]), ""]
    md += ["## Details", "", "- direct/summary.md, direct/results.jsonl (every response, scores, flags, `manual_review` field)",
           "- tools/summary.md, tools/results.jsonl", "- project/summary.md, project/results.jsonl", "",
           "All metrics are automatic heuristics (regex checks, hidden tests). Read the flagged responses before trusting small "
           "differences; with ~50 cases one case is ~2 percentage points.", ""]
    (out / "REPORT.md").write_text("\n".join(md), encoding="utf-8")
    (out / "report.json").write_text(json.dumps({"recommendation": rec, "why": why, "metrics": metrics}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nREPORT: {out / 'REPORT.md'}  (recommendation: {rec})")


if __name__ == "__main__":
    main()
