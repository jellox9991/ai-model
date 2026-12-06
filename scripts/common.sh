# Shared helpers for setup.sh / start.sh (sourced, not executed). Requires bash.
# Expects $ROOT to be set to the project folder.

step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
err()  { printf 'ERROR: %s\n' "$*" >&2; }

# Ask a yes/no question on stdin; default No (also when stdin is closed).
confirm() {
  local ans=""
  if [ -t 0 ]; then
    read -r -p "$1 [y/N] " ans || ans=""
  else
    printf '%s [y/N] ' "$1"
    read -r ans || ans=""
    echo "$ans"
  fi
  case "$ans" in y|Y|yes|YES|Yes) return 0 ;; *) return 1 ;; esac
}

# Print the first Python >= 3.11 found on PATH.
find_python() {
  local c
  for c in ${PYTHON:-} python3.13 python3.12 python3.11 python3 python; do
    if command -v "$c" >/dev/null 2>&1 &&
       "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      command -v "$c"
      return 0
    fi
  done
  return 1
}

# Python one-liners reuse scripts/fetch_model.py so config parsing lives in one place.
_fm() {  # _fm <python> <expression using fm and argv>
  local py="$1"; shift
  "$py" -c "import sys; sys.path.insert(0, sys.argv[1]); import fetch_model as fm; $1" "$ROOT/scripts" "${@:2}"
}
configured_model() { _fm "$1" 'print(fm.effective_settings().get("model", "qwen3:8b"))'; }
model_tag()        { _fm "$1" 'print(fm.resolve_tag(sys.argv[2])[0] or "")' "$2"; }
model_size()       { _fm "$1" 'print((fm.lock_entry(fm.load_lock(), sys.argv[2]) or {}).get("approx_size_gb") or "")' "$2"; }
model_digest()     { _fm "$1" 'print((fm.lock_entry(fm.load_lock(), sys.argv[2]) or {}).get("digest") or "")' "$2"; }

ollama_url() {
  if [ -n "${MYAI_OLLAMA_URL:-}" ]; then echo "$MYAI_OLLAMA_URL"; else echo "http://127.0.0.1:11434"; fi
}

# host and port from the Ollama URL
_ollama_hostport() {
  local u="${1#*://}"
  u="${u%%/*}"
  local host="${u%:*}" port="${u##*:}"
  [ "$host" = "$u" ] && port=11434
  echo "$host $port"
}

ollama_up() {
  local hp host port
  hp="$(_ollama_hostport "$(ollama_url)")"
  host="${hp% *}"; port="${hp#* }"
  (exec 3<>"/dev/tcp/$host/$port") >/dev/null 2>&1
}

# Start `ollama serve` in the background if nothing answers. Returns 0 when Ollama answers.
ensure_ollama() {
  ollama_up && return 0
  local hp host
  hp="$(_ollama_hostport "$(ollama_url)")"; host="${hp% *}"
  case "$host" in 127.0.0.1|localhost|::1|\[::1\]) ;; *)
    warn "MYAI_OLLAMA_URL points at $host, which is not this computer. Start Ollama there."; return 1 ;;
  esac
  command -v ollama >/dev/null 2>&1 || return 1
  mkdir -p "$ROOT/data"
  echo "Starting 'ollama serve' in the background (log: data/ollama-serve.log)..."
  nohup ollama serve >"$ROOT/data/ollama-serve.log" 2>&1 &
  local i
  for i in $(seq 1 60); do
    sleep 0.5
    ollama_up && return 0
  done
  return 1
}
