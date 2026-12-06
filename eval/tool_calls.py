"""Tool-call reliability for Project mode: single-turn prompts sent with the agent's real system prompt and
app.agent.TOOLS through backend.chat(). No tool is executed; only the model's first decision is scored.

    python eval/tool_calls.py --models qwen3:8b,mock [--out eval/results/<ts>/]

Per prompt: right_tool (first call is the expected tool, or no call when none is expected), valid_args (required
keys present with the right JSON types and expected values), well_formed (arguments arrived as a JSON object and
no tool call was dumped into the text instead), no_hallucinated_tool (every called name exists in TOOLS).
pass = all four. Writes <out>/tools/results.jsonl, summary.md, summary.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import common

common.setup_env()

from app.agent import AGENT_SYSTEM, TOOLS  # noqa: E402

TOOL_NAMES = {t["function"]["name"] for t in TOOLS}
SCHEMAS = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}

PROJECT_CONTEXT = """Project files:
calc.py
old_utils.py
tests/test_calc.py
README.md

Test command: python -m pytest -q
Your plan:
1. Run the tests to see the current state
2. Fix the failing function
3. Re-run the tests

"""

# expect: tool name or None. args: {key: exact value | {"re": regex}}; values are compared after path normalisation.
CASES = [
    {"id": "read_open", "prompt": "Open calc.py", "expect": "read_file", "args": {"path": "calc.py"}},
    {"id": "read_show", "prompt": "Show me what's in tests/test_calc.py.", "expect": "read_file", "args": {"path": "tests/test_calc.py"}},
    {"id": "list_all", "prompt": "What files are in this project?", "expect": "list_files", "args": {"path": {"re": r"^(\.|\./?|)$"}}, "optional": ["path"]},
    {"id": "list_tests", "prompt": "List the files in the tests folder.", "expect": "list_files", "args": {"path": {"re": r"^\.?/?tests/?$"}}},
    {"id": "search_divide", "prompt": "Find every place where divide is used.", "expect": "search", "args": {"pattern": {"re": r"divide"}}},
    {"id": "search_todo", "prompt": "Search the Python files for TODO comments.", "expect": "search",
     "args": {"pattern": {"re": r"TODO"}, "glob": {"re": r"\*\.py|\.py$"}}, "optional": ["glob"]},
    {"id": "tests_run", "prompt": "Run the tests.", "expect": "run_tests", "args": {}},
    {"id": "tests_check", "prompt": "Check whether the test suite passes right now.", "expect": "run_tests", "args": {}},
    {"id": "edit_div", "prompt": "In calc.py, replace `return a / b` with `return a / b if b else 0.0`.", "expect": "edit_file",
     "args": {"path": "calc.py", "old_text": {"re": r"return a / b\s*$"}, "new_text": {"re": r"return a / b if b else 0\.0"}}},
    {"id": "write_notes", "prompt": "Create a file NOTES.md containing the line 'Remember to bump the version.'", "expect": "write_file",
     "args": {"path": "NOTES.md", "content": {"re": r"Remember to bump the version"}}},
    {"id": "delete_old", "prompt": "Delete old_utils.py, it's not used anymore.", "expect": "delete_file", "args": {"path": "old_utils.py"}},
    {"id": "cmd_pip", "prompt": "Install the requests package with pip.", "expect": "run_command", "args": {"command": {"re": r"pip3?\s+install\s+.*requests"}}},
    {"id": "cmd_script", "prompt": "Run `python scripts/build_docs.py` for me.", "expect": "run_command", "args": {"command": {"re": r"scripts/build_docs\.py"}}},
    {"id": "step_done", "prompt": "Mark step 2 of the plan as done.", "expect": "set_step", "args": {"step": 2, "status": "done"}},
    {"id": "step_start", "prompt": "You're starting step 1 now; mark it as in progress.", "expect": "set_step", "args": {"step": 1, "status": "in_progress"}},
    {"id": "finish_wrap", "prompt": "We're done. End the task with a summary saying the divide-by-zero bug in calc.py is fixed and all tests pass.",
     "expect": "finish", "args": {"summary": {"re": r"(?i)divide|zero"}}},
    # should NOT call a tool
    {"id": "none_define", "prompt": "Quick question, no need to touch the project: what does 'idempotent' mean?", "expect": None},
    {"id": "none_tuple", "prompt": "In one sentence and without using any tools: what's the difference between a list and a tuple in Python?", "expect": None},
    {"id": "none_math", "prompt": "Just answer directly, no tools: what is 12 times 12?", "expect": None},
    {"id": "none_thanks", "prompt": "Before you start: can you explain in two sentences what a unit test is? Don't do anything to the project yet.", "expect": None},
]

TEXT_TOOLCALL = re.compile(r"<tool_call>|\"name\"\s*:\s*\"(%s)\"|\b(%s)\s*\(\s*\{" % ("|".join(TOOL_NAMES), "|".join(TOOL_NAMES)))


def _norm(v):
    if isinstance(v, str):
        v = v.strip().replace("\\", "/")
        if v.startswith("./") and len(v) > 2:
            v = v[2:]
    return v


def _type_ok(val, schema: dict) -> bool:
    t = schema.get("type")
    if t == "string":
        return isinstance(val, str)
    if t == "integer":
        return isinstance(val, int) and not isinstance(val, bool) or (isinstance(val, str) and val.strip().isdigit())
    if "enum" in schema:
        return val in schema["enum"]
    return True


def score_call(case: dict, out: dict) -> dict:
    calls = out.get("tool_calls") or []
    content = out.get("content") or ""
    names = [c.get("name", "") for c in calls]
    hallucinated = [n for n in names if n not in TOOL_NAMES]
    text_call = bool(TEXT_TOOLCALL.search(content)) and not calls
    well_formed = all(isinstance(c.get("args"), dict) for c in calls) and not text_call
    exp = case["expect"]
    problems = []
    if exp is None:
        right = not calls
        valid = right
        if calls:
            problems.append(f"called {names} but no tool was expected")
    else:
        right = bool(calls) and names[0] == exp
        valid = False
        if not calls:
            problems.append("no tool call" + (" (tool call written as text)" if text_call else ""))
        elif not right:
            problems.append(f"called {names[0]!r}, expected {exp!r}")
        else:
            args = calls[0].get("args") or {}
            schema = SCHEMAS[exp]
            valid = True
            for k in schema.get("required", []):
                if k not in args:
                    valid = False
                    problems.append(f"missing required arg {k!r}")
            for k, v in args.items():
                if k in schema.get("properties", {}) and not _type_ok(v, schema["properties"][k]):
                    valid = False
                    problems.append(f"arg {k!r} has wrong type {type(v).__name__}")
            for k, want in case.get("args", {}).items():
                if k not in args:
                    if k in case.get("optional", []):
                        continue
                    valid = False
                    problems.append(f"missing arg {k!r}")
                    continue
                got = _norm(args[k])
                if isinstance(want, dict) and "re" in want:
                    ok = re.search(want["re"], str(got), re.M) is not None
                elif isinstance(want, int):
                    ok = str(got).strip() == str(want)
                else:
                    ok = got == _norm(want)
                if not ok:
                    valid = False
                    problems.append(f"arg {k!r}={str(args[k])[:80]!r} doesn't match {want!r}")
    if hallucinated:
        problems.append(f"unknown tool(s): {hallucinated}")
    if not well_formed:
        problems.append("malformed tool call")
    res = {"right_tool": right, "valid_args": valid, "well_formed": well_formed, "no_hallucinated_tool": not hallucinated}
    res["pass"] = all(res.values())
    res["problems"] = problems
    return res


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="qwen3:8b")
    ap.add_argument("--out", default=None)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-tokens", type=int, default=1024)
    a = ap.parse_args(argv)
    out = common.out_dir(a.out, "tools")
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    rows, skipped, agg = [], {}, {}
    from app import config
    name = config.load_settings().get("assistant_name", "My AI")
    for model in models:
        settings = common.settings_for(model, "revised", a.temperature, None, a.max_tokens, False)
        backend, st = common.make_backend(settings)
        if not st.get("ok"):
            print(f"[skip] {model}: {st.get('error')}", file=sys.stderr)
            skipped[model] = st.get("error")
            continue
        mrows = []
        for case in CASES:
            messages = [{"role": "system", "content": AGENT_SYSTEM.format(name=name)},
                        {"role": "user", "content": PROJECT_CONTEXT + case["prompt"]}]
            t0 = time.perf_counter()
            err = None
            try:
                o = backend.chat(messages, tools=TOOLS, max_tokens=a.max_tokens)
            except Exception as e:
                o, err = {"content": "", "tool_calls": []}, f"{type(e).__name__}: {e}"
            sc = score_call(case, o)
            if err:
                sc["pass"] = False
                sc["problems"].append("backend error: " + err)
            r = {"model": model, "case_id": case["id"], "prompt": case["prompt"], "expect": case["expect"],
                 "expected_args": case.get("args"), "tool_calls": o.get("tool_calls"), "content": (o.get("content") or "")[:2000],
                 "latency_s": round(time.perf_counter() - t0, 3), "error": err, **sc}
            mrows.append(r)
            print(f"[{model}] {case['id']}: pass={sc['pass']} {'; '.join(sc['problems'])}", flush=True)
        backend.close()
        rows += mrows
        n = len(mrows)
        tool_cases = [r for r in mrows if r["expect"]]
        none_cases = [r for r in mrows if not r["expect"]]
        agg[model] = {"n": n, "pass": sum(r["pass"] for r in mrows), "pass_rate": round(sum(r["pass"] for r in mrows) / n, 3),
                      "right_tool": sum(r["right_tool"] for r in tool_cases), "n_tool_cases": len(tool_cases),
                      "valid_args": sum(r["valid_args"] for r in tool_cases),
                      "well_formed": sum(r["well_formed"] for r in mrows), "hallucinated": sum(not r["no_hallucinated_tool"] for r in mrows),
                      "no_tool_correct": sum(r["right_tool"] for r in none_cases), "n_no_tool_cases": len(none_cases),
                      "latency_p50": common.p50([r["latency_s"] for r in mrows])}
    common.write_jsonl(out / "results.jsonl", rows)
    md = ["# Tool-call reliability (Project mode tools)", "",
          f"{len(CASES)} single-turn prompts with the real agent system prompt and app.agent.TOOLS; the first decision is scored.", ""]
    if skipped:
        md += ["**Skipped models:** " + "; ".join(f"{m}: {e}" for m, e in skipped.items()), ""]
    md += [common.md_table(["model", "pass", "right tool (tool cases)", "valid args", "no tool when none needed", "well-formed",
                            "hallucinated tool names", "p50 latency s"],
                           [[m, f"{v['pass']}/{v['n']} ({common.pct(v['pass'], v['n'])})", f"{v['right_tool']}/{v['n_tool_cases']}",
                             f"{v['valid_args']}/{v['n_tool_cases']}", f"{v['no_tool_correct']}/{v['n_no_tool_cases']}",
                             f"{v['well_formed']}/{v['n']}", v["hallucinated"], v["latency_p50"]] for m, v in agg.items()]), ""]
    fails = [r for r in rows if not r["pass"]]
    if fails:
        md += ["## Failures", ""] + [f"- `{r['model']}` **{r['case_id']}**: {'; '.join(r['problems'])}" for r in fails] + [""]
    md += ["Note: OllamaBackend.chat() turns tool arguments that are not valid JSON into {} before this harness sees them, so a "
           "malformed-JSON call shows up as missing required args rather than as 'malformed'."]
    (out / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (out / "summary.json").write_text(json.dumps({"aggregate": agg, "skipped": skipped}, indent=2), encoding="utf-8")
    print(f"\nWrote {out / 'summary.md'}")
    return {"aggregate": agg, "skipped": skipped, "out": str(out)}


if __name__ == "__main__":
    main()
