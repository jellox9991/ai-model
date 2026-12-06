"""Model backends. All stream events and support cancellation.

Events yielded by Backend.stream():
  {"type": "thinking", "text": str}   reasoning tokens (only if thinking is on)
  {"type": "token", "text": str}      answer tokens
  {"type": "done", "stats": {...}}    timing / token counts
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Iterator

import httpx

from . import config


class BackendError(RuntimeError):
    pass


class Cancelled(Exception):
    pass


def _sampling(entry: dict, settings: dict) -> dict:
    s = dict(entry.get("sampling", {}))
    gen = settings.get("generation", {})
    if gen.get("temperature") is not None:
        s["temperature"] = gen["temperature"]
    return s


class ThinkSplitter:
    """Separates <think>...</think> blocks from streamed text (for backends that inline them)."""

    def __init__(self):
        self.buf, self.in_think = "", False

    def feed(self, text: str) -> list[dict]:
        self.buf += text
        out = []
        while True:
            tag = "</think>" if self.in_think else "<think>"
            i = self.buf.find(tag)
            if i == -1:
                # keep a possible partial tag at the end
                keep = 0
                for k in range(1, len(tag)):
                    if self.buf.endswith(tag[:k]):
                        keep = k
                emit, self.buf = (self.buf[:-keep], self.buf[-keep:]) if keep else (self.buf, "")
                if emit:
                    out.append({"type": "thinking" if self.in_think else "token", "text": emit})
                return out
            if i:
                out.append({"type": "thinking" if self.in_think else "token", "text": self.buf[:i]})
            self.buf = self.buf[i + len(tag):]
            self.in_think = not self.in_think

    def flush(self) -> list[dict]:
        out = [{"type": "thinking" if self.in_think else "token", "text": self.buf}] if self.buf else []
        self.buf = ""
        return out


class Backend:
    name = "base"

    def __init__(self, settings: dict, entry: dict):
        self.settings, self.entry = settings, entry

    def status(self) -> dict:
        return {"ok": True}

    def stream(self, messages: list[dict], cancel: threading.Event, **kw) -> Iterator[dict]:
        raise NotImplementedError

    def close(self):
        pass


# ------------------------------------------------------------------ Ollama
class OllamaBackend(Backend):
    name = "ollama"

    def __init__(self, settings, entry):
        super().__init__(settings, entry)
        self.base = settings["ollama"]["base_url"].rstrip("/")
        self.tag = entry.get("ollama_tag") or entry["id"]
        # trust_env=False: never route local traffic through a system proxy
        self.client = httpx.Client(base_url=self.base, timeout=httpx.Timeout(10.0, read=600.0), trust_env=False)

    def status(self) -> dict:
        try:
            r = self.client.get("/api/tags")
            r.raise_for_status()
        except Exception as e:
            return {"ok": False, "error": f"Ollama is not reachable at {self.base}. Start Ollama, then reload. ({type(e).__name__})"}
        names = {m["name"] for m in r.json().get("models", [])}
        if self.tag not in names and f"{self.tag}:latest" not in names:
            return {"ok": False, "error": f"Model '{self.tag}' is not downloaded yet. Run: ollama pull {self.tag}", "installed": sorted(names)}
        info = next((m for m in r.json()["models"] if m["name"] in (self.tag, f"{self.tag}:latest")), {})
        return {"ok": True, "digest": info.get("digest"), "details": info.get("details", {})}

    def stream(self, messages, cancel, max_tokens=None, thinking=None, seed=None, options_override=None):
        gen = self.settings.get("generation", {})
        opts = {"num_ctx": self.entry.get("num_ctx", 8192), "num_predict": max_tokens or gen.get("max_tokens", 2048)}
        opts.update(_sampling(self.entry, self.settings))
        if seed is not None or gen.get("seed") is not None:
            opts["seed"] = seed if seed is not None else gen["seed"]
        if options_override:
            opts.update(options_override)
        body = {"model": self.tag, "messages": messages, "stream": True, "options": opts,
                "keep_alive": self.settings["ollama"].get("keep_alive", "30m")}
        if self.entry.get("supports_thinking"):
            body["think"] = bool(gen.get("thinking") if thinking is None else thinking)
        t0 = time.perf_counter()
        first = None
        splitter = ThinkSplitter()
        try:
            with self.client.stream("POST", "/api/chat", json=body) as r:
                if r.status_code != 200:
                    raise BackendError(f"Ollama error {r.status_code}: {r.read().decode(errors='replace')[:500]}")
                for line in r.iter_lines():
                    if cancel.is_set():
                        raise Cancelled()
                    if not line:
                        continue
                    ev = json.loads(line)
                    if ev.get("error"):
                        raise BackendError(ev["error"])
                    msg = ev.get("message") or {}
                    if msg.get("thinking"):
                        yield {"type": "thinking", "text": msg["thinking"]}
                    if msg.get("content"):
                        if first is None:
                            first = time.perf_counter() - t0
                        yield from splitter.feed(msg["content"])
                    if ev.get("done"):
                        yield from splitter.flush()
                        ns = 1e9
                        yield {"type": "done", "stats": {
                            "backend": "ollama", "model": self.tag,
                            "ttft_s": round(first, 3) if first else None,
                            "total_s": round(time.perf_counter() - t0, 3),
                            "load_s": round(ev.get("load_duration", 0) / ns, 3),
                            "prompt_tokens": ev.get("prompt_eval_count"),
                            "prompt_tps": round(ev["prompt_eval_count"] / (ev["prompt_eval_duration"] / ns), 1) if ev.get("prompt_eval_duration") else None,
                            "completion_tokens": ev.get("eval_count"),
                            "gen_tps": round(ev["eval_count"] / (ev["eval_duration"] / ns), 1) if ev.get("eval_duration") else None,
                            "done_reason": ev.get("done_reason")}}
                        return
        except httpx.ConnectError:
            raise BackendError(f"Ollama is not reachable at {self.base}. Is it running?")

    def chat(self, messages, tools=None, max_tokens=None, thinking=False, cancel=None):
        """One non-streamed turn with optional tool calls. Returns {content, tool_calls:[{name,args}], stats}."""
        gen = self.settings.get("generation", {})
        opts = {"num_ctx": self.entry.get("num_ctx", 8192), "num_predict": max_tokens or gen.get("max_tokens", 2048)}
        opts.update(_sampling(self.entry, self.settings))
        opts["temperature"] = min(opts.get("temperature", 0.7), 0.3)  # steadier tool use
        if gen.get("seed") is not None:
            opts["seed"] = gen["seed"]
        body = {"model": self.tag, "messages": messages, "stream": True, "options": opts,
                "keep_alive": self.settings["ollama"].get("keep_alive", "30m")}
        if tools:
            body["tools"] = tools
        if self.entry.get("supports_thinking"):
            body["think"] = bool(thinking)
        content, calls, stats = "", [], {}
        try:
            with self.client.stream("POST", "/api/chat", json=body) as r:
                if r.status_code != 200:
                    raise BackendError(f"Ollama error {r.status_code}: {r.read().decode(errors='replace')[:500]}")
                for line in r.iter_lines():
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    if not line:
                        continue
                    ev = json.loads(line)
                    if ev.get("error"):
                        raise BackendError(ev["error"])
                    msg = ev.get("message") or {}
                    content += msg.get("content") or ""
                    for c in msg.get("tool_calls") or []:
                        fn = c.get("function", {})
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                calls.append({"name": fn.get("name", ""), "args": {}, "raw_args": args, "invalid_args": True})
                                continue
                        calls.append({"name": fn.get("name", ""), "args": args})
                    if ev.get("done"):
                        stats = {k: ev.get(k) for k in ("eval_count", "eval_duration", "prompt_eval_count", "total_duration")}
        except httpx.ConnectError:
            raise BackendError(f"Ollama is not reachable at {self.base}. Is it running?")
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
        return {"content": content, "tool_calls": calls, "stats": stats}

    def close(self):
        self.client.close()


# ------------------------------------------------------------------ llama.cpp (optional, in-process)
class LlamaCppBackend(Backend):
    name = "llama_cpp"

    def __init__(self, settings, entry):
        super().__init__(settings, entry)
        path = config.model_path(settings, entry)
        if not path or not path.exists():
            raise BackendError(f"GGUF file not found: {path}. Set 'path' for this model in config/models.json.")
        try:
            from llama_cpp import Llama
        except ImportError:
            raise BackendError("llama-cpp-python is not installed (pip install llama-cpp-python).")
        lc = settings.get("llama_cpp", {})
        kw = dict(model_path=str(path), n_ctx=entry.get("n_ctx", 8192), n_gpu_layers=lc.get("n_gpu_layers", -1),
                  flash_attn=lc.get("flash_attn", True), verbose=False)
        if lc.get("n_threads"):
            kw["n_threads"] = lc["n_threads"]
        if lc.get("lora_path"):
            kw["lora_path"] = str((config.ROOT / lc["lora_path"]).resolve())
        self.llm = Llama(**kw)
        self.path = path

    def status(self):
        return {"ok": True, "path": str(self.path)}

    def stream(self, messages, cancel, max_tokens=None, thinking=None, seed=None, options_override=None):
        gen = self.settings.get("generation", {})
        s = _sampling(self.entry, self.settings)
        if options_override:
            s.update(options_override)
        t0 = time.perf_counter()
        first, n = None, 0
        splitter = ThinkSplitter()
        it = self.llm.create_chat_completion(
            messages=messages, stream=True, max_tokens=max_tokens or gen.get("max_tokens", 2048),
            temperature=s.get("temperature", 0.7), top_p=s.get("top_p", 0.9), top_k=s.get("top_k", 40),
            repeat_penalty=s.get("repeat_penalty", 1.0),
            seed=seed if seed is not None else gen.get("seed"))
        for chunk in it:
            if cancel.is_set():
                raise Cancelled()
            delta = chunk["choices"][0].get("delta", {}).get("content")
            if delta:
                n += 1
                if first is None:
                    first = time.perf_counter() - t0
                yield from splitter.feed(delta)
        yield from splitter.flush()
        total = time.perf_counter() - t0
        yield {"type": "done", "stats": {"backend": "llama_cpp", "ttft_s": round(first or 0, 3), "total_s": round(total, 3),
                                         "completion_tokens": n,
                                         "gen_tps": round((n - 1) / (total - first), 1) if first and n > 1 and total > first else None}}


# ------------------------------------------------------------------ mock (interface tests only)
class MockBackend(Backend):
    name = "mock"

    def stream(self, messages, cancel, max_tokens=None, **kw):
        last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        sys = next((m["content"] for m in messages if m["role"] == "system"), "")
        src = re.findall(r"\[Source: ([^\]]+)\]", sys)
        arabic = bool(re.search(r"[؀-ۿ]", last))
        if "slow" in last.lower():
            text = " ".join(f"word{i}" for i in range(400))
        elif arabic:
            text = "هذه **استجابة تجريبية** من النموذج الوهمي. سؤالك كان: " + last[:200]
        else:
            text = ("This is a **mock** reply (no model loaded). You said:\n\n> " + last[:300] +
                    "\n\n```python\ndef hello():\n    return 'hi'\n```\n")
        if src:
            text += f"\n\nFrom the document: [{src[0]}]"
        t0 = time.perf_counter()
        n = 0
        for piece in re.findall(r"\S+\s*", text):
            if cancel.is_set():
                raise Cancelled()
            n += 1
            time.sleep(0.03)
            yield {"type": "token", "text": piece}
        yield {"type": "done", "stats": {"backend": "mock", "completion_tokens": n, "total_s": round(time.perf_counter() - t0, 3)}}


def _mock_chat(self, messages, tools=None, max_tokens=None, thinking=False, cancel=None):
    """Scripted agent for tests. Fixes demo_repo-style bugs by a known edit if instructed via MOCK_EDIT lines:
    the instruction may contain 'MOCK_EDIT path|old|new'. 'MOCK_SLOW_CMD' asks for an approved long command."""
    time.sleep(float(__import__("os").environ.get("MYAI_MOCK_DELAY", "0.4")))
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    user0 = next((m["content"] for m in messages if m["role"] == "user"), "")
    if not tools:
        if "verifying a finished coding task" in user0:
            return {"content": "### What changed\n- (mock) see diff\n### What passed\n- tests per output\n### Uncertain or unverified\n- mock reviewer\n### Verdict\nVERIFIED - mock.", "tool_calls": [], "stats": {}}
        return {"content": "1. Run the tests to see the failure\n2. Read the failing module\n3. Fix the bug\n4. Re-run the tests", "tool_calls": [], "stats": {}}
    done = [m.get("tool_name") for m in messages if m["role"] == "tool"]
    m = re.search(r"MOCK_EDIT ([^|\n]+)\|([^|\n]+)\|([^\n]*)", user0)
    script = [("set_step", {"step": 1, "status": "in_progress"}), ("run_tests", {}), ("set_step", {"step": 1, "status": "done"})]
    if m:
        script += [("read_file", {"path": m.group(1)}), ("edit_file", {"path": m.group(1), "old_text": m.group(2).replace("\\n", "\n"), "new_text": m.group(3).replace("\\n", "\n")})]
    if "MOCK_SLOW_CMD" in user0:
        import sys
        script += [("run_command", {"command": f'"{sys.executable}" -c "import time; [print(\'tick\', i, flush=True) or time.sleep(0.5) for i in range(60)]"'})]
    script += [("run_tests", {}), ("finish", {"summary": "Mock run: applied the scripted edit and re-ran the tests."})]
    i = len(done)
    if i >= len(script):
        return {"content": "Done.", "tool_calls": [], "stats": {}}
    name, args = script[i]
    notes = {"run_tests": "Running the tests to see the current state.", "edit_file": "The test output points at this function, so I'm fixing it."}
    return {"content": notes.get(name, ""), "tool_calls": [{"name": name, "args": args}], "stats": {}}


MockBackend.chat = _mock_chat


def make_backend(settings: dict) -> Backend:
    entry = config.model_entry(settings)
    kind = entry.get("backend", "ollama")
    if kind == "ollama":
        return OllamaBackend(settings, entry)
    if kind == "llama_cpp":
        return LlamaCppBackend(settings, entry)
    if kind == "mock":
        return MockBackend(settings, entry)
    raise BackendError(f"Unknown backend '{kind}'")
