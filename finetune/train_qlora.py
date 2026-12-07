#!/usr/bin/env python3
"""QLoRA fine-tuning of the base model on approved, validated examples. UNTESTED until run on the GPU PC.

  python finetune/train_qlora.py --config finetune/config.yaml --dry-run   # checks config + data gate only
  python finetune/train_qlora.py --config finetune/config.yaml             # trains (needs CUDA + requirements-train.txt)

Refuses to run unless
  - config.target_behavior names one specific behavior, and every training row has that behavior;
  - finetune/validate_data.py passed and its manifest still matches the data (no edits after validation);
  - a CUDA GPU is available (and, on Blackwell / RTX 50xx, PyTorch was built for CUDA 12.8+).
Saves the LoRA adapter plus run_metadata.json (base model + resolved revision, data hashes, hyperparameters, seed,
library versions, loss history) under finetune/out/<run_name>-<timestamp>/ (gitignored).

Heavy libraries (torch, transformers, peft, bitsandbytes, unsloth) are imported only when training starts, so this
file imports and --dry-run works without them.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))


class Refused(SystemExit):
    def __init__(self, msg: str):
        super().__init__(f"REFUSED: {msg}")


# ----------------------------------------------------------------------------- config + gate
def load_config(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    try:
        import yaml
    except ImportError:
        raise SystemExit("PyYAML is needed to read YAML configs: pip install pyyaml (or use a .json config).")
    return yaml.safe_load(text)


def _p(rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p


def gate(cfg: dict) -> tuple[dict, list[dict]]:
    """The data gate. Returns (manifest, rows) or raises Refused."""
    import validate_data as vd

    target = str(cfg.get("target_behavior") or "").strip()
    if not target:
        raise Refused("config.target_behavior is empty. Fine-tune only for one specific, measured behavior gap "
                      "(see finetune/README.md).")
    vdir = _p(cfg.get("data", {}).get("validated_dir", "finetune/out/validated"))
    ok, reason, manifest = vd.verify_manifest(vdir)
    if not ok:
        raise Refused(reason)
    rows = [json.loads(l) for l in (vdir / manifest["train_file"]).read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in rows:
        if not str(r.get("approved_by", "")).strip() or r.get("_format_example") or r.get("split") != "train":
            raise Refused(f"row {r.get('id')} is not an approved train row.")
    other = sorted({r.get("behavior") for r in rows} - {target})
    if other and not cfg.get("allow_mixed_behaviors"):
        raise Refused(f"rows with other behaviors {other}; target_behavior is '{target}'. "
                      f"Remove them or set allow_mixed_behaviors: true deliberately.")
    if not any(r.get("behavior") == target for r in rows):
        raise Refused(f"no rows have behavior '{target}'.")
    return manifest, rows


def check_gpu():
    try:
        import torch
    except ImportError:
        raise Refused("PyTorch is not installed. Use a separate venv and install finetune/requirements-train.txt "
                      "(CUDA 12.8+ build for RTX 50xx).")
    if not torch.cuda.is_available():
        raise Refused("no CUDA GPU visible to PyTorch. Install a CUDA build of PyTorch (see requirements-train.txt).")
    major, minor = torch.cuda.get_device_capability(0)
    name = torch.cuda.get_device_name(0)
    cuda = torch.version.cuda or "0"
    if major >= 12:  # Blackwell consumer GPUs (RTX 50xx) report compute capability 12.x
        cuda_ver = tuple(int(x) for x in cuda.split(".")[:2])
        if cuda_ver < (12, 8) or f"sm_{major}{minor}" not in " ".join(torch.cuda.get_arch_list()):
            raise Refused(f"{name} (sm_{major}{minor}) needs a PyTorch build for CUDA 12.8+ with sm_{major}{minor} "
                          f"kernels; this one is CUDA {cuda}, arch list {torch.cuda.get_arch_list()}.")
    bf16 = torch.cuda.is_bf16_supported()
    if not bf16:  # e.g. T4, RTX 20xx: train in fp16 mixed precision with fp32 LoRA weights instead
        print(f"NOTE: {name} has no bf16 support; using fp16 mixed precision.")
    return {"gpu": name, "capability": f"{major}.{minor}", "torch_cuda": cuda, "bf16": bf16,
            "vram_gb": round(torch.cuda.get_device_properties(0).total_memory / 2**30, 1)}


def resolve_revision(model_id: str, revision: str) -> str:
    try:
        from huggingface_hub import HfApi
        return HfApi().model_info(model_id, revision=revision).sha or revision
    except Exception as e:
        print(f"NOTE: could not resolve {model_id}@{revision} on the Hub ({type(e).__name__}); recording '{revision}'.")
        return revision


def versions() -> dict:
    out = {"python": platform.python_version(), "platform": platform.platform()}
    for mod in ("torch", "transformers", "peft", "bitsandbytes", "accelerate", "unsloth", "trl"):
        try:
            out[mod] = __import__(mod).__version__
        except Exception:
            pass
    try:
        out["repo_commit"] = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                                            timeout=5).stdout.strip() or None
    except Exception:
        out["repo_commit"] = None
    return out


# ----------------------------------------------------------------------------- data
def _ids(x) -> list:
    """apply_chat_template(tokenize=True) returns a list in transformers 4.x, a BatchEncoding in some later versions."""
    if hasattr(x, "keys") and "input_ids" in x:
        x = x["input_ids"]
    return list(x)


def tokenize_rows(tok, rows: list[dict], max_len: int, tmpl_kwargs: dict, train_on: str) -> list[dict]:
    """Chat-template each row; loss only on the final assistant message (labels -100 elsewhere)."""
    feats, truncated = [], 0
    for r in rows:
        msgs = r["messages"]
        full = _ids(tok.apply_chat_template(msgs, tokenize=True, add_generation_prompt=False, **tmpl_kwargs))
        if train_on == "all":
            prefix_len = 0
        else:
            prompt = _ids(tok.apply_chat_template(msgs[:-1], tokenize=True, add_generation_prompt=True, **tmpl_kwargs))
            # Templates can render earlier turns slightly differently; use the longest common prefix.
            prefix_len = 0
            for a, b in zip(prompt, full):
                if a != b:
                    break
                prefix_len += 1
        if len(full) > max_len:
            truncated += 1
            full = full[:max_len]
        labels = [-100] * min(prefix_len, len(full)) + list(full[prefix_len:])
        if all(x == -100 for x in labels):
            print(f"WARNING: row {r['id']} has no answer tokens left after truncation; skipped.")
            continue
        feats.append({"input_ids": list(full), "attention_mask": [1] * len(full), "labels": labels})
    if truncated:
        print(f"WARNING: {truncated} row(s) longer than max_seq_length={max_len} were truncated.")
    return feats


# ----------------------------------------------------------------------------- training
def load_model(cfg: dict, revision: str, bf16: bool = True):
    q, lc = cfg["quantization"], cfg["lora"]
    max_len = int(cfg["data"]["max_seq_length"])
    use_unsloth = False
    if cfg.get("backend", "auto") in ("auto", "unsloth"):
        try:
            import unsloth  # noqa: F401  (must be imported before transformers to patch it)
            use_unsloth = True
        except ImportError:
            if cfg.get("backend") == "unsloth":
                raise SystemExit("backend: unsloth but Unsloth is not installed.")
    if use_unsloth:
        from unsloth import FastLanguageModel
        model, tok = FastLanguageModel.from_pretrained(model_name=cfg["base_model"], revision=revision,
                                                       max_seq_length=max_len, load_in_4bit=q["load_in_4bit"], dtype=None)
        model = FastLanguageModel.get_peft_model(
            model, r=lc["r"], lora_alpha=lc["alpha"], lora_dropout=lc["dropout"], target_modules=lc["target_modules"],
            bias="none", use_gradient_checkpointing="unsloth" if cfg["training"].get("gradient_checkpointing") else False,
            random_state=cfg["training"]["seed"])
        return model, tok, "unsloth"

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    dtype = torch.bfloat16 if bf16 else torch.float16
    use_gc = bool(cfg["training"].get("gradient_checkpointing"))
    tok = AutoTokenizer.from_pretrained(cfg["base_model"], revision=revision)
    kw = dict(revision=revision, torch_dtype=dtype, device_map={"": 0}, attn_implementation="sdpa")
    if q.get("load_in_4bit"):
        # QLoRA: frozen 4-bit base. Only this path needs bitsandbytes.
        from peft import prepare_model_for_kbit_training
        from transformers import BitsAndBytesConfig
        compute = getattr(torch, q.get("bnb_4bit_compute_dtype", "bfloat16"))
        if compute == torch.bfloat16 and not bf16:
            compute = torch.float16
        kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type=q["bnb_4bit_quant_type"],
                                                       bnb_4bit_use_double_quant=q["bnb_4bit_use_double_quant"],
                                                       bnb_4bit_compute_dtype=compute)
        model = AutoModelForCausalLM.from_pretrained(cfg["base_model"], **kw)
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=use_gc,
                                                gradient_checkpointing_kwargs={"use_reentrant": False})
        backend = "transformers+peft+bitsandbytes"
    else:
        # Plain LoRA on a 16-bit base (the small Studio models). Don't use prepare_model_for_kbit_training here:
        # it casts every non-quantized weight to fp32, roughly doubling memory.
        model = AutoModelForCausalLM.from_pretrained(cfg["base_model"], **kw)
        if use_gc:
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
            model.enable_input_require_grads()
        backend = "transformers+peft"
    model = get_peft_model(model, LoraConfig(r=lc["r"], lora_alpha=lc["alpha"], lora_dropout=lc["dropout"],
                                             target_modules=lc["target_modules"], bias="none", task_type="CAUSAL_LM"))
    if not bf16:  # fp16 mixed precision needs fp32 trainable weights (the grad scaler refuses fp16 gradients)
        for p in model.parameters():
            if p.requires_grad:
                p.data = p.data.float()
    return model, tok, backend


def train(cfg: dict, manifest: dict, rows: list[dict], out_dir: Path, gpu: dict):
    import torch
    from transformers import DataCollatorForSeq2Seq, Trainer, TrainingArguments, set_seed

    t = cfg["training"]
    set_seed(int(t["seed"]))
    revision = resolve_revision(cfg["base_model"], str(cfg.get("base_revision", "main")))
    bf16 = bool(gpu.get("bf16", True))
    model, tok, backend = load_model(cfg, revision, bf16)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    feats = tokenize_rows(tok, rows, int(cfg["data"]["max_seq_length"]), cfg["data"].get("chat_template_kwargs") or {},
                          cfg["data"].get("train_on", "last_assistant"))
    if not feats:
        raise Refused("no usable training rows after tokenization.")
    model.print_trainable_parameters()

    args = TrainingArguments(
        output_dir=str(out_dir / "checkpoints"), seed=int(t["seed"]), data_seed=int(t["seed"]),
        num_train_epochs=float(t["epochs"]), per_device_train_batch_size=int(t["per_device_batch_size"]),
        gradient_accumulation_steps=int(t["gradient_accumulation_steps"]), learning_rate=float(t["learning_rate"]),
        lr_scheduler_type=t["lr_scheduler"], warmup_ratio=float(t["warmup_ratio"]), weight_decay=float(t["weight_decay"]),
        max_grad_norm=float(t["max_grad_norm"]), optim=t["optim"], logging_steps=int(t["logging_steps"]),
        bf16=bf16, fp16=not bf16, save_strategy="epoch", save_total_limit=1, report_to="none",
        gradient_checkpointing=bool(t.get("gradient_checkpointing")) and backend != "unsloth",
        gradient_checkpointing_kwargs={"use_reentrant": False}, remove_unused_columns=False)
    trainer = Trainer(model=model, args=args, train_dataset=feats,
                      data_collator=DataCollatorForSeq2Seq(tok, padding=True, label_pad_token_id=-100))
    started = dt.datetime.now(dt.timezone.utc)
    torch.cuda.reset_peak_memory_stats()
    result = trainer.train()
    adapter_dir = out_dir / "adapter"
    model.save_pretrained(str(adapter_dir))
    tok.save_pretrained(str(adapter_dir))
    meta = {
        "run_name": cfg["run_name"], "target_behavior": cfg["target_behavior"], "backend": backend,
        "base_model": cfg["base_model"], "base_revision_requested": cfg.get("base_revision"),
        "base_revision_resolved": revision,
        "data": {"train_sha256": manifest["train_sha256"], "train_rows": len(feats), "sources": manifest["sources"],
                 "validated_at": manifest["validated_at"], "behaviors": manifest["behaviors"]},
        "config": cfg, "seed": int(t["seed"]),
        "started": started.isoformat(), "finished": dt.datetime.now(dt.timezone.utc).isoformat(),
        "train_metrics": result.metrics, "log_history": trainer.state.log_history,
        "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2), "hardware": gpu, "versions": versions(),
    }
    (out_dir / "run_metadata.json").write_text(json.dumps(meta, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"\nAdapter saved to {adapter_dir}\nMetadata: {out_dir / 'run_metadata.json'}")
    print("Next: convert + serve it (finetune/README.md), then run finetune/compare.py on the held-out set.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="QLoRA fine-tuning (untested until run on the GPU PC).")
    ap.add_argument("--config", type=Path, default=HERE / "config.yaml")
    ap.add_argument("--dry-run", action="store_true", help="Check config and the data gate; don't load any model.")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    manifest, rows = gate(cfg)
    cfg_hash = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:12]
    print(f"Data gate passed: {len(rows)} approved rows, behavior '{cfg['target_behavior']}', "
          f"train sha256 {manifest['train_sha256'][:12]}, config {cfg_hash}.")
    if a.dry_run:
        print("Dry run: not training.")
        return 0
    gpu = check_gpu()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = _p(cfg.get("output_dir", "finetune/out")) / f"{cfg['run_name']}-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=False)
    train(cfg, manifest, rows, out_dir, gpu)
    return 0


if __name__ == "__main__":
    sys.exit(main())
