# Fine-tuning (optional QLoRA workflow)

**Status: not run.** Nothing here has been executed on the GPU PC yet. `train_qlora.py` is syntax-checked and its
data gate is tested, but the training path is **untested until it runs on the RTX 5070 Ti**. Treat every VRAM and
time figure below as an estimate.

Training only starts when **both** exist:
1. a specific target behavior, written into `config.yaml` (`target_behavior`), and
2. approved examples for it that pass `validate_data.py`.

## When to fine-tune (and when not to)

Fine-tune only for a **specific, measured behavior gap** that prompting cannot fix, for example "answers in Arabic
switch to English mid-answer in 20% of held-out cases" or "always asks a clarifying question instead of answering".

Try these first, they are cheaper and reversible:
- the system prompt / custom instructions (Settings),
- a different or larger model (`qwen3:14b`),
- documents attached to the chat for knowledge (fine-tuning is a poor way to add facts).

Measure the gap first with the evaluation harness (`eval/README.md`) and record the baseline numbers. If you cannot
state the gap as a number on held-out cases, don't train.

## End-to-end steps on the RTX 5070 Ti (16 GB, Blackwell)

1. **Separate environment.** Don't install training libraries into the app's `.venv`.
   ```powershell
   py -3.12 -m venv .venv-train
   .venv-train\Scripts\activate
   pip install torch --index-url https://download.pytorch.org/whl/cu128   # check pytorch.org for the current command
   python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.get_arch_list())"
   pip install -r finetune\requirements-train.txt
   ```
   Blackwell (RTX 50xx, compute capability 12.0 / `sm_120`) needs a PyTorch build for **CUDA 12.8 or newer**; the
   arch list must include `sm_120`. Older builds fail with "no kernel image is available". bitsandbytes also needs a
   recent release with Blackwell support. Native Windows works for transformers+peft+bitsandbytes in recent versions;
   if a library refuses to install or run on Windows, WSL2 (Ubuntu) with the NVIDIA WSL driver is the fallback.
   **Recommended stacks:** [Unsloth](https://github.com/unslothai/unsloth) (faster, less VRAM; follow its own
   Windows/Blackwell install guide) or transformers + peft + bitsandbytes (the default path in `train_qlora.py`).
   `backend: auto` uses Unsloth when it is installed.

2. **Write the data.** Approved training rows in `finetune/data/approved/*.jsonl`, held-out rows in
   `finetune/data/heldout/*.jsonl`, both in the format described in `finetune/data/README.md`. Write held-out
   cases independently (not paraphrases of training rows). A few hundred good examples is a typical start for one
   narrow behavior; aim for at least 30-50 held-out rows so a difference is measurable.

3. **Validate.**
   ```powershell
   .venv\Scripts\python finetune\validate_data.py
   ```
   Checks schema, refuses unapproved rows and the FORMAT EXAMPLE rows, drops exact duplicates, and fails on any
   overlap (exact or near-duplicate, word 3-gram Jaccard >= 0.6) between train and held-out data and between train
   and `eval/direct_cases.jsonl`. On success it writes `finetune/out/validated/train.jsonl` and `manifest.json`
   with file hashes. If any data file changes afterwards, training refuses until you validate again.

4. **Configure.** Edit `finetune/config.yaml`: set `target_behavior` (must equal the rows' `behavior`), pin
   `base_revision` to a commit SHA of `Qwen/Qwen3-8B` on Hugging Face, adjust hyperparameters if needed. Check the
   gate without loading a model:
   ```powershell
   python finetune\train_qlora.py --config finetune\config.yaml --dry-run
   ```

5. **Train.**
   ```powershell
   python finetune\train_qlora.py --config finetune\config.yaml
   ```
   QLoRA: base weights frozen in 4-bit NF4, LoRA adapters (r=16 on all attention + MLP projections) trained in
   bf16, loss only on the final assistant message. **Estimate:** Qwen3-8B in 4-bit takes roughly 6-7 GB (the
   embedding and output layers stay in 16-bit), plus adapters, optimizer state and activations; with batch 1-2,
   sequence length 2048 and gradient checkpointing this should fit in 16 GB. Run time for a few hundred examples
   should be minutes to about an hour (estimate). If you hit out-of-memory: batch 1, `max_seq_length: 1024`, or
   Unsloth. The run writes `finetune/out/<run_name>-<timestamp>/adapter/` and `run_metadata.json` (base model and
   resolved revision, data hashes, all hyperparameters, seed, library versions, loss history, peak VRAM).
   The base model download (~16 GB in bf16 from Hugging Face) is cached in your HF cache, not in the repo.

6. **Serve the adapter through Ollama** (pick one; both are version-dependent - verify against the current
   llama.cpp and Ollama docs before relying on them):

   **a) LoRA adapter on top of the base (smaller, quick to try).**
   ```powershell
   git clone https://github.com/ggml-org/llama.cpp ..\llama.cpp
   pip install -r ..\llama.cpp\requirements.txt
   # --base: a local folder with the same HF base model the adapter was trained on
   python ..\llama.cpp\convert_lora_to_gguf.py --base <path-to-Qwen3-8B-hf> --outtype f16 `
          --outfile finetune\out\<run>\adapter.gguf finetune\out\<run>\adapter
   ```
   `finetune\out\<run>\Modelfile`:
   ```
   FROM qwen3:8b
   ADAPTER ./adapter.gguf
   ```
   ```powershell
   ollama create myai-qwen3-8b-lora -f finetune\out\<run>\Modelfile
   ```
   The adapter was trained against a 4-bit NF4 base; `qwen3:8b` in Ollama is a Q4_K_M GGUF. Ollama's docs warn
   that adapters work best on the same (ideally non-quantized) base they were trained on, so quality may differ from
   what you saw in training. That is exactly what step 7 measures.
   Flags of `convert_lora_to_gguf.py` (`--base`, `--base-model-id`, `--outtype`) and Ollama's support for adapters
   per architecture change between versions: **verify**.

   **b) Merge, then quantize (one self-contained model).** Merge the adapter into the bf16 base with
   `peft` (`PeftModel.from_pretrained(base, adapter).merge_and_unload()`, on CPU this needs ~20 GB+ RAM), save it,
   convert with `llama.cpp/convert_hf_to_gguf.py --outtype bf16`, quantize with `llama-quantize ... Q4_K_M`, then a
   Modelfile with `FROM ./merged-Q4_K_M.gguf` plus the `TEMPLATE`, `PARAMETER` and `SYSTEM` lines copied from
   `ollama show qwen3:8b --modelfile` (without the template the chat format breaks). **Verify** the converter flags
   for your llama.cpp version.

   To use it in the app, add an entry to `config/models.json` (e.g. `"myai-qwen3-8b-lora"` with
   `"ollama_tag": "myai-qwen3-8b-lora"`) and pick it in Settings. The app's llama.cpp backend can also load a
   GGUF LoRA directly (`llama_cpp.lora_path` in settings) with a local GGUF base.

7. **Evaluate base vs adapter with identical settings.**
   ```powershell
   .venv\Scripts\python finetune\compare.py --base qwen3:8b --adapter myai-qwen3-8b-lora
   ```
   Same held-out prompts, temperature 0, fixed seed, same `num_ctx` / `num_predict` / `top_k` / `top_p` and the same
   `think` setting for both. Rows with an eval-style `rubric` are scored with `eval/score.py`; others by similarity
   to the approved reference answer (a rough signal - read the side-by-side `report.md`). Then re-run the general
   evaluation (`eval/README.md`) on the adapter model too, to check nothing else regressed (language, refusals,
   Project mode tool use). Keep the adapter only if the target gap closed and nothing important got worse.

## Where outputs go

- Everything is written under `finetune/out/` (gitignored): validated data, checkpoints, adapters, GGUF files,
  comparison reports.
- **Adapters and weights never go into Git.** To share or back up an adapter, publish it to a **private** Hugging
  Face repository (`huggingface-cli upload <you>/<private-repo> finetune/out/<run>/adapter --private`), together
  with `run_metadata.json`. Note the base model's license (Qwen3: Apache-2.0 - keep the license and NOTICE when
  redistributing; re-check the model card).
- `finetune/data/approved/` is gitignored (only `.gitkeep` is tracked). Keep held-out data private too.

## Files

| File | Purpose |
|---|---|
| `config.yaml` | Training config (target behavior, base model + revision, QLoRA/LoRA/training hyperparameters) |
| `validate_data.py` | Schema, approval, dedupe and leakage checks; writes the manifest the trainer requires |
| `train_qlora.py` | QLoRA training (Unsloth or transformers+peft+bitsandbytes); refuses without validated data |
| `compare.py` | Base vs adapter on held-out rows via Ollama with identical settings; writes a diff report |
| `requirements-train.txt` | Training dependencies (separate venv) |
| `data/README.md` | Data format and approval rules; `data/example.format.jsonl` has 3 FORMAT EXAMPLES (not training data) |
