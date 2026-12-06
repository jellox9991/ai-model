"""Shared helpers for the eval scripts. Import this BEFORE anything from app/: app.config reads MYAI_DATA_DIR at
import time, and the eval must never write into the real data/ folder (or read the user's data/settings.json)."""
from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

EVAL = Path(__file__).resolve().parent
ROOT = EVAL.parent
FIXTURES = EVAL / "fixtures"
RESULTS = EVAL / "results"


def setup_env(data_dir: str | None = None) -> Path:
    """Point the app at an isolated data folder (default: a fresh temp dir) and make `app` importable."""
    if data_dir:
        os.environ["MYAI_DATA_DIR"] = str(Path(data_dir).resolve())
    elif not os.environ.get("MYAI_DATA_DIR"):
        os.environ["MYAI_DATA_DIR"] = tempfile.mkdtemp(prefix="myai_eval_data_")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if "app.config" in sys.modules:
        from app import config
        if str(config.DATA_DIR) != str(Path(os.environ["MYAI_DATA_DIR"]).resolve()):
            raise RuntimeError("app.config was imported before eval.common.setup_env(); MYAI_DATA_DIR not applied")
    for stream in (sys.stdout, sys.stderr):  # Windows consoles/pipes may not be UTF-8: never crash on Arabic output
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    _patch_registry()
    return Path(os.environ["MYAI_DATA_DIR"])


def _patch_registry():
    """Merge eval/models_extra.json into the model registry for this process only (config/models.json wins)."""
    from app import config
    if getattr(config.load_registry, "_eval_patched", False):
        return
    orig = config.load_registry
    extra_file = EVAL / "models_extra.json"

    def load_registry():
        reg = orig()
        if extra_file.exists():
            extra = json.loads(extra_file.read_text(encoding="utf-8")).get("models", {})
            reg = {**extra, **reg}
        return reg

    load_registry._eval_patched = True
    config.load_registry = load_registry


def settings_for(model: str, prompt_mode: str = "revised", temperature: float | None = 0.0, seed: int | None = 42,
                 max_tokens: int | None = 1024, thinking: bool = False) -> dict:
    """App settings with the eval's overrides. Starts from config/settings.default.json (the isolated data dir has
    no settings.json), so the user's own Settings never leak into results."""
    from app import config
    s = config.load_settings()
    s["model"] = model
    s["system_prompt_mode"] = prompt_mode
    s.setdefault("generation", {})
    s["generation"].update({"temperature": temperature, "seed": seed, "max_tokens": max_tokens, "thinking": thinking})
    return s


def make_backend(settings: dict):
    """Return (backend, status). status['ok'] is False when the model can't be used (Ollama down / not pulled)."""
    from app import llm
    try:
        b = llm.make_backend(settings)
    except Exception as e:  # unknown model id, missing GGUF, ...
        return None, {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        st = b.status()
    except Exception as e:
        st = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return b, st


def python_cmd(template: str, **extra) -> str:
    """Replace {python} with the quoted current interpreter (paths with spaces on Windows) and other tokens."""
    exe = f'"{sys.executable}"'
    out = template.replace("{python}", exe)
    for k, v in extra.items():
        out = out.replace("{" + k + "}", str(v))
    return out


def timestamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def out_dir(arg: str | None, sub: str = "") -> Path:
    p = Path(arg) if arg else RESULTS / timestamp()
    if sub:
        p = p / sub
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_jsonl(path: Path, rows: list[dict]):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def p50(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 2) if xs else None


def mean(xs, nd=2):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), nd) if xs else None


def pct(n, d):
    return f"{100 * n / d:.0f}%" if d else "-"


def md_table(headers: list[str], rows: list[list]) -> str:
    def cell(v):
        return "-" if v is None else str(v).replace("|", "\\|")
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows]
    return "\n".join(lines)


def env_info() -> dict:
    import platform
    info = {"python": sys.version.split()[0], "platform": platform.platform(), "machine": platform.machine()}
    try:
        import psutil
        info["ram_gb"] = round(psutil.virtual_memory().total / 2**30, 1)
    except Exception:
        pass
    return info
