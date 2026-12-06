#!/usr/bin/env bash
# One-time setup for My AI on Linux / macOS.  Usage:  ./setup.sh [--model qwen3:14b] [--yes]
#   1. checks Python >= 3.11 (prints the install command and asks before running it)
#   2. creates .venv here and installs the Python packages into it (project-local)
#   3. checks Ollama (prints the official installer and asks before running it)
#   4. makes sure the Ollama server is running (starts `ollama serve` in the background if needed)
#   5. downloads the PINNED model via Ollama (asks first, showing the size) and checks its digest
# --yes answers the project-local questions (model download, recording the digest). System-wide installs are
# always asked.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
MODEL=""
ASSUME_YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL="${2:?--model needs a value}"; shift 2 ;;
    --model=*) MODEL="${1#--model=}"; shift ;;
    -y|--yes) ASSUME_YES=1; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

# shellcheck source=scripts/common.sh
. "$ROOT/scripts/common.sh"

confirm_local() {
  if [ "$ASSUME_YES" = 1 ]; then echo "$1 [y/N] y (--yes)"; return 0; fi
  confirm "$1"
}

echo "My AI setup  (folder: $ROOT)"

# ------------------------------------------------------------------ 1. Python
step "Checking for Python 3.11 or newer"
VENV_PY="$ROOT/.venv/bin/python"
if [ ! -x "$VENV_PY" ]; then
  PY="$(find_python || true)"
  if [ -z "$PY" ]; then
    warn "Python 3.11+ was not found."
    if [ "$(uname -s)" = "Darwin" ]; then
      CMD="brew install python@3.12"
      echo "Install it from https://www.python.org/downloads/macos/ or with Homebrew:  $CMD"
    elif command -v apt-get >/dev/null 2>&1; then
      CMD="sudo apt-get install -y python3.12 python3.12-venv"
      echo "It can be installed with:  $CMD   (on older Ubuntu releases you may need the deadsnakes PPA)"
    elif command -v dnf >/dev/null 2>&1; then
      CMD="sudo dnf install -y python3.12"
      echo "It can be installed with:  $CMD"
    else
      CMD=""
      echo "Install Python 3.11+ with your package manager or from https://www.python.org/downloads/"
    fi
    if [ -n "$CMD" ] && confirm "Run '$CMD' now? This installs software system-wide"; then
      $CMD
      PY="$(find_python || true)"
    fi
    if [ -z "$PY" ]; then
      err "Python 3.11+ is still not available. Install it and run ./setup.sh again."
      exit 1
    fi
  fi
  echo "Using $PY ($("$PY" -c 'import sys; print(sys.version.split()[0])'))"
  step "Creating the project-local virtual environment (.venv)"
  if ! "$PY" -m venv "$ROOT/.venv"; then
    err "Could not create .venv. On Debian/Ubuntu install the matching 'python3.X-venv' package."
    exit 1
  fi
else
  if ! "$VENV_PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    err "The existing .venv uses Python < 3.11. Delete the .venv folder and run ./setup.sh again."
    exit 1
  fi
  echo "Found existing .venv ($("$VENV_PY" -c 'import sys; print(sys.version.split()[0])'))"
fi

step "Installing Python packages into .venv (project-local)"
"$VENV_PY" -m pip install --disable-pip-version-check -q --upgrade pip || warn "could not upgrade pip; continuing"
if ! "$VENV_PY" -m pip install --disable-pip-version-check -r "$ROOT/requirements.txt" -r "$ROOT/scripts/requirements-scripts.txt"; then
  err "pip install failed (see above). Check your internet connection and run ./setup.sh again."
  exit 1
fi

# ------------------------------------------------------------------ 3-5. Ollama + model
[ -n "$MODEL" ] || MODEL="$(configured_model "$VENV_PY")"
TAG="$(model_tag "$VENV_PY" "$MODEL")"
if [ -z "$TAG" ]; then
  step "Model '$MODEL' does not use Ollama - nothing to download."
else
  step "Checking for Ollama (the local model runtime)"
  if ! command -v ollama >/dev/null 2>&1; then
    warn "Ollama is not installed."
    if [ "$(uname -s)" = "Darwin" ]; then
      echo "Download the app from https://ollama.com/download/mac (or: brew install ollama), then run ./setup.sh again."
      exit 1
    fi
    echo "Official download page: https://ollama.com/download/linux"
    echo "Official installer:     curl -fsSL https://ollama.com/install.sh | sh"
    if confirm "Run the official Ollama installer now? It installs system-wide and uses sudo"; then
      curl -fsSL https://ollama.com/install.sh | sh
    fi
    if ! command -v ollama >/dev/null 2>&1; then
      err "Ollama is not available. Install it and run ./setup.sh again."
      exit 1
    fi
  fi
  echo "Ollama: $(command -v ollama)"

  step "Making sure the Ollama server is running"
  if ! ensure_ollama; then
    err "The Ollama server did not answer at $(ollama_url). Start it with 'ollama serve' and run ./setup.sh again."
    exit 1
  fi
  echo "Ollama is serving."

  step "Model: $TAG"
  FETCH="$ROOT/scripts/fetch_model.py"
  set +e
  "$VENV_PY" "$FETCH" "$TAG" --check-only --quiet
  CODE=$?
  set -e
  if [ "$CODE" = 2 ]; then
    SIZE="$(model_size "$VENV_PY" "$TAG")"
    echo "The model is not downloaded yet. Download size: ${SIZE:-several} GB."
    if ! confirm_local "Download $TAG now via Ollama?"; then
      warn "Skipped the model download. Run ./setup.sh again when you are ready."
      exit 1
    fi
    set +e
    "$VENV_PY" "$FETCH" "$TAG"
    CODE=$?
    set -e
  fi
  if [ "$CODE" = 4 ]; then
    err "The installed $TAG does not match the pinned digest (see above). Setup stops here so you can decide."
    exit 4
  elif [ "$CODE" != 0 ]; then
    err "Model check failed (exit code $CODE)."
    exit "$CODE"
  fi
  if [ -z "$(model_digest "$VENV_PY" "$TAG")" ]; then
    echo
    echo "No digest is pinned for $TAG yet. Recording it makes future setups detect if the tag moves upstream."
    if confirm_local "Record the installed digest in config/models.lock.json?"; then
      "$VENV_PY" "$FETCH" "$TAG" --record
    fi
  fi
fi

echo
echo "Setup complete."
echo "Launch My AI with:  ./start.sh"
echo "Then open:          http://127.0.0.1:8765"
echo "Optional offline check (after disconnecting the internet):  .venv/bin/python scripts/offline_check.py"
