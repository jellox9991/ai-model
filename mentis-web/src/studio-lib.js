// Model Studio logic: dataset validation (same rules as finetune/validate_data.py), comparison scoring,
// and generators for the training kit (JSONL, config.yaml, Colab notebook, Ollama Modelfile).
import { PRODUCT } from "./brand.js";
import { isRefusal, unsupportedSpecifics } from "./checks.js";

export const BASES = [
  { id: "Qwen2.5-1.5B-Instruct-q4f16_1-MLC", hf: "Qwen/Qwen2.5-1.5B-Instruct", label: "Qwen2.5 1.5B Instruct", license: "Apache-2.0", ollama: "qwen2.5:1.5b-instruct", conv: "qwen2", web: true, qlora: false, gpu: "Colab free T4 or any 8 GB GPU" },
  { id: "Qwen2.5-0.5B-Instruct-q4f16_1-MLC", hf: "Qwen/Qwen2.5-0.5B-Instruct", label: "Qwen2.5 0.5B Instruct", license: "Apache-2.0", ollama: "qwen2.5:0.5b-instruct", conv: "qwen2", web: true, qlora: false, gpu: "Colab free T4 or any 6 GB GPU" },
  { id: "qwen3:8b", hf: "Qwen/Qwen3-8B", label: "Qwen3 8B (local app, not browser)", license: "Apache-2.0", ollama: "qwen3:8b", conv: null, web: false, qlora: true, gpu: "16 GB GPU (QLoRA), e.g. RTX 5070 Ti" },
];
export const baseById = (id) => BASES.find((b) => b.id === id) || BASES[0];

// ---------- normalization + near-duplicate detection (mirrors finetune/validate_data.py)
export function normText(s) {
  return (s || "").normalize("NFKC").toLowerCase()
    .replace(/[ً-ٰٟـ]/g, "").replace(/[إأآٱ]/g, "ا")
    .replace(/[^\p{L}\p{N}\s]/gu, " ").replace(/\s+/g, " ").trim();
}
function grams(s, n = 3) {
  const w = normText(s).split(" ").filter(Boolean);
  if (w.length < n) return new Set([w.join(" ")]);
  const g = new Set();
  for (let i = 0; i <= w.length - n; i++) g.add(w.slice(i, i + n).join(" "));
  return g;
}
export function nearDuplicate(a, b, threshold = 0.6) {
  const na = normText(a), nb = normText(b);
  if (!na || !nb) return false;
  if (na === nb) return true;
  if ((na.length > 20 && nb.includes(na)) || (nb.length > 20 && na.includes(nb))) return true;
  const ga = grams(a), gb = grams(b);
  let inter = 0; for (const g of ga) if (gb.has(g)) inter++;
  return inter / (ga.size + gb.size - inter) >= threshold;
}

const lastUser = (r) => [...r.messages].reverse().find((m) => m.role === "user")?.content || "";

export function toRow(ex, ds) {
  const messages = [];
  if (ex.system?.trim()) messages.push({ role: "system", content: ex.system.trim() });
  messages.push({ role: "user", content: (ex.prompt || "").trim() }, { role: "assistant", content: (ex.answer || "").trim() });
  return { id: ex.id, messages, approved_by: ex.approved ? (ds.approver || "").trim() : "", approved_at: ex.approved_at || "",
    behavior: ds.behavior, split: ex.split };
}

export function validate(ds) {
  const errors = [], warnings = [];
  if (!/^[a-z0-9][a-z0-9-]{2,48}$/.test(ds.behavior || "")) errors.push("Name the one behavior to improve (letters, digits, dashes), e.g. answer-first-arabic.");
  if (!(ds.goal || "").trim()) errors.push("Describe the behavior gap you measured.");
  if (!(ds.approver || "").trim()) errors.push("Enter who approves the examples.");
  const ids = new Set(), seen = new Map();
  const usable = [];
  for (const ex of ds.examples) {
    const tag = `#${ex.id}`;
    if (ids.has(ex.id)) { errors.push(`${tag}: duplicate id.`); continue; }
    ids.add(ex.id);
    if (!ex.prompt?.trim() || !ex.answer?.trim()) { warnings.push(`${tag}: needs a question and an answer (skipped).`); continue; }
    if (!ex.approved) { warnings.push(`${tag}: not approved (skipped).`); continue; }
    const key = ex.split + "|" + normText(ex.prompt) + "|" + normText(ex.answer);
    if (seen.has(key)) { warnings.push(`${tag}: exact duplicate of #${seen.get(key)} (dropped).`); continue; }
    seen.set(key, ex.id);
    usable.push(ex);
  }
  const train = usable.filter((e) => e.split === "train"), heldout = usable.filter((e) => e.split === "heldout");
  for (const t of train) for (const h of heldout) if (nearDuplicate(t.prompt, h.prompt)) errors.push(`Leak: training #${t.id} is too close to held-out #${h.id}. Held-out questions must be new, not rephrased training ones.`);
  if (train.length < 10) errors.push(`At least 10 approved training examples are needed (have ${train.length}). 50–200 is a better start.`);
  else if (train.length < 50) warnings.push(`${train.length} training examples: enough to try, but 50–200 usually works better.`);
  if (heldout.length < 5) errors.push(`At least 5 approved held-out examples are needed to compare (have ${heldout.length}).`);
  const ar = train.filter((e) => /[؀-ۿ]/.test(e.prompt)).length;
  return { errors, warnings, train, heldout, stats: { train: train.length, heldout: heldout.length, arabic: ar, english: train.length - ar } };
}

export const jsonl = (rows) => rows.map((r) => JSON.stringify(r)).join("\n") + "\n";

// ---------- comparison scoring
function f1(a, b) {
  const ta = normText(a).split(" ").filter(Boolean), tb = normText(b).split(" ").filter(Boolean);
  if (!ta.length || !tb.length) return 0;
  const cb = new Map(); for (const t of tb) cb.set(t, (cb.get(t) || 0) + 1);
  let common = 0; for (const t of ta) if (cb.get(t) > 0) { common++; cb.set(t, cb.get(t) - 1); }
  if (!common) return 0;
  const p = common / ta.length, r = common / tb.length;
  return (2 * p * r) / (p + r);
}
export function scoreAnswer(ex, answer) {
  return { overlap: f1(answer, ex.answer), refused: isRefusal(answer) && !isRefusal(ex.answer),
    invented: unsupportedSpecifics(answer, ex.answer + " " + (ex.system || ""), ex.prompt), words: normText(answer).split(" ").filter(Boolean).length };
}
export function summarize(results) {
  const n = results.length || 1, avg = (k) => results.reduce((s, r) => s + r[k], 0) / n;
  return { n: results.length, overlap: avg("overlap"), refusals: results.filter((r) => r.refused).length,
    invented: results.filter((r) => r.invented.length).length, words: avg("words"), seconds: avg("seconds") };
}

// ---------- training kit generators
export function configYaml(ds) {
  const b = baseById(ds.base);
  return `# Generated by ${PRODUCT} Model Studio for finetune/train_qlora.py
run_name: ${ds.behavior}-${b.hf.split("/")[1].toLowerCase()}
target_behavior: "${ds.behavior}"
allow_mixed_behaviors: false
base_model: ${b.hf}
base_revision: main
backend: auto
data:
  validated_dir: finetune/out/validated
  max_seq_length: 2048
  train_on: last_assistant
  chat_template_kwargs:
    enable_thinking: false
quantization:
  load_in_4bit: ${b.qlora}
  bnb_4bit_quant_type: nf4
  bnb_4bit_use_double_quant: true
  bnb_4bit_compute_dtype: bfloat16
lora:
  r: 16
  alpha: 32
  dropout: 0.05
  target_modules: [q_proj, k_proj, v_proj, o_proj, gate_proj, up_proj, down_proj]
training:
  seed: 42
  epochs: ${ds.epochs || 3}
  per_device_batch_size: ${b.qlora ? 1 : 4}
  gradient_accumulation_steps: ${b.qlora ? 16 : 4}
  learning_rate: ${b.qlora ? "1.0e-4" : "2.0e-4"}
  lr_scheduler: cosine
  warmup_ratio: 0.05
  weight_decay: 0.0
  max_grad_norm: 1.0
  gradient_checkpointing: ${b.qlora}
  optim: ${b.qlora ? "paged_adamw_8bit" : "adamw_torch"}
  logging_steps: 5
  eval_fraction: 0.0
output_dir: finetune/out
`;
}

export function localSteps(ds) {
  return `# 1. Unzip the kit at the root of your ai-model checkout. It adds:
#      finetune/data/approved/${ds.behavior}.jsonl   (training)
#      finetune/data/heldout/${ds.behavior}.jsonl    (held-out)
#      finetune/config.yaml                          (replaces the default config)
# 2. Validate, dry-run, train (Windows PowerShell shown; on Linux/macOS use .venv-train/bin/python and / paths):
.\\.venv-train\\Scripts\\python.exe finetune\\validate_data.py
.\\.venv-train\\Scripts\\python.exe finetune\\train_qlora.py --dry-run
.\\.venv-train\\Scripts\\python.exe finetune\\train_qlora.py
# 3. Compare base vs adapter on the held-out set (see finetune/README.md for building the adapter model in Ollama):
.\\.venv-train\\Scripts\\python.exe finetune\\compare.py --base ${baseById(ds.base).ollama} --adapter ${ds.behavior}`;
}

export function modelfile(ds) {
  const b = baseById(ds.base);
  return `# Ollama Modelfile for the trained adapter. Qwen adapters must be converted to GGUF first:
#   python llama.cpp/convert_lora_to_gguf.py ./adapter --outfile adapter.gguf --base-model-id ${b.hf}
# then: ollama create ${ds.behavior} -f Modelfile   and   ollama run ${ds.behavior}
FROM ${b.ollama}
ADAPTER ./adapter.gguf
`;
}

const cell = (src, type = "code") => ({ cell_type: type, metadata: {}, source: src.trim().split("\n").map((l, i, a) => (i < a.length - 1 ? l + "\n" : l)), ...(type === "code" ? { outputs: [], execution_count: null } : {}) });

export function notebook(ds, trainRows, heldRows) {
  const b = baseById(ds.base);
  const py = JSON.stringify;
  const cells = [
    cell(`# ${PRODUCT} Model Studio — fine-tune ${b.label} for "${ds.behavior}"
Goal: ${ds.goal.replace(/\n/g, " ")}

Run the cells in order on a GPU runtime (**Runtime → Change runtime type → T4 GPU**). Your examples are embedded in this notebook; nothing is sent anywhere except the model download from Hugging Face.

Outputs: \`adapter.zip\` (LoRA adapter, PEFT safetensors) and \`comparison.json\` (base vs fine-tuned on your held-out questions). The last section optionally converts the result for use in the browser.

*Generated by ${PRODUCT}. Not tested end to end yet — report problems with the cell output.*`, "markdown"),
    cell(`!pip -q install "transformers>=4.45,<5" "peft>=0.13" "accelerate>=0.34" ${b.qlora ? '"bitsandbytes>=0.44" ' : ""}safetensors
import torch, json, time
assert torch.cuda.is_available(), "No GPU: Runtime -> Change runtime type -> T4 GPU"
print(torch.cuda.get_device_name(0))`),
    cell(`BASE = ${py(b.hf)}
BEHAVIOR = ${py(ds.behavior)}
EPOCHS = ${ds.epochs || 3}
QLORA = ${b.qlora ? "True" : "False"}
MAX_LEN = 2048
TRAIN = ${py(trainRows)}
HELDOUT = ${py(heldRows)}
print(len(TRAIN), "training rows,", len(HELDOUT), "held-out rows")`),
    cell(`from transformers import AutoTokenizer, AutoModelForCausalLM, BitsAndBytesConfig, Trainer, TrainingArguments
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training

tok = AutoTokenizer.from_pretrained(BASE)
if tok.pad_token is None:
    tok.pad_token = tok.eos_token
bf16 = torch.cuda.is_bf16_supported()
dtype = torch.bfloat16 if bf16 else torch.float16
kw = dict(torch_dtype=dtype, device_map="auto")
if QLORA:
    kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                   bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=dtype)
model = AutoModelForCausalLM.from_pretrained(BASE, **kw)
if QLORA:
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
for p in model.parameters():          # keep trainable LoRA weights in fp32 (needed for fp16 mixed precision)
    if p.requires_grad:
        p.data = p.data.float()
model.print_trainable_parameters()

def tmpl(msgs, gen):
    try:
        return tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=gen, enable_thinking=False)
    except TypeError:
        return tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=gen)

def encode(row):
    msgs = row["messages"]
    prompt, full = tmpl(msgs[:-1], True), tmpl(msgs, False)
    assert full.startswith(prompt), "chat template is not prefix-stable"
    p = tok(prompt, add_special_tokens=False)["input_ids"]
    f = tok(full, add_special_tokens=False)["input_ids"]
    if f[:len(p)] != p:
        raise ValueError(f"Training row {row['id']}: prompt tokens are not a prefix of the full chat")
    if len(f) <= len(p):
        raise ValueError(f"Training row {row['id']}: no answer tokens to train on")
    if len(f) > MAX_LEN:
        raise ValueError(f"Training row {row['id']}: {len(f)} tokens exceeds the {MAX_LEN}-token limit; shorten this example")
    return {"input_ids": f, "labels": [-100] * len(p) + f[len(p):]}   # loss only on the answer

data = [encode(r) for r in TRAIN]

def collate(batch):
    n = max(len(x["input_ids"]) for x in batch)
    pad = lambda seq, v: seq + [v] * (n - len(seq))
    return {"input_ids": torch.tensor([pad(x["input_ids"], tok.pad_token_id) for x in batch]),
            "labels": torch.tensor([pad(x["labels"], -100) for x in batch]),
            "attention_mask": torch.tensor([pad([1] * len(x["input_ids"]), 0) for x in batch])}`),
    cell(`args = TrainingArguments(output_dir="out", num_train_epochs=EPOCHS,
    per_device_train_batch_size=1 if QLORA else 4, gradient_accumulation_steps=16 if QLORA else 4,
    learning_rate=1e-4 if QLORA else 2e-4, lr_scheduler_type="cosine", warmup_ratio=0.05, logging_steps=5,
    save_strategy="no", report_to=[], seed=42, bf16=bf16, fp16=not bf16, gradient_checkpointing=QLORA,
    optim="paged_adamw_8bit" if QLORA else "adamw_torch", remove_unused_columns=False)
t0 = time.time()
Trainer(model=model, args=args, train_dataset=data, data_collator=collate).train()
print(f"trained in {time.time() - t0:.0f} s")
model.save_pretrained("adapter")
!cd adapter && zip -q -r ../adapter.zip . && cd .. && ls -la adapter.zip`),
    cell(`## Compare with the original on your held-out questions`, "markdown"),
    cell(`model.eval()
def answer(msgs, use_adapter):
    ids = tok(tmpl(msgs, True), return_tensors="pt", add_special_tokens=False).to(model.device)
    ctx = torch.no_grad()
    with ctx:
        if use_adapter:
            out = model.generate(**ids, max_new_tokens=400, do_sample=False)
        else:
            with model.disable_adapter():
                out = model.generate(**ids, max_new_tokens=400, do_sample=False)
    return tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True).strip()

rows = []
for r in HELDOUT:
    msgs = r["messages"][:-1]
    rows.append({"id": r["id"], "question": msgs[-1]["content"], "reference": r["messages"][-1]["content"],
                 "base": answer(msgs, False), "tuned": answer(msgs, True)})
    print("Q:", rows[-1]["question"], "\\n  base :", rows[-1]["base"][:200], "\\n  tuned:", rows[-1]["tuned"][:200], "\\n")
json.dump({"behavior": BEHAVIOR, "base_model": BASE, "results": rows}, open("comparison.json", "w"), ensure_ascii=False, indent=1)
from google.colab import files
files.download("adapter.zip"); files.download("comparison.json")`),
    cell(`## Optional: use the fine-tuned model in the browser (${PRODUCT} Compare / your assistant)
${b.web ? `This merges the adapter, converts it to WebLLM's format with \`q4f16_1\` quantization, and uploads it to **your** Hugging Face model repo. It needs a Hugging Face write token (create one at huggingface.co/settings/tokens). The merged weights are a derivative of ${b.hf} (${b.license}); keep its license file. Experimental: MLC wheel names change over time.` : "Not available for this base model: it is too large for in-browser use. Use the adapter with Ollama or llama.cpp instead."}`, "markdown"),
    ...(b.web ? [cell(`HF_REPO = "your-username/${ds.behavior}-${b.hf.split("/")[1].toLowerCase()}-q4f16_1-MLC"   # change this
from peft import PeftModel
merged = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(BASE, torch_dtype=torch.float16), "adapter").merge_and_unload()
merged.save_pretrained("merged", safe_serialization=True); tok.save_pretrained("merged")
!pip -q install --pre -f https://mlc.ai/wheels mlc-llm-nightly-cu123 mlc-ai-nightly-cu123
!mlc_llm convert_weight ./merged --quantization q4f16_1 -o ./mlc
!mlc_llm gen_config ./merged --quantization q4f16_1 --conv-template ${b.conv} --context-window-size 4096 -o ./mlc
from huggingface_hub import notebook_login, HfApi
notebook_login()
HfApi().create_repo(HF_REPO, exist_ok=True)
HfApi().upload_folder(folder_path="mlc", repo_id=HF_REPO)
print("In ${PRODUCT} Model Studio → Compare, paste:", f"https://huggingface.co/{HF_REPO}")`)] : []),
  ];
  return { nbformat: 4, nbformat_minor: 5, metadata: { accelerator: "GPU", colab: { provenance: [] }, kernelspec: { name: "python3", display_name: "Python 3" } }, cells };
}

// ---------- training kit as one .zip (stored, no compression), so the browser makes a single download
const CRC_TABLE = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
function crc32(bytes) { let c = 0xffffffff; for (const b of bytes) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; }
export function zipFiles(files, date = new Date()) {
  const enc = new TextEncoder(), parts = [], central = [];
  const dosTime = (date.getHours() << 11) | (date.getMinutes() << 5) | (date.getSeconds() >> 1);
  const dosDate = ((date.getFullYear() - 1980) << 9) | ((date.getMonth() + 1) << 5) | date.getDate();
  let offset = 0;
  for (const f of files) {
    const name = enc.encode(f.name), data = typeof f.data === "string" ? enc.encode(f.data) : f.data, crc = crc32(data);
    const head = (sig) => { const h = new DataView(new ArrayBuffer(sig === 0x04034b50 ? 30 : 46)); h.setUint32(0, sig, true); return h; };
    const lh = head(0x04034b50);
    [[4, 20], [6, 0x0800], [8, 0], [10, dosTime], [12, dosDate]].forEach(([o, v]) => lh.setUint16(o, v, true));   // 0x0800: UTF-8 names
    lh.setUint32(14, crc, true); lh.setUint32(18, data.length, true); lh.setUint32(22, data.length, true); lh.setUint16(26, name.length, true);
    parts.push(new Uint8Array(lh.buffer), name, data);
    const ch = head(0x02014b50);
    [[4, 20], [6, 20], [8, 0x0800], [10, 0], [12, dosTime], [14, dosDate]].forEach(([o, v]) => ch.setUint16(o, v, true));
    ch.setUint32(16, crc, true); ch.setUint32(20, data.length, true); ch.setUint32(24, data.length, true); ch.setUint16(28, name.length, true); ch.setUint32(42, offset, true);
    central.push(new Uint8Array(ch.buffer), name);
    offset += 30 + name.length + data.length;
  }
  const cdSize = central.reduce((s, p) => s + p.length, 0), end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true); end.setUint16(8, files.length, true); end.setUint16(10, files.length, true);
  end.setUint32(12, cdSize, true); end.setUint32(16, offset, true);
  const all = [...parts, ...central, new Uint8Array(end.buffer)], out = new Uint8Array(all.reduce((s, p) => s + p.length, 0));
  let at = 0; for (const p of all) { out.set(p, at); at += p.length; }
  return out;
}

// Files laid out as they go in the ai-model checkout: unzip at the repository root.
export function trainingKit(ds, trainRows, heldRows) {
  return [
    { name: `finetune/data/approved/${ds.behavior}.jsonl`, data: jsonl(trainRows) },
    { name: `finetune/data/heldout/${ds.behavior}.jsonl`, data: jsonl(heldRows) },
    { name: "finetune/config.yaml", data: configYaml(ds) },
  ];
}
