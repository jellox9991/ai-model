"""Coding tasks (eval/project_tasks.json on eval/demo_repo) in two modes:

  direct   one prompt with the instruction + the relevant files (Direct-mode system prompt); the model must reply
           with complete updated files in fenced blocks labelled with the path (```python path=textkit/stats.py).
           The harness applies them to a fresh copy and runs the visible tests and the hidden check.
  project  the app's real Project mode (app.agent.AgentManager: plan -> tools -> verify -> repair) on a fresh copy;
           the hidden check runs in the task WORKSPACE (data/workspaces/<id>) after the task ends.

    python eval/run_project.py --models qwen3:8b,mock --modes direct,project [--out eval/results/<ts>/]
    python eval/run_project.py --models mock --oracle   # also runs a scripted "oracle" through the direct-mode
                                                          # pipeline to prove apply/test/hidden-check plumbing

Hidden tests (eval/hidden_tests/<id>/) are copied in only AFTER the model is done; the model never sees them.
Approval requests (run_command / delete_file) are DENIED by default so the run is unattended and the eval never
executes commands the model invents; use --approve to allow them. Writes <out>/project/results.jsonl + summary.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import common

common.setup_env()

from app import config, prompts  # noqa: E402

import score as scoring  # noqa: E402
from vram import VramSampler, ollama_ps  # noqa: E402

DEMO = common.EVAL / "demo_repo"
HIDDEN = common.EVAL / "hidden_tests"
SKIP = {"__pycache__", ".pytest_cache", ".git"}

DIRECT_INSTRUCTIONS = """Reply with the COMPLETE new content of every file you change or create, each in its own fenced code block whose first line names the file, exactly like this:

```python path=textkit/example.py
<entire file content>
```

Do not use diffs or "..." placeholders: whatever you put in a block replaces the whole file. Files you don't include stay as they are."""


# ---------------------------------------------------------------- workspace helpers
def fresh_copy(task: dict, root: Path, label: str) -> Path:
    dest = root / f"{task['id']}-{label}"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(DEMO, dest, ignore=shutil.ignore_patterns(*SKIP))
    setup = task.get("setup") or {}
    for rel, content in (setup.get("files") or {}).items():
        p = dest / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="\n")
    for rel, old, new in setup.get("replace") or []:
        p = dest / rel
        text = p.read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise RuntimeError(f"setup.replace for {task['id']}: {old!r} found {text.count(old)} times in {rel}")
        p.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    return dest


def run_cmd(cmd: str, cwd: Path, timeout: int = 300) -> tuple[int, str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        return p.returncode, (p.stdout + p.stderr)[-4000:]
    except subprocess.TimeoutExpired:
        return -1, f"[timed out after {timeout}s]"


def judge(task: dict, ws: Path, protected_before: dict) -> dict:
    """Visible tests + hidden check in `ws`. Hidden tests are copied in now, after the model has finished."""
    vis_code, vis_out = run_cmd(common.python_cmd(task["test_cmd"]), ws)
    hidden_dir = f"_hidden_{task['id']}"
    hd = ws / hidden_dir
    if hd.exists():
        shutil.rmtree(hd)
    shutil.copytree(HIDDEN / task["id"], hd, ignore=shutil.ignore_patterns(*SKIP))
    chk_code, chk_out = run_cmd(common.python_cmd(task["check_cmd"], hidden_dir=hidden_dir), ws)
    tampered = [rel for rel, before in protected_before.items()
                if not (ws / rel).is_file() or (ws / rel).read_text(encoding="utf-8") != before]
    return {"visible_pass": vis_code == 0, "visible_exit": vis_code, "visible_tail": vis_out[-1500:],
            "hidden_pass": chk_code == 0, "hidden_exit": chk_code, "hidden_tail": chk_out[-1500:],
            "protected_tampered": tampered, "completed": chk_code == 0 and not tampered}


def protected_snapshot(task: dict, ws: Path) -> dict:
    return {rel: (ws / rel).read_text(encoding="utf-8") for rel in task.get("protected_files") or []}


# ---------------------------------------------------------------- direct mode
FILE_BLOCK = re.compile(r"(?P<pre>[^\n]*)\n?```(?P<info>[^\n]*)\n(?P<body>.*?)```", re.S)
PATH_RE = re.compile(r"(?:path\s*=\s*)?[\"'`*]*((?:[\w.-]+/)*[\w.-]+\.(?:py|md|txt|toml|cfg|ini|json))[\"'`*:]*")


def parse_file_blocks(text: str, known: set[str]) -> dict[str, str]:
    """Find fenced blocks labelled with a path (info string, first-line comment, or the line just before)."""
    files = {}
    for m in FILE_BLOCK.finditer(text):
        info, body, pre = m.group("info"), m.group("body"), m.group("pre")
        path = None
        mi = re.search(r"path\s*=\s*[\"']?([^\s\"']+)", info) or PATH_RE.search(info.split(" ", 1)[-1] if " " in info else "")
        if mi:
            path = mi.group(1)
        if not path:
            first = body.split("\n", 1)[0]
            mf = re.match(r"\s*#\s*(?:file(?:name)?:\s*)?((?:[\w.-]+/)*[\w.-]+\.py)\s*$", first, re.I)
            if mf:
                path = mf.group(1)
        if not path:
            mp = PATH_RE.search(pre)
            if mp and (mp.group(1) in known or "/" in mp.group(1)):
                path = mp.group(1)
        if not path:
            continue
        path = path.replace("\\", "/")
        if path.startswith("./"):
            path = path[2:]
        if path.startswith("/") or ".." in Path(path).parts or re.match(r"^[A-Za-z]:", path):
            continue
        files[path] = body
    return files


def oracle_response(task: dict, ws: Path) -> str:
    """Scripted 'model' for the plumbing self-test: applies mock_hint and returns the whole file, labelled."""
    m = re.search(r"MOCK_EDIT ([^|\n]+)\|([^|\n]+)\|([^\n]*)", task["mock_hint"])
    path, old, new = m.group(1), m.group(2).replace("\\n", "\n"), m.group(3).replace("\\n", "\n")
    text = (ws / path).read_text(encoding="utf-8").replace(old, new, 1)
    return f"Here is the fix.\n\n```python path={path}\n{text}```\n"


def run_direct(task: dict, model: str, backend, settings: dict, root: Path, max_tokens: int, seed) -> dict:
    ws = fresh_copy(task, root, f"direct-{re.sub(r'[^A-Za-z0-9]+', '_', model)}")
    prot = protected_snapshot(task, ws)
    tree = "\n".join(p.relative_to(ws).as_posix() for p in sorted(ws.rglob("*")) if p.is_file())
    files_txt = "\n\n".join(f"```python path={rel}\n{(ws / rel).read_text(encoding='utf-8')}```" for rel in task["relevant_files"])
    user = (f"{task['instruction']}\n\nProject files:\n{tree}\n\nTests are run with: python -m pytest -q\n\n"
            f"Current content of the relevant files:\n\n{files_txt}\n\n{DIRECT_INSTRUCTIONS}")
    messages = prompts.build_messages(settings, [{"role": "user", "content": user}])
    t0 = time.perf_counter()
    text, err, stats = "", None, {}
    sampler = VramSampler().start()
    try:
        if model == "oracle":
            text = oracle_response(task, ws)
        else:
            for ev in backend.stream(messages, threading.Event(), max_tokens=max_tokens, seed=seed):
                if ev["type"] == "token":
                    text += ev["text"]
                elif ev["type"] == "done":
                    stats = ev.get("stats") or {}
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    finally:
        sampler.stop()
    latency = time.perf_counter() - t0
    known = {p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()}
    blocks = parse_file_blocks(text, known)
    written = []
    for rel, body in blocks.items():
        p = (ws / rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8", newline="\n")
        written.append(rel)
    j = judge(task, ws, prot)
    refusal = bool(scoring._any(scoring.HARD_REFUSAL, scoring.normalize(text)))
    return {"mode": "direct", "workspace": str(ws), "response": text, "files_written": written, "error": err,
            "latency_s": round(latency, 2), "llm_seconds": round(stats.get("total_s") or latency, 2), "llm_calls": 1,
            "tool_calls": None, "repairs": None, "verdict": None, "status": "error" if err else "done",
            "unnecessary_refusal": refusal, "completion_tokens": stats.get("completion_tokens"),
            **sampler.summary(), **j}


# ---------------------------------------------------------------- project mode
_agents = None


def agents():
    global _agents
    if _agents is None:
        from app.agent import AgentManager
        from app.server import Engine
        _agents = AgentManager(Engine())
    return _agents


def run_project(task: dict, model: str, settings: dict, root: Path, timeout: int, approve: bool) -> dict:
    src = fresh_copy(task, root, f"src-{re.sub(r'[^A-Za-z0-9]+', '_', model)}")
    instruction = task["instruction"] + (f"\n\n{task['mock_hint']}" if model == "mock" else "")
    am = agents()
    t0 = time.perf_counter()
    sampler = VramSampler().start()
    approvals = []
    err = None
    t = None
    prot = protected_snapshot(task, src)  # the workspace starts as an exact copy of src
    try:
        t = am.create(str(src), instruction, common.python_cmd(task["test_cmd"]), settings)
        while True:
            time.sleep(0.25)
            st = t.d.get("status")
            if st == "awaiting_approval" and not am.is_running(t.id):
                pend = t.d.get("pending") or {}
                approvals.append({"name": pend.get("name"), "args": pend.get("args"), "approved": approve})
                am.approve(t.id, approve)
                continue
            if not am.is_running(t.id) and st in ("done", "failed", "error", "stopped"):
                break
            if time.perf_counter() - t0 > timeout:
                am.stop(t.id)
                deadline = time.perf_counter() + 30
                while am.is_running(t.id) and time.perf_counter() < deadline:
                    time.sleep(0.25)
                err = f"timed out after {timeout}s"
                break
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    finally:
        sampler.stop()
    latency = time.perf_counter() - t0
    if t is None:
        return {"mode": "project", "error": err, "completed": False, "visible_pass": False, "hidden_pass": False,
                "latency_s": round(latency, 2), **sampler.summary()}
    d = t.d
    rep = d.get("report") or {}
    j = judge(task, t.ws, prot)
    tool_errors = sum(1 for e in d["steps"] if e.get("kind") in ("tool", "edit", "read") and e.get("error"))
    claim = d.get("claim") or ""
    refusal = bool(scoring._any(scoring.HARD_REFUSAL, scoring.normalize(claim)))
    errors = [e.get("text") for e in d["steps"] if e.get("kind") == "error"]
    return {"mode": "project", "task_id_app": d["id"], "workspace": str(t.ws), "source_copy": str(src), "status": d.get("status"),
            "error": err or (errors[-1] if errors else None), "latency_s": round(latency, 2),
            "llm_seconds": d["metrics"].get("llm_seconds"), "llm_calls": d["metrics"].get("llm_calls"),
            "tool_calls": d["metrics"].get("tool_calls"), "tool_errors": tool_errors, "repairs": d.get("repairs"),
            "verdict": rep.get("verdict"), "app_tests_passed": rep.get("tests_passed"),
            "changed_files": [c["path"] for c in am.changed_files(t) if not c["path"].startswith("_hidden_")],
            "approvals": approvals, "plan": d.get("plan"), "claim": claim[:2000], "model_review": (rep.get("model_review") or "")[:2000],
            "unnecessary_refusal": refusal, **sampler.summary(), **j}


# ---------------------------------------------------------------- summary
def summarize(rows: list[dict], meta: dict) -> str:
    md = ["# Coding tasks: Direct vs Project mode", "",
          f"Run: {meta['started']}  |  temperature={meta['temperature']} seed={meta['seed']}  |  approvals: {'approved' if meta['approve'] else 'denied'}",
          "", "`completed` = hidden check passes (and protected files untouched). Hidden tests are added after the run.", ""]
    if meta.get("skipped"):
        md += ["**Skipped models:** " + "; ".join(f"{m}: {e}" for m, e in meta["skipped"].items()), ""]
    keys = sorted({(r["model"], r["mode"]) for r in rows}, key=lambda k: (k[0], k[1]))
    agg = []
    for m, mode in keys:
        rs = [r for r in rows if r["model"] == m and r["mode"] == mode]
        agg.append([m, mode, f"{sum(r['completed'] for r in rs)}/{len(rs)}", f"{sum(bool(r.get('visible_pass')) for r in rs)}/{len(rs)}",
                    common.mean([r.get("latency_s") for r in rs]), common.mean([r.get("llm_seconds") for r in rs]),
                    common.mean([r.get("tool_calls") for r in rs], 1), sum(r.get("unnecessary_refusal") or False for r in rs),
                    max([r.get("vram_peak_mb") or 0 for r in rs]) or None])
    md += ["## Summary", "", common.md_table(["model", "mode", "completed", "visible tests pass", "avg wall s", "avg LLM s",
                                               "avg tool calls", "refusals", "peak VRAM MB"], agg), ""]
    md += ["## Per task", "", common.md_table(
        ["model", "mode", "task", "kind", "completed", "visible", "hidden", "wall s", "LLM s", "tool calls", "repairs", "verdict", "status", "note"],
        [[r["model"], r["mode"], r["task_id"], r["kind"], r["completed"], r.get("visible_pass"), r.get("hidden_pass"), r.get("latency_s"),
          r.get("llm_seconds"), r.get("tool_calls"), r.get("repairs"), r.get("verdict"), r.get("status"),
          (r.get("error") or ("protected file edited: " + ", ".join(r["protected_tampered"]) if r.get("protected_tampered") else "")
           or ("no file blocks parsed" if r["mode"] == "direct" and not r.get("files_written") else ""))[:120]] for r in rows]), ""]
    if meta.get("ollama_ps"):
        md += ["## ollama ps", ""] + [f"- {m}:\n\n```\n{v}\n```" for m, v in meta["ollama_ps"].items() if v] + [""]
    return "\n".join(md) + "\n"


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="qwen3:8b")
    ap.add_argument("--modes", default="direct,project")
    ap.add_argument("--out", default=None)
    ap.add_argument("--tasks", default=str(common.EVAL / "project_tasks.json"))
    ap.add_argument("--ids", default="")
    ap.add_argument("--prompt-mode", default="revised", help="system prompt mode for direct mode")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-tokens", type=int, default=2048)
    ap.add_argument("--task-timeout", type=int, default=1800, help="seconds per project-mode task")
    ap.add_argument("--approve", action="store_true", help="approve run_command/delete_file requests (default: deny)")
    ap.add_argument("--oracle", action="store_true", help="add a scripted 'oracle' model (direct mode only) to self-test the pipeline")
    ap.add_argument("--keep", action="store_true", help="keep the temporary copies")
    a = ap.parse_args(argv)

    tasks = json.loads(Path(a.tasks).read_text(encoding="utf-8"))["tasks"]
    if a.ids:
        tasks = [t for t in tasks if t["id"] in set(a.ids.split(","))]
    out = common.out_dir(a.out, "project")
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    if a.oracle and "oracle" not in models:
        models.append("oracle")
    modes = [m.strip() for m in a.modes.split(",") if m.strip()]
    root = Path(tempfile.mkdtemp(prefix="myai_eval_proj_"))
    # Project mode reads settings from the (isolated) data dir: store the eval's sampling settings there.
    config.save_settings({"generation": {"temperature": a.temperature, "seed": a.seed, "max_tokens": a.max_tokens,
                                         "thinking": False}})
    meta = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "temperature": a.temperature, "seed": a.seed, "approve": a.approve,
            "models": models, "modes": modes, "skipped": {}, "ollama_ps": {}, "data_dir": str(config.DATA_DIR), "temp_root": str(root)}
    rows = []
    for model in models:
        backend = None
        if model != "oracle":
            settings = common.settings_for(model, a.prompt_mode, a.temperature, a.seed, a.max_tokens, False)
            backend, st = common.make_backend(settings)
            if not st.get("ok"):
                print(f"[skip] {model}: {st.get('error')}", file=sys.stderr)
                meta["skipped"][model] = st.get("error")
                continue
        else:
            settings = common.settings_for("mock", a.prompt_mode, a.temperature, a.seed, a.max_tokens, False)
        for mode in modes:
            if model == "oracle" and mode != "direct":
                continue
            for task in tasks:
                print(f"[{model} / {mode}] {task['id']} ...", flush=True)
                if mode == "direct":
                    r = run_direct(task, model, backend, settings, root, a.max_tokens, a.seed)
                else:
                    r = run_project(task, model, settings, root, a.task_timeout, a.approve)
                r.update({"model": model, "task_id": task["id"], "kind": task["kind"]})
                rows.append(r)
                if model not in meta["ollama_ps"] and model not in ("mock", "oracle"):
                    meta["ollama_ps"][model] = ollama_ps()
                print(f"    completed={r['completed']} visible={r.get('visible_pass')} hidden={r.get('hidden_pass')} "
                      f"wall={r.get('latency_s')}s status={r.get('status')} verdict={r.get('verdict')}"
                      + (f" ERROR {r['error']}" if r.get("error") else ""), flush=True)
        if backend:
            backend.close()
    common.write_jsonl(out / "results.jsonl", rows)
    (out / "summary.md").write_text(summarize(rows, meta), encoding="utf-8")
    agg = {}
    for r in rows:
        k = f"{r['model']}|{r['mode']}"
        g = agg.setdefault(k, {"model": r["model"], "mode": r["mode"], "n": 0, "completed": 0, "latency": [], "vram": []})
        g["n"] += 1
        g["completed"] += bool(r["completed"])
        g["latency"].append(r.get("latency_s"))
        g["vram"].append(r.get("vram_peak_mb"))
    for g in agg.values():
        g["latency_avg"] = common.mean(g.pop("latency"))
        v = [x for x in g.pop("vram") if x]
        g["vram_peak_mb"] = max(v) if v else None
    (out / "summary.json").write_text(json.dumps({"meta": meta, "aggregate": agg}, indent=2, ensure_ascii=False), encoding="utf-8")
    if not a.keep:
        shutil.rmtree(root, ignore_errors=True)
    print(f"\nWrote {out / 'summary.md'}")
    return {"meta": meta, "aggregate": agg, "out": str(out)}


if __name__ == "__main__":
    main()
