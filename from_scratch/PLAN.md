# Experiment plan: a small English + Arabic model trained from random weights

Separate from the main app. This is a learning experiment, not a replacement for the 8B assistant. Nothing here
has been run; every number is an estimate with its assumptions stated.

## Bottom line first

A 25M-125M parameter model trained on one RTX 5070 Ti in hours to a day will produce fluent-looking short text,
get facts wrong constantly, follow instructions poorly even after supervised fine-tuning, and be noticeably worse
in Arabic than English. It will be **far weaker than Qwen3-8B** (roughly GPT-2-small class at best for the 125M
model). Do it to understand tokenizers, scaling and training dynamics, not to get a better assistant.

## Architecture options

GPT-style decoder-only transformer: RoPE, RMSNorm, SwiGLU MLP, tied input/output embeddings, context 1024
(2048 later), bf16 with SDPA/flash attention, `torch.compile`.

| Size | d_model | layers | heads | vocab | embedding params | non-embedding params | total (approx.) |
|---|---|---|---|---|---|---|---|
| ~25M | 384 | 6 | 6 | 32k | 12.3M | ~11M | ~23M |
| ~50M | 512 | 8 | 8 | 32k | 16.4M | ~25M | ~42M |
| ~125M | 768 | 12 | 12 | 32k | 24.6M | ~85M | ~110M |

(non-embedding params ~ 12 x layers x d_model^2 with a standard MLP ratio). At small sizes the embedding table is a
large share of the model, which is one reason to keep the vocabulary at 32k rather than 64k+.

Code base: a minimal nanoGPT-style trainer, or Hugging Face `LlamaConfig` + `Trainer` (easier export to GGUF for
Ollama/llama.cpp later). Keep it in this folder with its own `requirements.txt`; not in `app/`.

## Tokenizer (EN + AR)

- Train a SentencePiece **unigram** or byte-level **BPE** tokenizer, vocab 32k, byte fallback on, on a **balanced**
  sample (e.g. 50% English / 50% Arabic text, a few GB). If trained on the natural mix, Arabic gets split into many
  more tokens per word, which makes the model weaker and slower in Arabic.
- Normalization decisions (write them down): NFKC; keep Arabic diacritics in the text but do not require them;
  remove tatweel; keep both Western and Arabic-Indic digits.
- Measure **fertility** (tokens per word) on held-out EN and AR text; target similar values for both languages.
  Compare with the Qwen3 tokenizer as a reference.

## Data needs

Chinchilla-optimal is roughly **20 tokens per parameter**: 25M -> ~0.5B tokens, 50M -> ~1B, 125M -> ~2.5B.
Small models keep improving well beyond that (training 5-20x longer is common when inference cost matters);
compute grows linearly with tokens.

Storage: token ids as uint16 (vocab < 65,536) = 2 bytes/token, so 2.5B tokens is ~5 GB on disk, plus the raw text.

Open corpora (licenses as understood when writing; **verify each license and its terms of use before
downloading or redistributing anything**):

| Corpus | Languages | License (verify) | Notes |
|---|---|---|---|
| FineWeb / FineWeb-Edu (HuggingFaceFW) | EN | ODC-By 1.0 (+ Common Crawl terms) | high-quality filtered web; Edu subset is better per token |
| FineWeb-2 (HuggingFaceFW) | AR (arb_Arab) and many more | ODC-By 1.0 (+ Common Crawl terms) | main source for Arabic web text |
| Wikipedia dumps | EN, AR | CC BY-SA 4.0 / GFDL | small but clean; share-alike applies to redistributed text |
| CulturaX | EN, AR | inherits mC4 (ODC-By) and OSCAR terms | multilingual, cleaned; check per-source terms |
| TinyStories | EN | CDLA-Sharing-1.0 | synthetic simple stories; good for the 25M model sanity run |
| UN Parallel Corpus | EN-AR parallel | UN terms of use | formal register; useful for bilingual alignment |

Mixture for the main run: e.g. 55% English (FineWeb-Edu), 40% Arabic (FineWeb-2 + Wikipedia), 5% parallel /
code. Deduplicate (MinHash), filter by language ID, and **remove any text overlapping the eval sets**.

## Compute estimate on one RTX 5070 Ti

Assumptions:
- training FLOPs ~ **6 x N x D** (N = parameters, D = tokens); attention adds ~10-20% at these sizes, ignored;
- RTX 5070 Ti dense bf16 tensor throughput **~88 TFLOPS (estimate)**: derived from NVIDIA's published "AI TOPS"
  figure (1,406, FP4 with sparsity) by halving for dense, then for FP8, FP16, and again for FP32 accumulation on
  GeForce cards. Not measured;
- realistic model FLOPs utilization (MFU) **30-40%**, i.e. ~26-35 TFLOPS effective. Small models often get less
  (kernel launch and data-loader overhead), so expect the low end or below for the 25M model.

| Model | Tokens (20/param) | FLOPs (6ND) | Time at 35 TFLOPS | Time at 26 TFLOPS |
|---|---|---|---|---|
| 25M | 0.5B | 7.5e16 | ~0.6 h | ~0.8 h (realistically 1-2 h) |
| 50M | 1.0B | 3.0e17 | ~2.4 h | ~3.2 h |
| 125M | 2.5B | 1.9e18 | ~15 h | ~20 h |
| 125M, 10B tokens (4x Chinchilla) | 10B | 7.5e18 | ~60 h | ~80 h |

Memory is not the constraint at these sizes (a 125M model with AdamW state is ~2 GB; batch size is chosen for
throughput). Measure actual tokens/s in the first 10 minutes and redo this table with the measured number.

## Steps

1. Tokenizer: collect a balanced sample, train, measure fertility, freeze it (version + hash).
2. Data: download, filter, deduplicate, decontaminate against eval sets, tokenize to uint16 shards; record hashes.
3. Sanity run: 25M on TinyStories + some Arabic for ~1 hour; loss must fall smoothly; generate samples.
4. Main run: 125M on the mixture, cosine schedule, checkpoints every ~30 min, fixed seed, log tokens/s and MFU.
5. Optional: small SFT on approved instruction data (same approval rules as `finetune/data/README.md`).
6. Optional: export to GGUF and load in Ollama / llama.cpp to try it in the app (add an entry to `config/models.json`).

## Evaluation plan

- Validation loss / perplexity on held-out EN and AR text, reported separately (never mix the languages in one number).
- Tokenizer fertility EN vs AR.
- Zero-shot benchmarks with lm-evaluation-harness: HellaSwag, ARC-Easy, PIQA (EN); Arabic sets such as
  ArabicMMLU / AlGhafa. Expect results near chance on the knowledge-heavy ones; report them anyway.
- Baselines at similar size: GPT-2 small (124M) and Pythia-160M on the English tasks.
- Qualitative: 20 fixed prompts per language, sampled at temperature 0.7, compared across checkpoints.
- If SFT is done: run a handful of `eval/direct_cases.jsonl` prompts for illustration only, side by side with
  Qwen3-8B, to make the capability gap concrete.
