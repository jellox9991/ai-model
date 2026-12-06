# My AI - a private assistant that runs on your own PC

My AI is a local assistant with a web interface. The model runs on your computer through
[Ollama](https://ollama.com); chats, documents and project work stay on your machine and no hosted AI API is
used. The assistant is called "My AI" by default; change the name in **Settings**.

- **Code is in Git, weights are not.** Model weights are downloaded by Ollama into its own store (on Windows
  `%USERPROFILE%\.ollama\models`) and never committed. `*.gguf`, `*.safetensors`, `models/` and fine-tuning outputs
  are gitignored.
- Target PC: Windows 11, one NVIDIA RTX 5070 Ti (16 GB). Linux and macOS work with the `.sh` scripts.

## Quick start (Windows)

You need an internet connection for setup only.

```powershell
# 1. One-time setup: Python check, .venv, packages, Ollama check, and the PINNED model download
powershell -ExecutionPolicy Bypass -File .\setup.ps1

# 2. Launch (this is the one launch command; or double-click start.bat)
.\start.ps1
```

Then use **http://127.0.0.1:8765** (the browser opens by itself). Stop it with Ctrl+C in the window.

`setup.ps1` asks before every download or system-wide install:
- Python 3.11+ missing: shows `winget install -e --id Python.Python.3.12` and asks before running it.
- Ollama missing: shows https://ollama.com/download/windows and `winget install -e --id Ollama.Ollama`, asks first.
- The model download (`qwen3:8b`, about 5.2 GB) is shown with its size and asked for.
- Python packages go into `.venv` inside this folder only.

Use `-Model qwen3:14b` to set up another model. If PowerShell refuses to run scripts, use the
`powershell -ExecutionPolicy Bypass -File ...` form shown above (it only affects that one process);
`start.bat` already does this.

Linux / macOS: `./setup.sh` then `./start.sh`.

### Check that it works offline

After setup, disconnect from the internet (turn off Wi-Fi / unplug Ethernet) and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\offline_check.ps1      # Linux/macOS: .venv/bin/python scripts/offline_check.py
```

It starts the app on a temporary data folder, sends a Direct-mode chat, runs a small Project-mode task (a 2-file
demo repo with a bug and a failing test) until the tests pass, and meanwhile records every network connection of
the app and of Ollama, failing if any of them goes to a non-loopback address. It also points `HTTP(S)_PROXY` at a
dead local port so an accidental outbound call would fail. It prints PASS or FAIL. Run it once while online and
once unplugged: the unplugged run is the real proof. Ollama makes no network calls unless you pull a model.

## Modes

**Direct** - normal chat. Answers stream as they are written; optional "thinking" for models that support it.
Upload PDF or text/Markdown files to a chat and ask about them; answers cite the file and page/section.

**Project** - give it a folder, an instruction and a test command. It plans, then works through tools (list, read,
search, edit, write files, run tests), verifies against the real test output, and repairs up to twice. The
**Live Workspace** shows the plan, each decision, file reads and edits, terminal output and the diff as it happens.

### Project mode safety model

- The task works on a **temporary copy** of your folder (`data/workspaces/<task>/`); your real folder is untouched
  while it runs. `.git`, `node_modules` and virtual environments are not copied.
- Every file path is resolved and must stay **inside the copy** (no absolute paths, no `..` escapes, symlinks skipped).
- Your test command is pre-approved. **Any other command and any file deletion pause the task** until you approve
  or deny it.
- Changes reach your folder only when you click **Apply** and confirm. Files that changed in your folder since the
  copy was made are refused instead of overwritten.
- Secrets (API keys, tokens, passwords, private keys, credentials in URLs) are **redacted** from logs, terminal
  output and tool results, and secret-looking environment variables are not passed to commands.
- This is **not an OS sandbox**: an approved command runs with your user's permissions. Approve only commands you
  understand. Picking your home folder, a drive root or the app's own folder is refused.

## Privacy

- Chats, uploaded documents, settings and project tasks are stored in `data/` in this folder (gitignored).
  Delete a chat in the UI to remove its messages and files; delete `data/` to remove everything.
- The app binds to **127.0.0.1** (this computer only) and rejects requests for other host names (DNS-rebinding
  protection). Binding to another interface prints a warning.
- The app talks only to Ollama on `127.0.0.1:11434` and uses no hosted AI APIs, analytics or telemetry. The model
  is downloaded once, during setup, by Ollama.

## Models

Configured in `config/models.json`; pinned versions in `config/models.lock.json`.

| Ollama tag | Role | Approx. download | License |
|---|---|---|---|
| `qwen3:8b` | default | 5.2 GB (Q4_K_M) | Apache-2.0 |
| `qwen3:14b` | alternate (better, slower, ~9.3 GB) | 9.3 GB (Q4_K_M) | Apache-2.0 |
| `mistral-nemo:12b` | alternate | 7.1 GB | Apache-2.0 |
| `llama3.1:8b` | alternate | 4.9 GB (Q4_K_M) | Llama 3.1 Community License: attribution ("Built with Llama"), acceptable-use policy, and a separate license needed above 700M monthly active users |
| Qwen3.5 4B / 9B | future upgrade candidates | - | Apache-2.0 |

**License facts must be re-verified on each model card before commercial use or redistribution.** Apache-2.0
allows commercial use; if you redistribute the weights (or a fine-tuned derivative) you must include the license
and any NOTICE file and mark modifications. Using the model locally does not redistribute it.

### Pinned versions

Ollama pulls by **tag** (`qwen3:8b`), and a publisher can re-point a tag to new weights. `config/models.lock.json`
records the manifest **digest** that was evaluated. `scripts/fetch_model.py` (run by setup) compares the installed
model with it; `start` runs the same check without downloading.

- No digest recorded yet (the case in a fresh checkout): setup offers to record it (`--record`). Commit the
  updated lock file so later setups can detect drift.
- Mismatch: setup stops with an explanation. Accept the new weights with
  `python scripts/fetch_model.py qwen3:8b --accept-new`, then **re-run the evaluation**.
- Honest limitation: the digest check **detects** drift; it cannot download an old digest, because Ollama only pulls
  by tag. To keep a known-good copy before pulling again: `ollama cp qwen3:8b qwen3:8b-pinned`.
- `python scripts/record_model.py` re-records the digest plus `ollama show` details (parameter count,
  quantization, context length, template and license hashes) into the lock file.

### Switching or upgrading the model

1. Add an entry to `config/models.json` (copy an existing one; set `ollama_tag`, `num_ctx`, sampling, license).
2. `.\setup.ps1 -Model <tag>` (or `python scripts/fetch_model.py <tag> --record`).
3. Pick it in **Settings**. The interface never needs rebuilding.
4. Evaluate it before relying on it (below). A GGUF file without Ollama works too via the `local-gguf` entry
   (needs `pip install llama-cpp-python` with CUDA).

## Evaluation

See `eval/README.md`. In short: `python eval/run_all.py --models qwen3:8b,qwen3:14b,mistral-nemo:12b` runs the
Direct-mode cases (EN + AR), tool-calling cases, Project-mode tasks and VRAM/speed measurements, with
temperature 0 and a fixed seed, and writes a report with a recommendation under `eval/results/`.

### Measured results

**Not yet measured.** To be filled in after running the evaluation on the RTX 5070 Ti.

| Model | Direct correctness | Unnecessary refusals | Project tasks passed | Tokens/s | VRAM | Digest |
|---|---|---|---|---|---|---|
| qwen3:8b | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet recorded |
| qwen3:14b | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet recorded |
| mistral-nemo:12b | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | not yet recorded |

Offline check result on the target PC: **not yet run.**

## Fine-tuning

Optional QLoRA workflow in `finetune/README.md`. Not run: training starts only after you provide approved
examples for one specific, measured behavior gap. Adapters are kept out of Git (`finetune/out/`, or a private
Hugging Face repo).

## Training a model from scratch

A separate experiment plan (small 25M-125M EN+AR model, compute and data estimates, honest capability
expectations) is in `from_scratch/PLAN.md`. It is not part of the app.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Ollama is not reachable" | Open the Ollama app, or run `ollama serve`. `start.ps1` tries to start it hidden. Check `ollama --version`. |
| "Model ... is not downloaded yet" | Run `.\setup.ps1` (or `ollama pull qwen3:8b`, then `python scripts/fetch_model.py --record`). |
| Digest mismatch warning | The tag moved upstream. See "Pinned versions" above. |
| "Port 8765 is used by another program" | Another program uses it: `.\start.ps1 -Port 8766`. If My AI is already running, start opens it instead. |
| Very slow answers / GPU not used | Run `ollama ps` while it answers: the PROCESSOR column should say `100% GPU`. `CPU` or a CPU/GPU split means the model or context does not fit in VRAM or the NVIDIA driver is old: update the driver, close other GPU-heavy apps, lower `num_ctx` in `config/models.json`, or use a smaller model. |
| "running scripts is disabled on this system" | Use `powershell -ExecutionPolicy Bypass -File .\start.ps1`, or double-click `start.bat`. |
| Setup cannot find Python after installing it | Open a new PowerShell window and run setup again (PATH is read at window start). |
| Offline check FAIL on "only loopback connections" | It lists the process and remote address. Something in the app or Ollama made an outbound connection: please report it. |

## Layout

```
app/                 FastAPI backend + web UI (python -m app)
config/              models.json (registry), models.lock.json (pinned digests), settings.default.json
scripts/             fetch_model.py, record_model.py, offline_check.py/.ps1, shared helpers
eval/                evaluation harness (eval/README.md)
finetune/            optional QLoRA workflow (finetune/README.md)
from_scratch/        separate from-scratch training plan
setup.ps1 / setup.sh one-time setup;  start.ps1 / start.bat / start.sh  launch
data/                your chats, documents, settings, tasks (local, gitignored)
```

Third-party licenses: `THIRD_PARTY_NOTICES.md`.
