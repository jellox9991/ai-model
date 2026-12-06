#!/usr/bin/env python3
"""Fetch (pull) the pinned Ollama model and check it against config/models.lock.json.

Talks only to the LOCAL Ollama server (default http://127.0.0.1:11434, override with MYAI_OLLAMA_URL).
Ollama itself downloads the weights from its registry when asked to pull; nothing else goes online.

Usage
  python scripts/fetch_model.py                    # model from settings (default qwen3:8b): pull if missing, verify digest
  python scripts/fetch_model.py qwen3:14b          # a specific tag
  python scripts/fetch_model.py --check-only       # no download; used by start scripts
  python scripts/fetch_model.py --record           # write digest + details into the lock if it has none yet
  python scripts/fetch_model.py --accept-new       # accept a digest that differs from the lock (tag moved upstream)

Honest limitation: Ollama pulls by TAG. If the publisher re-points a tag, a fresh pull gets the new weights.
The digest check DETECTS that drift; it cannot fetch the old digest back. To keep a known-good copy before
pulling again, run:  ollama cp qwen3:8b qwen3:8b-pinned

Exit codes: 0 ok | 1 usage/other error | 2 model not installed (check-only) | 3 Ollama not reachable
            4 digest mismatch | 5 pull failed
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
LOCK_FILE = Path(os.environ.get("MYAI_LOCK_FILE", CONFIG / "models.lock.json"))
DEFAULT_URL = "http://127.0.0.1:11434"

EXIT_OK, EXIT_ERR, EXIT_MISSING, EXIT_UNREACHABLE, EXIT_MISMATCH, EXIT_PULL = 0, 1, 2, 3, 4, 5

EVAL_REMINDER = (
    "REMINDER: the weights behind this tag changed. Results measured on the old weights no longer apply.\n"
    "Re-run the evaluation before relying on it (see eval/README.md), and update the 'measured results'\n"
    "section of README.md."
)


def _print(msg: str = "", err: bool = False):
    print(msg, file=sys.stderr if err else sys.stdout, flush=True)


# ----------------------------------------------------------------------------- config / lock
def _read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def effective_settings() -> dict:
    """Mirror of app/config.py: defaults, then data/settings.json, then env overrides."""
    s = _read_json(CONFIG / "settings.default.json")
    data_dir = Path(os.environ.get("MYAI_DATA_DIR", ROOT / "data"))
    user = data_dir / "settings.json"
    if user.exists():
        try:
            u = _read_json(user)
            for k, v in u.items():
                if isinstance(v, dict) and isinstance(s.get(k), dict):
                    s[k] = {**s[k], **v}
                else:
                    s[k] = v
        except (OSError, ValueError):
            pass
    if os.environ.get("MYAI_MODEL"):
        s["model"] = os.environ["MYAI_MODEL"]
    return s


def ollama_url(settings: dict | None = None) -> str:
    if os.environ.get("MYAI_OLLAMA_URL"):
        return os.environ["MYAI_OLLAMA_URL"].rstrip("/")
    try:
        return (settings or effective_settings())["ollama"]["base_url"].rstrip("/")
    except (KeyError, TypeError, OSError, ValueError):
        return DEFAULT_URL


def resolve_tag(model: str) -> tuple[str | None, str]:
    """Map a model id (config/models.json key or a raw tag) to an Ollama tag. Returns (tag, backend)."""
    try:
        reg = _read_json(CONFIG / "models.json")["models"]
    except (OSError, ValueError, KeyError):
        reg = {}
    entry = reg.get(model)
    if entry is None:
        return model, "ollama"  # treat as a raw Ollama tag
    backend = entry.get("backend", "ollama")
    if backend != "ollama":
        return None, backend
    return entry.get("ollama_tag") or model, backend


def load_lock() -> dict:
    if not LOCK_FILE.exists():
        return {"schema_version": 1, "models": {}}
    return _read_json(LOCK_FILE)


def save_lock(lock: dict):
    tmp = LOCK_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, LOCK_FILE)


def norm(tag: str) -> str:
    return tag if ":" in tag.split("/")[-1] else f"{tag}:latest"


def lock_entry(lock: dict, tag: str) -> dict | None:
    models = lock.get("models", {})
    return models.get(tag) or models.get(norm(tag))


def short(d: str | None) -> str:
    return (d or "")[:12] or "(none)"


# ----------------------------------------------------------------------------- Ollama API
def client(base: str, read_timeout: float = 30.0):
    import httpx  # imported lazily so --help works without dependencies
    # trust_env=False: never send local traffic through a system proxy
    return httpx.Client(base_url=base, timeout=httpx.Timeout(10.0, read=read_timeout), trust_env=False)


class Unreachable(Exception):
    pass


def list_models(base: str) -> list[dict]:
    import httpx
    try:
        with client(base) as c:
            r = c.get("/api/tags")
            r.raise_for_status()
            return r.json().get("models", [])
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as e:
        raise Unreachable(f"{type(e).__name__}: {e}") from e
    except httpx.HTTPError as e:
        raise Unreachable(f"{type(e).__name__}: {e}") from e


def find_installed(models: list[dict], tag: str) -> dict | None:
    want = norm(tag)
    for m in models:
        if norm(m.get("name") or m.get("model") or "") == want:
            return m
    return None


def show(base: str, tag: str) -> dict:
    with client(base, 60.0) as c:
        r = c.post("/api/show", json={"model": tag, "name": tag})
        r.raise_for_status()
        return r.json()


def version(base: str) -> str | None:
    try:
        with client(base) as c:
            return c.get("/api/version").json().get("version")
    except Exception:
        return None


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def pull(base: str, tag: str) -> None:
    """POST /api/pull with streamed progress. Raises RuntimeError on failure."""
    import httpx
    last_line, last_t = "", 0.0
    tty = sys.stderr.isatty()
    try:
        with client(base, 3600.0) as c:
            with c.stream("POST", "/api/pull", json={"model": tag, "name": tag, "stream": True}) as r:
                if r.status_code != 200:
                    raise RuntimeError(f"Ollama returned HTTP {r.status_code}: {r.read().decode(errors='replace')[:300]}")
                for raw in r.iter_lines():
                    if not raw:
                        continue
                    try:
                        ev = json.loads(raw)
                    except ValueError:
                        continue
                    if ev.get("error"):
                        raise RuntimeError(ev["error"])
                    status = ev.get("status", "")
                    total, done = ev.get("total"), ev.get("completed")
                    if total:
                        pct = 100.0 * (done or 0) / total
                        line = f"  {status[:40]:<40} {pct:5.1f}%  {_fmt_bytes(done or 0)} / {_fmt_bytes(total)}"
                    else:
                        line = f"  {status}"
                    now = time.monotonic()
                    if tty:
                        if line != last_line and (now - last_t > 0.2 or not total):
                            sys.stderr.write("\r" + line.ljust(90)[:120])
                            sys.stderr.flush()
                            last_t = now
                    elif not total or now - last_t > 5:  # quieter output when not a terminal
                        _print(line, err=True)
                        last_t = now
                    last_line = line
                    if status == "success":
                        break
    except httpx.ConnectError as e:
        raise Unreachable(str(e)) from e
    finally:
        if tty:
            sys.stderr.write("\n")
    if "success" not in last_line:
        raise RuntimeError("Pull ended without a 'success' status (connection dropped?). Run the command again to resume.")


# ----------------------------------------------------------------------------- recording
def build_record(base: str, tag: str, installed: dict) -> dict:
    """Digest + `ollama show` details (via /api/show) for the lock file."""
    rec: dict = {"digest": installed.get("digest"), "size_bytes": installed.get("size"),
                 "recorded_at": _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()}
    det = dict(installed.get("details") or {})
    try:
        info = show(base, tag)
    except Exception as e:  # recording the digest alone is still useful
        _print(f"WARNING: could not read model details from /api/show ({type(e).__name__}); recording digest only.", err=True)
        info = {}
    det.update(info.get("details") or {})
    template = info.get("template") or ""
    mi = info.get("model_info") or {}
    lic = info.get("license") or ""
    if isinstance(lic, list):
        lic = "\n".join(lic)
    rec["details"] = {
        "family": det.get("family"),
        "format": det.get("format"),
        "parameter_size": det.get("parameter_size"),
        "quantization_level": det.get("quantization_level"),
        "parameter_count": mi.get("general.parameter_count"),
        "context_length": next((v for k, v in mi.items() if k.endswith(".context_length")), None),
        "parameters": info.get("parameters"),
        "template_sha256": hashlib.sha256(template.encode("utf-8")).hexdigest() if template else None,
        "license_sha256": hashlib.sha256(lic.encode("utf-8")).hexdigest() if lic else None,
        "license_first_line": lic.strip().splitlines()[0][:120] if lic.strip() else None,
        "ollama_version": version(base),
    }
    if det.get("quantization_level"):
        rec["quantization"] = det["quantization_level"]
    if installed.get("size"):
        rec["approx_size_gb"] = round(installed["size"] / 1e9, 1)
    return rec


def write_record(lock: dict, tag: str, rec: dict, accept_new: bool = False):
    models = lock.setdefault("models", {})
    key = tag if tag in models else (norm(tag) if norm(tag) in models else tag)
    entry = models.setdefault(key, {"role": "unlisted", "ollama_tag": tag, "license": "UNKNOWN - check the model card",
                                    "previous_digests": []})
    old = entry.get("digest")
    if accept_new and old and old != rec["digest"]:
        entry.setdefault("previous_digests", []).append({"digest": old, "recorded_at": entry.get("recorded_at"),
                                                         "replaced_at": rec["recorded_at"]})
    entry.update(rec)
    save_lock(lock)


# ----------------------------------------------------------------------------- main
def mismatch_message(tag: str, want: str, got: str) -> str:
    return f"""
ERROR: digest mismatch for {tag}
  pinned in config/models.lock.json : {want}
  installed in Ollama               : {got}

Ollama models are pulled by tag, and the publisher can re-point a tag to new weights. The model you have
is not the one that was evaluated. Options:
  1. Keep the pinned behaviour: if you still have the old weights under another name (ollama cp), use that.
     This script cannot download an old digest - Ollama only pulls by tag.
  2. Accept the new weights and re-pin:
       python scripts/fetch_model.py {tag} --accept-new
     then re-run the evaluation (eval/README.md) before trusting earlier results.
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Pull the pinned Ollama model and verify its digest.")
    ap.add_argument("model", nargs="?", help="Model id from config/models.json or an Ollama tag. Default: the app's configured model.")
    ap.add_argument("--check-only", action="store_true", help="Do not download; only report whether the model is installed and matches the lock.")
    ap.add_argument("--record", action="store_true", help="If the lock has no digest for this tag, write the installed digest and details.")
    ap.add_argument("--accept-new", action="store_true", help="Accept an installed digest that differs from the lock and re-pin it.")
    ap.add_argument("--quiet", action="store_true", help="Less output (start scripts).")
    a = ap.parse_args(argv)

    try:
        settings = effective_settings()
    except (OSError, ValueError) as e:
        _print(f"ERROR: cannot read config/settings.default.json: {e}", err=True)
        return EXIT_ERR
    model = a.model or settings.get("model")
    tag, backend = resolve_tag(model)
    if tag is None:
        _print(f"Model '{model}' uses the '{backend}' backend, not Ollama - nothing to fetch.")
        return EXIT_OK
    base = ollama_url(settings)
    try:
        lock = load_lock()
    except (OSError, ValueError) as e:
        _print(f"ERROR: cannot read {LOCK_FILE}: {e}", err=True)
        return EXIT_ERR
    entry = lock_entry(lock, tag)
    pinned = (entry or {}).get("digest")
    if entry is None and not a.quiet:
        _print(f"NOTE: {tag} is not listed in config/models.lock.json (not pinned). Use --record to pin it.")

    try:
        installed = find_installed(list_models(base), tag)
    except Unreachable as e:
        _print(f"ERROR: Ollama is not reachable at {base} ({e}).\n"
               f"Start it (Windows: open the Ollama app, or run 'ollama serve'), then try again.", err=True)
        return EXIT_UNREACHABLE

    if installed is None:
        if a.check_only:
            _print(f"Model {tag} is NOT installed in Ollama. Run the setup command to download it "
                   f"(Windows: .\\setup.ps1   Linux/macOS: ./setup.sh), or: python scripts/fetch_model.py {tag}")
            return EXIT_MISSING
        size = (entry or {}).get("approx_size_gb")
        _print(f"Pulling {tag} from the Ollama registry" + (f" (about {size} GB)" if size else "") + " ...")
        try:
            pull(base, tag)
        except Unreachable as e:
            _print(f"ERROR: lost connection to Ollama at {base}: {e}", err=True)
            return EXIT_UNREACHABLE
        except RuntimeError as e:
            _print(f"ERROR: pull failed: {e}\nCheck your internet connection and disk space, then run the setup again "
                   f"(downloads resume).", err=True)
            return EXIT_PULL
        try:
            installed = find_installed(list_models(base), tag)
        except Unreachable as e:
            _print(f"ERROR: Ollama stopped responding after the pull: {e}", err=True)
            return EXIT_UNREACHABLE
        if installed is None:
            _print(f"ERROR: the pull reported success but {tag} is not listed by /api/tags.", err=True)
            return EXIT_PULL

    got = installed.get("digest")
    if not pinned:
        if a.record or a.accept_new:
            write_record(lock, tag, build_record(base, tag, installed))
            _print(f"Recorded {tag} digest {short(got)} in config/models.lock.json.")
        else:
            _print(f"{tag} is installed (digest {short(got)}), but the lock has no digest yet.\n"
                   f"  Full digest: {got}\n"
                   f"  To pin it:   python scripts/fetch_model.py {tag} --record")
        return EXIT_OK
    if got == pinned:
        if a.record:
            write_record(lock, tag, build_record(base, tag, installed))  # refresh details, same digest
        if not a.quiet:
            _print(f"OK: {tag} is installed and matches the pinned digest {short(got)}.")
        return EXIT_OK
    if a.accept_new:
        write_record(lock, tag, build_record(base, tag, installed), accept_new=True)
        _print(f"Accepted new digest for {tag}: {short(pinned)} -> {short(got)} (old digest kept in previous_digests).")
        _print(EVAL_REMINDER)
        return EXIT_OK
    _print(mismatch_message(tag, pinned, got), err=True)
    return EXIT_MISMATCH


if __name__ == "__main__":
    sys.exit(main())
