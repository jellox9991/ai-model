#!/usr/bin/env bash
# Launch My AI (Linux / macOS):  ./start.sh [--port 8766] [--no-browser]
# Uses .venv (runs setup first if missing), makes sure Ollama is serving, checks the pinned model without
# downloading (warns but still starts - the UI shows the problem), then runs `python -m app`, which opens
# http://127.0.0.1:8765 in your browser. Ctrl+C stops it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
# shellcheck source=scripts/common.sh
. "$ROOT/scripts/common.sh"

PORT="${MYAI_PORT:-8765}"
APP_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="${2:?--port needs a value}"; shift 2 ;;
    --port=*) PORT="${1#--port=}"; shift ;;
    --no-browser) APP_ARGS+=(--no-browser); shift ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "First run: .venv not found, running setup..."
  "$ROOT/setup.sh" || { err "Setup did not finish. Fix the problem above and run ./start.sh again."; exit 1; }
fi
# shellcheck disable=SC1091
. "$ROOT/.venv/bin/activate"
PY="$ROOT/.venv/bin/python"

if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") >/dev/null 2>&1; then
  if "$PY" - "$PORT" <<'EOF' >/dev/null 2>&1
import sys, httpx
r = httpx.get(f"http://127.0.0.1:{sys.argv[1]}/api/status", timeout=3, trust_env=False)
sys.exit(0 if "assistant_name" in r.json() else 1)
EOF
  then
    echo "My AI is already running at http://127.0.0.1:$PORT"
    exit 0
  fi
  err "Port $PORT is used by another program. Close it or run: ./start.sh --port 8766"
  exit 1
fi

TAG="$(model_tag "$PY" "$(configured_model "$PY")")"
if [ -n "$TAG" ]; then
  if ! ensure_ollama; then
    if command -v ollama >/dev/null 2>&1; then
      warn "The Ollama server did not start. Run 'ollama serve'; the UI shows the error until then."
    else
      warn "Ollama is not installed. Run ./setup.sh (the app will start, but cannot answer)."
    fi
  else
    "$PY" "$ROOT/scripts/fetch_model.py" "$TAG" --check-only --quiet ||
      warn "Model check did not pass (see above). Starting anyway; the UI shows the problem."
  fi
fi

exec "$PY" -m app --port "$PORT" ${APP_ARGS[@]+"${APP_ARGS[@]}"}
