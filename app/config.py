"""Settings and model registry loading. Everything lives under the project folder."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = Path(os.environ.get("MYAI_DATA_DIR", ROOT / "data")).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
SETTINGS_FILE = DATA_DIR / "settings.json"
DB_FILE = DATA_DIR / "chats.sqlite3"

# Keys the UI is allowed to change.
EDITABLE_KEYS = {"assistant_name", "model", "system_prompt_mode", "system_prompt_custom", "custom_instructions", "generation", "ollama", "llama_cpp", "documents"}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_registry() -> dict:
    return json.loads((CONFIG_DIR / "models.json").read_text(encoding="utf-8"))["models"]


def load_settings() -> dict:
    s = json.loads((CONFIG_DIR / "settings.default.json").read_text(encoding="utf-8"))
    if SETTINGS_FILE.exists():
        s = _deep_merge(s, json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    # Environment overrides (handy for tests / scripts)
    if os.environ.get("MYAI_MODEL"):
        s["model"] = os.environ["MYAI_MODEL"]
    if os.environ.get("MYAI_OLLAMA_URL"):
        s["ollama"]["base_url"] = os.environ["MYAI_OLLAMA_URL"]
    return s


def save_settings(patch: dict) -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    current = json.loads(SETTINGS_FILE.read_text(encoding="utf-8")) if SETTINGS_FILE.exists() else {}
    clean = {k: v for k, v in patch.items() if k in EDITABLE_KEYS}
    current = _deep_merge(current, clean)
    SETTINGS_FILE.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return load_settings()


def model_entry(settings: dict) -> dict:
    reg = load_registry()
    mid = settings["model"]
    if mid not in reg:
        raise KeyError(f"Model '{mid}' is not in config/models.json")
    return {"id": mid, **reg[mid]}


def model_path(settings: dict, entry: dict) -> Path | None:
    if entry.get("path"):
        return (ROOT / entry["path"]).resolve()
    return None
