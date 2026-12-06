#!/usr/bin/env python3
"""Offline check: prove that chat (Direct mode) and Project mode work without the internet.

What it does
  a) Points HTTP(S)_PROXY / ALL_PROXY at a dead local port (NO_PROXY=127.0.0.1,localhost) for itself and the app
     it starts, so any accidental outbound HTTP call made through a proxy-aware library fails instead of leaking.
  b) Starts the app on a free port with a temporary data folder and sends a Direct-mode chat through the HTTP
     API; checks that a streamed answer arrives.
  c) Runs a tiny Project-mode task on a temporary 2-file demo repo (a bug + a failing test) and checks it
     reaches "done" with the tests passing, and that the original demo folder was NOT modified (no Apply).
  d) While running, samples the network connections of the app (and its child processes) and of Ollama, and
     asserts every remote address is loopback.
  e) Prints PASS / FAIL.

For a true unplugged test, also turn off Wi-Fi / unplug Ethernet and run it again. Ollama makes no network
calls unless you pull a model.

  python scripts/offline_check.py            # uses the app's configured model (default qwen3:8b)
  python scripts/offline_check.py --model mock   # interface-only test without a model
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

DEAD_PROXY = "http://127.0.0.1:9"  # discard port: nothing listens there, so proxied requests fail fast
LOOPBACK_NAMES = "127.0.0.1,localhost,::1"

DEMO_CALC = '''"""Tiny demo module for the offline check."""


def add(a, b):
    """Return the sum of a and b."""
    return a - b
'''
DEMO_TEST = '''import unittest

from calc import add


class TestAdd(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)

    def test_add_negative(self):
        self.assertEqual(add(-1, 1), 0)


if __name__ == "__main__":
    unittest.main()
'''
INSTRUCTION = ("The tests in test_calc.py fail. Find and fix the bug in calc.py so that the tests pass. "
               "Do not modify the tests.")
MOCK_HINT = "\nMOCK_EDIT calc.py|return a - b|return a + b"


class Result:
    def __init__(self):
        self.rows: list[tuple[str, str, str]] = []

    def add(self, status: str, name: str, detail: str = ""):
        self.rows.append((status, name, detail))
        print(f"  [{status}] {name}" + (f" - {detail}" if detail else ""), flush=True)

    @property
    def failed(self) -> bool:
        return any(s == "FAIL" for s, _, _ in self.rows)


# ----------------------------------------------------------------------------- network sampling
def _is_loopback(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    return a.is_loopback


class NetSampler(threading.Thread):
    """Samples sockets of the app process tree and Ollama processes every `interval` seconds."""

    def __init__(self, app_pid: int, watch_ollama: bool, interval: float = 0.5):
        super().__init__(daemon=True)
        import psutil
        self.psutil = psutil
        self.app_pid, self.watch_ollama, self.interval = app_pid, watch_ollama, interval
        self.stop_ev = threading.Event()
        self.samples = 0
        self.remote_bad: dict[tuple, str] = {}
        self.listen_bad: dict[tuple, str] = {}
        self.remote_ok = set()
        self.access_denied: set[str] = set()
        self.ollama_seen: set[int] = set()

    def _procs(self):
        ps = self.psutil
        out = []
        try:
            root = ps.Process(self.app_pid)
            out.append(("app", root))
            out += [("app-child", c) for c in root.children(recursive=True)]
        except ps.Error:
            pass
        if self.watch_ollama:
            for p in ps.process_iter(["name"]):
                try:
                    if "ollama" in (p.info.get("name") or "").lower():
                        self.ollama_seen.add(p.pid)
                        out.append(("ollama", p))
                        out += [("ollama-child", c) for c in p.children(recursive=True)]
                except ps.Error:
                    continue
        return out

    def _conns(self, proc):
        fn = getattr(proc, "net_connections", None) or proc.connections  # psutil < 6 compatibility
        return fn(kind="inet")

    def sample(self):
        ps = self.psutil
        global_conns = None
        for label, proc in self._procs():
            try:
                conns = self._conns(proc)
            except ps.AccessDenied:
                # fall back to the system-wide table filtered by PID (works on Windows without admin)
                if global_conns is None:
                    try:
                        global_conns = ps.net_connections(kind="inet")
                    except (ps.AccessDenied, OSError):
                        global_conns = []
                conns = [c for c in global_conns if c.pid == proc.pid]
                if not conns:
                    self.access_denied.add(f"{label}:{proc.pid}")
                    continue
            except ps.Error:
                continue
            for c in conns:
                if c.raddr:
                    key = (label, c.raddr.ip, c.raddr.port)
                    (self.remote_ok.add(key) if _is_loopback(c.raddr.ip)
                     else self.remote_bad.setdefault(key, c.status))
                elif c.status == ps.CONN_LISTEN and c.laddr and not _is_loopback(c.laddr.ip):
                    self.listen_bad.setdefault((label, c.laddr.ip, c.laddr.port), c.status)
        self.samples += 1

    def run(self):
        while not self.stop_ev.is_set():
            try:
                self.sample()
            except Exception as e:  # never let sampling crash the check
                print(f"  (net sampler: {type(e).__name__}: {e})", flush=True)
            self.stop_ev.wait(self.interval)

    def stop(self):
        self.stop_ev.set()
        self.join(timeout=5)
        self.sample()


# ----------------------------------------------------------------------------- helpers
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def offline_env(extra: dict) -> dict:
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[k] = DEAD_PROXY
    env["NO_PROXY"] = env["no_proxy"] = LOOPBACK_NAMES
    env["HF_HUB_OFFLINE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env.update(extra)
    return env


def sse_events(resp):
    for line in resp.iter_lines():
        if line.startswith("data: "):
            try:
                yield json.loads(line[6:])
            except ValueError:
                continue


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Verify chat and Project mode work offline.")
    ap.add_argument("--model", help="Model id (default: the app's configured model; MYAI_MODEL also works).")
    ap.add_argument("--chat-timeout", type=float, default=300, help="Seconds to wait for the chat answer (first load of a model can be slow).")
    ap.add_argument("--task-timeout", type=float, default=900, help="Seconds to wait for the Project-mode task.")
    ap.add_argument("--keep", action="store_true", help="Keep the temporary folders for inspection.")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # never crash on a console that can't show Arabic etc.
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    try:
        import httpx
        import psutil  # noqa: F401
    except ImportError as e:
        print(f"FAIL: missing Python package ({e.name}). Run the setup command first (it installs requirements).")
        return 1
    import fetch_model as fm

    # (a) poison proxies for this process too; trust_env=False on our own client keeps loopback direct.
    os.environ.update({k: v for k, v in offline_env({}).items() if "proxy" in k.lower()})

    settings = fm.effective_settings()  # read BEFORE switching to the temp data dir, so Settings choices apply
    model = a.model or os.environ.get("MYAI_MODEL") or settings.get("model")
    tag, backend = fm.resolve_tag(model)
    uses_ollama = tag is not None
    res = Result()
    print(f"Offline check - model: {model} (backend: {backend})", flush=True)

    tmp = Path(tempfile.mkdtemp(prefix="myai-offline-"))
    data_dir, demo = tmp / "data", tmp / "demo_repo"
    data_dir.mkdir()
    demo.mkdir()
    (demo / "calc.py").write_text(DEMO_CALC, encoding="utf-8")
    (demo / "test_calc.py").write_text(DEMO_TEST, encoding="utf-8")

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = offline_env({"MYAI_DATA_DIR": str(data_dir), "MYAI_MODEL": model, "MYAI_PORT": str(port)})
    if os.environ.get("MYAI_OLLAMA_URL"):
        env["MYAI_OLLAMA_URL"] = os.environ["MYAI_OLLAMA_URL"]
    log_path = tmp / "app.log"
    log = open(log_path, "wb")
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    app = subprocess.Popen([sys.executable, "-m", "app", "--port", str(port), "--no-browser"], cwd=ROOT, env=env,
                           stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
    res.add("INFO", "proxy poisoned", f"HTTP(S)_PROXY={DEAD_PROXY}, NO_PROXY={LOOPBACK_NAMES}")
    sampler = NetSampler(app.pid, watch_ollama=uses_ollama)
    sampler.start()
    c = httpx.Client(base_url=base, timeout=httpx.Timeout(10.0, read=a.chat_timeout), trust_env=False)
    try:
        # ---- app up
        t_end = time.time() + 60
        status = None
        while time.time() < t_end:
            if app.poll() is not None:
                break
            try:
                status = c.get("/api/status").json()
                break
            except httpx.HTTPError:
                time.sleep(0.5)
        if status is None:
            res.add("FAIL", "app starts", f"no response on {base}; see log below")
            raise SystemExit
        res.add("PASS", "app starts", f"{base} (data dir {data_dir})")
        be = status.get("backend") or {}
        if not be.get("ok"):
            res.add("FAIL", "model available", be.get("error", "backend not ready"))
            raise SystemExit
        res.add("PASS", "model available", f"{model}" + (f" digest {str(be.get('digest'))[:12]}" if be.get("digest") else ""))

        # ---- (b) Direct-mode chat
        cid = c.post("/api/chats").json()["id"]
        answer, err, ended, t0 = "", None, False, time.time()
        with c.stream("POST", f"/api/chats/{cid}/messages",
                      json={"content": "In one short sentence: what is 2 + 2?"}) as r:
            if r.status_code != 200:
                err = f"HTTP {r.status_code}"
            else:
                for ev in sse_events(r):
                    if ev.get("type") == "token":
                        answer += ev.get("text", "")
                    elif ev.get("type") == "error":
                        err = ev.get("error")
                    elif ev.get("type") == "end":
                        ended = True
        if err or not answer.strip() or not ended:
            res.add("FAIL", "Direct chat streams an answer", err or ("no tokens" if not answer.strip() else "stream did not end"))
        else:
            res.add("PASS", "Direct chat streams an answer",
                    f"{len(answer)} chars in {time.time() - t0:.1f}s: {ascii(answer.strip()[:80])}")

        # ---- (c) Project mode
        try:
            import pytest  # noqa: F401
            test_cmd = f'"{sys.executable}" -m pytest -q -p no:cacheprovider'
        except ImportError:
            test_cmd = f'"{sys.executable}" -m unittest -v'
        instruction = INSTRUCTION + (MOCK_HINT if backend == "mock" else "")
        r = c.post("/api/tasks", json={"folder": str(demo), "instruction": instruction, "test_cmd": test_cmd,
                                       "title": "Offline check demo"})
        if r.status_code != 200:
            res.add("FAIL", "Project task created", f"HTTP {r.status_code}: {r.text[:200]}")
            raise SystemExit
        tid = r.json()["id"]
        t0, snap, denied = time.time(), {}, 0
        while time.time() - t0 < a.task_timeout:
            snap = c.get(f"/api/tasks/{tid}").json()
            st = snap.get("status")
            if st == "awaiting_approval":
                # An automated check never approves extra commands/deletes; deny and let the model continue.
                denied += 1
                c.post(f"/api/tasks/{tid}/approve", json={"approved": False})
            elif st in ("done", "failed", "error", "stopped") and not snap.get("running"):
                break
            time.sleep(1)
        st = snap.get("status")
        rep = snap.get("report") or {}
        detail = f"status={st}, tests_passed={rep.get('tests_passed')}, verdict={rep.get('verdict')}, {time.time() - t0:.0f}s"
        if denied:
            detail += f", denied {denied} approval request(s)"
        if st == "done" and rep.get("tests_passed") is True:
            res.add("PASS", "Project task reaches done with tests passing", detail)
        else:
            res.add("FAIL", "Project task reaches done with tests passing", detail)
            c.post(f"/api/tasks/{tid}/stop")
        original_untouched = (demo / "calc.py").read_text(encoding="utf-8") == DEMO_CALC
        res.add("PASS" if original_untouched else "FAIL", "original folder unchanged (no Apply)")
        c.delete(f"/api/tasks/{tid}")
    except SystemExit:
        pass
    except Exception as e:
        res.add("FAIL", "unexpected error", f"{type(e).__name__}: {e}")
    finally:
        # ---- (d) network
        sampler.stop()
        c.close()
        if app.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(app.pid)], capture_output=True)
            else:
                app.terminate()
            try:
                app.wait(timeout=10)
            except subprocess.TimeoutExpired:
                app.kill()
        log.close()

    if sampler.samples == 0:
        res.add("FAIL", "network sampled", "no samples taken")
    else:
        if sampler.remote_bad:
            bad = ", ".join(f"{l} -> {ip}:{p}" for (l, ip, p) in sorted(sampler.remote_bad))
            res.add("FAIL", "only loopback connections", bad)
        else:
            res.add("PASS", "only loopback connections",
                    f"{sampler.samples} samples, {len(sampler.remote_ok)} distinct loopback peers")
        if sampler.listen_bad:
            bad = ", ".join(f"{l} listening on {ip}:{p}" for (l, ip, p) in sorted(sampler.listen_bad))
            # Ollama listening on 0.0.0.0 (OLLAMA_HOST) is a config choice, not an outbound call: warn only.
            app_bad = [k for k in sampler.listen_bad if k[0].startswith("app")]
            res.add("FAIL" if app_bad else "WARN", "listening sockets are loopback-only", bad)
        if not uses_ollama:
            res.add("SKIP", "Ollama process checks", f"model backend is '{backend}'")
        elif not sampler.ollama_seen:
            res.add("WARN", "Ollama process checks", "no process named 'ollama' found (remote MYAI_OLLAMA_URL?)")
        if sampler.access_denied:
            res.add("WARN", "some processes could not be inspected", ", ".join(sorted(sampler.access_denied)))

    if res.failed:
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
            if tail.strip():
                print("\n--- app log (last lines) ---\n" + tail)
        except OSError:
            pass
    if a.keep:
        print(f"Temporary files kept in {tmp}")
    else:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if res.failed:
        print("OFFLINE CHECK: FAIL")
        return 1
    print("OFFLINE CHECK: PASS")
    print("For a true unplugged test: turn off Wi-Fi / unplug Ethernet and run this again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
