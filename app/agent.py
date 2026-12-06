"""Project mode: plan -> work in a temporary copy of the user's folder -> test -> verify -> bounded repair.

Safety model
- The user's folder is never modified while the task runs. It is copied to data/workspaces/<task>/ and every
  file tool and command runs inside that copy. All paths are resolved and must stay inside the copy.
- Commands: the test command the user typed is pre-approved. Any other command, and any file deletion,
  pauses the task until the user approves or denies it in the UI.
- Changes reach the real folder only when the user clicks "Apply" and confirms; files that changed in the real
  folder since the copy was made are refused rather than overwritten.
- Progress is saved after every step to data/tasks/<task>.json, so a task can be resumed after a restart.
Note: command isolation is a working-directory boundary plus approvals, not an OS sandbox.
"""
from __future__ import annotations

import difflib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import config, llm
from .redact import redact, redact_obj

IGNORE_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", "dist", "build", ".idea", ".vscode", ".tox"}
MAX_COPY_BYTES = 300 * 1024 * 1024
MAX_FILE_READ = 60_000
MAX_OUTPUT = 8_000
TASKS_DIR = config.DATA_DIR / "tasks"
WORK_DIR = config.DATA_DIR / "workspaces"

AGENT_SYSTEM = """You are {name} in Project mode: a careful software engineer working on the user's project through tools.
You work inside a temporary copy of the user's folder; nothing you do touches the real folder until the user applies it.

Rules:
- Follow the plan, but adapt if the code shows the plan was wrong.
- Read the relevant files before editing. Prefer small, targeted edits (edit_file) over rewriting whole files.
- After making changes, run the tests with run_tests and read the actual output. Never claim tests pass unless you saw them pass.
- Never invent file contents, test results, or actions you did not perform.
- Don't ask the user questions for ordinary choices; make a reasonable assumption and state it in your final summary.
- Before each important action (after a failing test, before an edit, when changing approach), write ONE short sentence explaining the decision with evidence from the project, e.g. "The test fails on empty input, so I'm checking the parser." Then call the tool.
- Use set_step to mark plan steps in_progress / done / skipped as you actually complete them.
- When the work is done (or you are blocked), call finish with: what you changed, what you verified and how, and anything uncertain.
- Keep messages short. Do not paste whole files into your replies."""

PLAN_PROMPT = """Task from the user:
{instruction}

Project files (in the temporary workspace):
{tree}

Test command: {test_cmd}

Write a short numbered plan (3-7 steps) for completing this task, including how you'll verify it. Plan only; don't write code yet. If something is ambiguous, state the assumption you'll make in one line."""

VERIFY_PROMPT = """You are verifying a finished coding task. Check every claim against the evidence below. Do not trust the worker's summary; trust only the diff and the real test output.

Task: {instruction}

Worker's claimed summary:
{claim}

Actual diff of all changes:
{diff}

Actual test run (exit code {exit_code}):
{test_output}

Reply in this exact Markdown format, short bullets only:
### What changed
- ...
### What passed
- ...
### Uncertain or unverified
- ... (include any claim in the summary that the diff or test output does not support)
### Verdict
One of: VERIFIED, PARTIAL, FAILED - followed by one sentence."""

TOOLS = [
    {"type": "function", "function": {"name": "list_files", "description": "List files in the project (or a subfolder).",
     "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "Relative folder, default '.'"}}}}},
    {"type": "function", "function": {"name": "read_file", "description": "Read a text file with line numbers.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "search", "description": "Search file contents for a regex or plain text. Returns path:line: text.",
     "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}, "glob": {"type": "string", "description": "Optional file glob, e.g. *.py"}}, "required": ["pattern"]}}},
    {"type": "function", "function": {"name": "edit_file", "description": "Replace an exact snippet in a file. old_text must appear exactly once.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}}, "required": ["path", "old_text", "new_text"]}}},
    {"type": "function", "function": {"name": "write_file", "description": "Create a new file or fully replace a file's content.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "delete_file", "description": "Delete a file (requires user approval).",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "run_tests", "description": "Run the project's test command and return the real output.",
     "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "run_command", "description": "Run another shell command in the workspace (requires user approval).",
     "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "set_step", "description": "Update the status of a plan step (1-based).",
     "parameters": {"type": "object", "properties": {"step": {"type": "integer"}, "status": {"type": "string", "enum": ["in_progress", "done", "skipped"]}}, "required": ["step", "status"]}}},
    {"type": "function", "function": {"name": "finish", "description": "End the task with a summary of changes, verification, and uncertainties.",
     "parameters": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}}},
]
NEEDS_APPROVAL = {"delete_file", "run_command"}


class ScopeError(ValueError):
    pass


def _hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _walk(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and not d.endswith(".egg-info"))
        for f in sorted(filenames):
            p = Path(dirpath) / f
            if p.is_symlink():
                continue
            yield p


def _is_text(p: Path) -> bool:
    try:
        chunk = p.read_bytes()[:4096]
    except OSError:
        return False
    return b"\x00" not in chunk


class Task:
    def __init__(self, data: dict):
        self.d = data
        self.lock = threading.Lock()

    # persistence
    @property
    def id(self):
        return self.d["id"]

    @property
    def path(self) -> Path:
        return TASKS_DIR / f"{self.id}.json"

    def save(self):
        with self.lock:
            self.d["updated"] = time.time()
            data = json.dumps(self.d, ensure_ascii=False)
        tmp = self.path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(data, encoding="utf-8")
        os.replace(tmp, self.path)

    def log(self, kind: str, save: bool = True, **kw) -> dict:
        with self.lock:
            seq = self.d.get("seq", 0) + 1
            self.d["seq"] = seq
            ev = redact_obj({"seq": seq, "t": time.time(), "kind": kind, **kw})
            self.d["steps"].append(ev)
        if save:
            self.save()
        return ev

    def set_status(self, status: str):
        if self.d.get("status") != status:
            self.d["status"] = status
            self.log("status", status=status, stage=self.d.get("stage"))

    def events_after(self, seq: int) -> list[dict]:
        with self.lock:
            return [e for e in self.d["steps"] if e["seq"] > seq]

    @property
    def ws(self) -> Path:
        return Path(self.d["workspace"])

    @property
    def src(self) -> Path:
        return Path(self.d["folder"])

    # scoping
    def resolve(self, rel: str) -> Path:
        rel = (rel or ".").replace("\\", "/")
        if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
            raise ScopeError("Use paths relative to the project folder.")
        p = (self.ws / rel).resolve()
        root = self.ws.resolve()
        if p != root and root not in p.parents:
            raise ScopeError("Path is outside the project folder.")
        return p


STAGES = ["plan", "execute", "verify", "done"]


def parse_plan(text: str) -> list[dict]:
    steps = []
    for line in text.splitlines():
        m = re.match(r"^\s*(?:\*\*)?(\d+)[.)]\s*(?:\*\*)?\s*(.+)", line)
        if m:
            steps.append({"n": len(steps) + 1, "text": m.group(2).strip().strip("*"), "status": "pending"})
    return steps[:12]


class AgentManager:
    def __init__(self, engine):
        self.engine = engine  # server.Engine (shared backend + generation lock)
        TASKS_DIR.mkdir(parents=True, exist_ok=True)
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        self.tasks: dict[str, Task] = {}
        self.threads: dict[str, threading.Thread] = {}
        self.cancels: dict[str, threading.Event] = {}
        self.procs: dict[str, subprocess.Popen] = {}
        for f in TASKS_DIR.glob("*.json"):
            try:
                t = Task(json.loads(f.read_text(encoding="utf-8")))
                if t.d["status"] in ("running", "planning", "verifying"):
                    t.d["status"] = "paused"  # app restarted mid-task; the user can resume
                    t.log("status", status="paused", stage=t.d.get("stage"), note="App restarted; press Resume to continue.")
                self.tasks[t.id] = t
            except Exception:
                pass

    # ------------------------------------------------------------ lifecycle
    def create(self, folder: str, instruction: str, test_cmd: str, settings: dict, title: str | None = None) -> Task:
        src = Path(folder).expanduser().resolve()
        if not src.is_dir():
            raise ValueError(f"Folder not found: {src}")
        if src == Path.home().resolve() or src == Path(src.anchor):
            raise ValueError("Pick a specific project folder, not your home folder or a drive root.")
        if config.ROOT == src or config.ROOT in src.parents or src in config.ROOT.parents:
            raise ValueError("Pick a project folder outside the assistant's own folder.")
        tid = uuid.uuid4().hex[:10]
        ws = WORK_DIR / tid
        total, manifest = 0, {}
        for p in _walk(src):
            total += p.stat().st_size
            if total > MAX_COPY_BYTES:
                shutil.rmtree(ws, ignore_errors=True)
                raise ValueError("Folder is larger than 300 MB (excluding .git, node_modules, venvs).")
            rel = p.relative_to(src).as_posix()
            dest = ws / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
            manifest[rel] = _hash(p)
        ws.mkdir(parents=True, exist_ok=True)
        now = time.time()
        t = Task({"id": tid, "title": (title or instruction.strip().splitlines()[0])[:80], "folder": str(src),
                  "workspace": str(ws), "instruction": instruction.strip(), "test_cmd": test_cmd.strip(),
                  "model": settings["model"], "status": "queued", "stage": "plan", "plan": "", "plan_steps": [],
                  "steps": [], "seq": 0, "messages": [], "chat": [{"role": "user", "content": instruction.strip(), "t": now}],
                  "manifest": manifest, "pending": None, "repairs": 0, "report": None, "applied": False,
                  "created": now, "updated": now,
                  "metrics": {"llm_calls": 0, "llm_seconds": 0.0, "tool_calls": 0, "started": now}})
        t.log("task", text="Task created", folder=str(src), files=len(manifest), test_cmd=t.d["test_cmd"])
        self.tasks[tid] = t
        self.start(tid)
        return t

    def is_running(self, tid: str) -> bool:
        th = self.threads.get(tid)
        return bool(th and th.is_alive())

    def start(self, tid: str):
        t = self.tasks[tid]
        if self.is_running(tid):
            return
        if t.d["stage"] == "done":
            return
        cancel = threading.Event()
        self.cancels[tid] = cancel
        th = threading.Thread(target=self._run, args=(t, cancel), daemon=True, name=f"task-{tid}")
        self.threads[tid] = th
        th.start()

    def stop(self, tid: str):
        if tid in self.cancels:
            self.cancels[tid].set()
        self._kill(tid)
        t = self.tasks.get(tid)
        if t and not self.is_running(tid) and t.d["status"] in ("awaiting_approval", "paused", "queued"):
            t.set_status("stopped")

    def _kill(self, tid: str):
        p = self.procs.get(tid)
        if p and p.poll() is None:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
                else:
                    os.killpg(os.getpgid(p.pid), 9)
            except Exception:
                p.kill()

    def approve(self, tid: str, approved: bool):
        t = self.tasks[tid]
        if not t.d.get("pending"):
            raise ValueError("Nothing is waiting for approval.")
        t.d["pending"]["decision"] = "approved" if approved else "denied"
        t.log("decision_user", name=t.d["pending"]["name"], approved=approved)
        self.start(tid)

    def resume(self, tid: str):
        t = self.tasks[tid]
        if t.d["stage"] == "done":
            raise ValueError("This task is finished. Send a follow-up instruction to continue it.")
        t.log("info", text="Resumed.")
        self.start(tid)

    def follow_up(self, tid: str, text: str):
        t = self.tasks[tid]
        if self.is_running(tid):
            raise ValueError("The task is still running. Stop it first or wait.")
        t.d["chat"].append({"role": "user", "content": text, "t": time.time()})
        t.d["messages"].append({"role": "user", "content": f"Follow-up instruction from the user: {text}\nDo it with the tools, re-run the tests, then call finish."})
        t.d["stage"], t.d["repairs"], t.d["pending"], t.d["stage_steps"] = "execute", 0, None, 0
        t.log("user", text=text)
        self.start(tid)

    def delete(self, tid: str):
        self.stop(tid)
        t = self.tasks.pop(tid, None)
        if t:
            shutil.rmtree(t.ws, ignore_errors=True)
            t.path.unlink(missing_ok=True)

    def summary(self, t: Task) -> dict:
        return {k: t.d.get(k) for k in ("id", "title", "folder", "status", "stage", "created", "updated", "model", "applied")} | {"running": self.is_running(t.id)}

    def snapshot(self, t: Task) -> dict:
        d = {k: v for k, v in t.d.items() if k not in ("messages", "manifest", "steps")}
        d["running"] = self.is_running(t.id)
        d["stages"] = STAGES
        return d

    # ------------------------------------------------------------ main loop
    def _llm(self, t: Task, messages, tools=None, cancel=None, max_tokens=2048):
        settings = config.load_settings()
        settings["model"] = t.d["model"]
        t0 = time.perf_counter()
        with self.engine.lock:
            if cancel is not None and cancel.is_set():
                raise llm.Cancelled()
            backend = self.engine.get(settings)
            if not hasattr(backend, "chat"):
                raise llm.BackendError(f"The '{backend.name}' backend doesn't support Project mode tools. Use an Ollama model.")
            out = backend.chat(messages, tools=tools, max_tokens=max_tokens, cancel=cancel,
                               thinking=settings.get("generation", {}).get("agent_thinking", False))
        dt = time.perf_counter() - t0
        t.d["metrics"]["llm_calls"] += 1
        t.d["metrics"]["llm_seconds"] = round(t.d["metrics"]["llm_seconds"] + dt, 2)
        if cancel is not None and cancel.is_set():
            raise llm.Cancelled()
        return out

    def _stage(self, t: Task, stage: str):
        t.d["stage"] = stage
        t.log("stage", stage=stage)

    def _run(self, t: Task, cancel: threading.Event):
        try:
            name = config.load_settings().get("assistant_name", "My AI")
            if t.d["stage"] == "plan":
                t.set_status("planning")
                tree = self.tree(t)
                out = self._llm(t, [{"role": "system", "content": AGENT_SYSTEM.format(name=name)},
                                    {"role": "user", "content": PLAN_PROMPT.format(instruction=t.d["instruction"], tree=tree,
                                                                                   test_cmd=t.d["test_cmd"] or "(none given)")}], cancel=cancel)
                t.d["plan"] = out["content"].strip()
                t.d["plan_steps"] = parse_plan(t.d["plan"])
                t.log("plan", text=t.d["plan"], steps=t.d["plan_steps"])
                steps_txt = "\n".join(f"{s['n']}. {s['text']}" for s in t.d["plan_steps"]) or t.d["plan"]
                t.d["messages"] = [
                    {"role": "system", "content": AGENT_SYSTEM.format(name=name)},
                    {"role": "user", "content": f"Task: {t.d['instruction']}\n\nProject files:\n{tree}\n\nTest command: {t.d['test_cmd'] or '(none)'}\n\nYour plan:\n{steps_txt}\n\nCarry out the plan now using the tools."}]
                self._stage(t, "execute")
            while t.d["stage"] in ("execute", "repair"):
                if not self._execute(t, cancel, max_steps=25 if t.d["stage"] == "execute" else 12):
                    return  # paused for approval
                self._stage(t, "verify")
            if t.d["stage"] == "verify":
                self._verify(t, cancel)
        except llm.Cancelled:
            self._kill(t.id)
            t.set_status("stopped")
            t.log("info", text="Stopped by user. Active commands were cancelled; the timeline is saved. Press Resume to continue.")
        except Exception as e:
            t.set_status("error")
            t.log("error", text=f"{type(e).__name__}: {e}")

    def _execute(self, t: Task, cancel, max_steps: int) -> bool:
        t.set_status("running")
        steps_this_stage = t.d.setdefault("stage_steps", 0)
        while True:
            if cancel.is_set():
                raise llm.Cancelled()
            pend = t.d.get("pending")
            if pend:
                if "decision" not in pend:
                    t.set_status("awaiting_approval")
                    return False
                if pend["decision"] == "approved":
                    result = self.run_tool(t, pend["name"], pend["args"], cancel, approved=True)
                else:
                    result = "The user denied this action. Choose a different approach or finish and explain."
                t.d["messages"].append({"role": "tool", "tool_name": pend["name"], "content": result})
                t.d["pending"] = None
                t.save()
            if steps_this_stage >= max_steps:
                t.log("info", text=f"Step limit ({max_steps}) reached; moving to verification.")
                t.d["claim"] = t.d.get("claim") or "(The worker hit the step limit without a summary.)"
                t.d["stage_steps"] = 0
                return True
            out = self._llm(t, t.d["messages"], tools=TOOLS, cancel=cancel)
            steps_this_stage += 1
            t.d["stage_steps"] = steps_this_stage
            msg = {"role": "assistant", "content": out["content"] or ""}
            if out["tool_calls"]:
                msg["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["args"]}} for c in out["tool_calls"]]
            t.d["messages"].append(msg)
            text = (out["content"] or "").strip()
            if text and out["tool_calls"]:
                t.log("decision", text=text[:600])
            if not out["tool_calls"]:
                t.d["claim"] = text or "(no summary)"
                t.log("finish", text=t.d["claim"], implicit=True)
                t.d["stage_steps"] = 0
                return True
            for call in out["tool_calls"]:
                name, args = call["name"], call["args"] or {}
                if not isinstance(args, dict):
                    args = {}
                t.d["metrics"]["tool_calls"] += 1
                if name == "finish":
                    t.d["claim"] = str(args.get("summary", "")).strip() or "(no summary)"
                    t.log("finish", text=t.d["claim"])
                    t.d["stage_steps"] = 0
                    return True
                if name in NEEDS_APPROVAL:
                    t.d["pending"] = {"name": name, "args": args}
                    t.log("approval", name=name, args=args,
                          text=f"Wants to {'run: ' + str(args.get('command')) if name == 'run_command' else 'delete ' + str(args.get('path'))}")
                    t.set_status("awaiting_approval")
                    return False  # later calls in this batch are dropped; the model re-plans after the decision
                result = self.run_tool(t, name, args, cancel)
                t.d["messages"].append({"role": "tool", "tool_name": name, "content": result})
                t.save()
                if cancel.is_set():
                    raise llm.Cancelled()

    def _verify(self, t: Task, cancel):
        t.set_status("verifying")
        diff = self.diff(t)
        if t.d["test_cmd"]:
            code, test_out = self.run_shell(t, t.d["test_cmd"], cancel, label="verification")
        else:
            code, test_out = None, "(no test command was given)"
        if cancel.is_set():
            raise llm.Cancelled()
        tests_ok = (code == 0) if code is not None else None
        if tests_ok is False and t.d["repairs"] < 2:
            t.d["repairs"] += 1
            t.log("decision", text=f"Verification: tests failed (exit {code}). Starting repair attempt {t.d['repairs']} of 2.", source="system")
            t.d["messages"].append({"role": "user", "content":
                f"Verification ran the tests and they FAILED (exit code {code}). Real output:\n```\n{test_out[-4000:]}\n```\nFix the cause, re-run the tests, then call finish."})
            self._stage(t, "repair")
            t.d["stage_steps"] = 0
            self._run(t, cancel)
            return
        t.log("info", text="Asking the model to check the summary against the diff and the real test output.")
        out = self._llm(t, [{"role": "user", "content": VERIFY_PROMPT.format(
            instruction=t.d["instruction"], claim=t.d.get("claim", ""), diff=diff[:12000] or "(no changes)",
            exit_code=code, test_output=redact(test_out[-5000:]))}], cancel=cancel)
        files = self.changed_files(t)
        review = out["content"].strip()
        verdict = (re.search(r"\b(VERIFIED|PARTIAL|FAILED)\b", review.split("### Verdict")[-1]) or [None])[0] if review else None
        t.d["report"] = redact_obj({"changed_files": files, "tests_exit_code": code, "tests_passed": tests_ok,
                         "test_tail": test_out[-3000:], "model_review": review, "verdict": verdict,
                         "claim": t.d.get("claim", ""), "repairs": t.d["repairs"],
                         "elapsed_s": round(time.time() - t.d["metrics"]["started"], 1),
                         "llm_seconds": t.d["metrics"]["llm_seconds"], "llm_calls": t.d["metrics"]["llm_calls"]})
        for s in t.d.get("plan_steps", []):
            if s["status"] in ("pending", "in_progress") and tests_ok:
                s["status"] = "done*"   # closed by verification, not reported by the model
        t.d["chat"].append({"role": "assistant", "content": review or t.d.get("claim", ""), "t": time.time(), "report": True})
        t.log("report", **t.d["report"])
        self._stage(t, "done")
        t.set_status("done" if tests_ok is not False else "failed")

    # ------------------------------------------------------------ tools
    def run_tool(self, t: Task, name: str, args: dict, cancel=None, approved: bool = False) -> str:
        """Execute a tool and record a categorised event for the Live Workspace."""
        ev = {"name": name, "args": args}
        try:
            if name == "list_files":
                base = t.resolve(args.get("path", "."))
                files = [p.relative_to(t.ws).as_posix() for p in _walk(base)]
                res = "\n".join(files[:400]) + (f"\n... ({len(files)-400} more)" if len(files) > 400 else "") or "(empty)"
                t.log("list", path=args.get("path", "."), count=len(files), detail=res[:4000])
                return res
            if name == "read_file":
                p = t.resolve(args["path"])
                if not p.is_file():
                    res = f"Error: {args['path']} does not exist."
                    t.log("read", path=args["path"], error=res)
                    return res
                if not _is_text(p):
                    return "Error: binary file."
                text = p.read_text(encoding="utf-8", errors="replace")
                lines = text.splitlines()
                body = "\n".join(f"{i+1:4d}| {l}" for i, l in enumerate(lines))
                t.log("read", path=p.relative_to(t.ws).as_posix(), lines=len(lines), detail=body[:6000])
                return body[:MAX_FILE_READ] + ("\n... (truncated)" if len(body) > MAX_FILE_READ else "")
            if name == "search":
                pat = args["pattern"]
                try:
                    rx = re.compile(pat)
                except re.error:
                    rx = re.compile(re.escape(pat))
                hits = []
                for p in _walk(t.ws):
                    rel = p.relative_to(t.ws).as_posix()
                    if args.get("glob") and not fnmatch.fnmatch(p.name, args["glob"]) and not fnmatch.fnmatch(rel, args["glob"]):
                        continue
                    if not _is_text(p):
                        continue
                    for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        if rx.search(line):
                            hits.append(f"{rel}:{n}: {line.strip()[:200]}")
                    if len(hits) >= 100:
                        break
                res = "\n".join(hits[:100]) or "No matches."
                t.log("search", pattern=pat, glob=args.get("glob"), count=len(hits), detail=res[:4000])
                return res
            if name in ("edit_file", "write_file"):
                p = t.resolve(args["path"])
                rel = p.relative_to(t.ws).as_posix()
                if name == "edit_file":
                    if not p.is_file():
                        res = f"Error: {args['path']} does not exist. Use write_file to create it."
                        t.log("edit", path=rel, error=res)
                        return res
                    text = p.read_text(encoding="utf-8")
                    old, new = args.get("old_text", ""), args.get("new_text", "")
                    n = text.count(old) if old else 0
                    if n != 1:
                        res = f"Error: old_text appears {n} times in {args['path']}; it must appear exactly once. Read the file and use a longer, exact snippet."
                        t.log("edit", path=rel, error=res)
                        return res
                    before = text
                    p.write_text(text.replace(old, new, 1), encoding="utf-8", newline="")
                else:
                    before = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(args.get("content", ""), encoding="utf-8", newline="")
                after = p.read_text(encoding="utf-8", errors="replace")
                step_diff = "".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True), f"a/{rel}", f"b/{rel}"))
                added = sum(1 for l in step_diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
                removed = sum(1 for l in step_diff.splitlines() if l.startswith("-") and not l.startswith("---"))
                t.log("edit", path=rel, op=name, added=added, removed=removed, diff=step_diff[:20000])
                return f"{'Edited' if name == 'edit_file' else 'Wrote'} {rel} (+{added} -{removed}).\n{step_diff[:3000]}"
            if name == "delete_file":
                if not approved:
                    return "Error: needs approval."
                p = t.resolve(args["path"])
                if p.is_file():
                    rel = p.relative_to(t.ws).as_posix()
                    before = p.read_text(encoding="utf-8", errors="replace") if _is_text(p) else ""
                    p.unlink()
                    t.log("edit", path=rel, op="delete", added=0, removed=len(before.splitlines()),
                          diff="".join(difflib.unified_diff(before.splitlines(keepends=True), [], f"a/{rel}", "/dev/null"))[:20000])
                    return f"Deleted {rel}."
                return f"Error: {args['path']} is not a file."
            if name == "run_tests":
                if not t.d["test_cmd"]:
                    return "No test command was configured for this task."
                code, out = self.run_shell(t, t.d["test_cmd"], cancel, label="tests")
                return f"exit code {code}\n{out[-MAX_OUTPUT:]}"
            if name == "run_command":
                if not approved:
                    return "Error: needs approval."
                code, out = self.run_shell(t, str(args["command"]), cancel, label="command")
                return f"exit code {code}\n{out[-MAX_OUTPUT:]}"
            if name == "set_step":
                n, status = int(args.get("step", 0)), str(args.get("status", ""))
                for s in t.d.get("plan_steps", []):
                    if s["n"] == n and status in ("in_progress", "done", "skipped"):
                        s["status"] = status
                        t.log("step", step=n, status=status, text=s["text"])
                        return f"Step {n} marked {status}."
                return f"Error: no plan step {n}."
            res = f"Error: unknown tool {name}."
        except ScopeError as e:
            res = f"Error: {e}"
        except KeyError as e:
            res = f"Error: missing argument {e}."
        except Exception as e:
            res = f"Error: {type(e).__name__}: {e}"
        t.log("tool", **ev, error=res)
        return res

    def run_shell(self, t: Task, cmd: str, cancel: threading.Event | None = None, timeout: int = 300, label: str = "command") -> tuple[int, str]:
        """Run a command in the workspace, streaming redacted output into the timeline. Stop kills the process tree."""
        env = {k: v for k, v in os.environ.items() if not re.search(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", k)}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        cmd_id = t.d.get("seq", 0) + 1
        t.log("cmd_start", cmd_id=cmd_id, command=cmd, label=label)
        kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        t0 = time.perf_counter()
        p = subprocess.Popen(cmd, shell=True, cwd=t.ws, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, **kw)
        self.procs[t.id] = p
        out_parts: list[str] = []
        buf: list[str] = []
        last_flush = time.perf_counter()
        lock = threading.Lock()

        def reader():
            for raw in iter(p.stdout.readline, b""):
                with lock:
                    buf.append(raw.decode("utf-8", errors="replace"))
            p.stdout.close()

        rt = threading.Thread(target=reader, daemon=True)
        rt.start()
        killed = None

        def flush():
            with lock:
                chunk = "".join(buf)
                buf.clear()
            if chunk:
                out_parts.append(chunk)
                t.log("cmd_output", cmd_id=cmd_id, text=chunk[-MAX_OUTPUT:], save=False)

        while True:
            try:
                p.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancel is not None and cancel.is_set():
                killed = "stopped by user"
                self._kill(t.id)
            elif time.perf_counter() - t0 > timeout:
                killed = f"timed out after {timeout}s"
                self._kill(t.id)
            if time.perf_counter() - last_flush > 0.4:
                flush()
                last_flush = time.perf_counter()
        rt.join(timeout=2)
        if not killed and cancel is not None and cancel.is_set():
            killed = "stopped by user"   # stop() may kill the process before this loop notices
        flush()
        self.procs.pop(t.id, None)
        out = "".join(out_parts)
        code = p.returncode if not killed else -1
        if killed:
            out += f"\n[{killed}]"
        failures = re.findall(r"^(?:FAILED|ERROR) .+$", out, re.M)[:20]
        t.log("cmd_end", cmd_id=cmd_id, command=cmd, label=label, exit_code=code, killed=killed,
              seconds=round(time.perf_counter() - t0, 2), failures=failures)
        return code, redact(out)

    # ------------------------------------------------------------ diffs / apply
    def tree(self, t: Task, limit: int = 200) -> str:
        files = [p.relative_to(t.ws).as_posix() for p in _walk(t.ws)]
        return "\n".join(files[:limit]) + (f"\n... ({len(files)-limit} more files)" if len(files) > limit else "")

    def changed_files(self, t: Task) -> list[dict]:
        out = []
        cur = {p.relative_to(t.ws).as_posix(): p for p in _walk(t.ws)}
        man = t.d["manifest"]
        for rel, p in cur.items():
            if rel not in man:
                out.append({"path": rel, "change": "added"})
            elif _hash(p) != man[rel]:
                out.append({"path": rel, "change": "modified"})
        for rel in man:
            if rel not in cur:
                out.append({"path": rel, "change": "deleted"})
        return sorted(out, key=lambda x: x["path"])

    def file_diff(self, t: Task, rel: str) -> str:
        """Diff of one file: original folder copy (as it was when the task started) vs workspace."""
        t.resolve(rel)
        a_p, b_p = t.src / rel, t.ws / rel
        a = a_p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if a_p.is_file() and rel in t.d["manifest"] else []
        b = b_p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if b_p.is_file() else []
        return redact("".join(difflib.unified_diff(a, b, f"a/{rel}", f"b/{rel}")))

    def diff(self, t: Task) -> str:
        parts = []
        for c in self.changed_files(t):
            p = t.ws / c["path"]
            if c["change"] != "deleted" and not _is_text(p):
                parts.append(f"Binary file {c['path']} {c['change']}\n")
                continue
            parts.append(self.file_diff(t, c["path"]))
        return "\n".join(parts)

    def apply(self, t: Task) -> dict:
        if self.is_running(t.id):
            return {"ok": False, "error": "Stop or finish the task before applying."}
        changes = self.changed_files(t)
        conflicts = []
        for c in changes:
            real = t.src / c["path"]
            now = _hash(real) if real.is_file() else None
            if now != t.d["manifest"].get(c["path"]):
                conflicts.append(c["path"])
        if conflicts:
            return {"ok": False, "conflicts": conflicts,
                    "error": "These files changed in your folder since the task started; nothing was applied."}
        for c in changes:
            real = t.src / c["path"]
            if c["change"] == "deleted":
                real.unlink(missing_ok=True)
            else:
                real.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(t.ws / c["path"], real)
            t.d["manifest"][c["path"]] = _hash(real) if real.is_file() else None
        t.d["manifest"] = {k: v for k, v in t.d["manifest"].items() if v}
        t.d["applied"] = True
        t.log("applied", files=[c["path"] for c in changes])
        return {"ok": True, "applied": changes}
