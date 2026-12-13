// Model engine: WebGPU capability check, WebLLM in a Web Worker, and a mock engine for tests (?mock=1).
import { CreateWebWorkerMLCEngine, prebuiltAppConfig } from "@mlc-ai/web-llm";

export const MODELS = [
  { id: "Qwen2.5-1.5B-Instruct-q4f16_1-MLC", f32: "Qwen2.5-1.5B-Instruct-q4f32_1-MLC", label: "Qwen2.5 1.5B Instruct (default)", license: "Apache-2.0" },
  { id: "Qwen2.5-0.5B-Instruct-q4f16_1-MLC", f32: "Qwen2.5-0.5B-Instruct-q4f32_1-MLC", label: "Qwen2.5 0.5B Instruct (light)", license: "Apache-2.0" },
  { id: "Qwen2.5-3B-Instruct-q4f16_1-MLC", f32: "Qwen2.5-3B-Instruct-q4f32_1-MLC", label: "Qwen2.5 3B Instruct (better, larger)", license: "Qwen Research License (non-commercial)" },
];
export const DEFAULT_MODEL = MODELS[0].id;

export function modelInfo(id) {
  const rec = prebuiltAppConfig.model_list.find((m) => m.model_id === id);
  return rec ? { vramMB: Math.round(rec.vram_required_MB), url: rec.model } : null;
}

export async function detectSupport() {
  const info = { ok: false, reason: null, f16: false, adapter: null, browser: navigator.userAgent };
  if (!window.isSecureContext) { info.reason = "insecure"; return info; }
  if (!("gpu" in navigator)) { info.reason = "no-webgpu"; return info; }
  let adapter = null;
  try { adapter = await navigator.gpu.requestAdapter({ powerPreference: "high-performance" }); } catch { /* ignore */ }
  if (!adapter) { info.reason = "no-adapter"; return info; }
  info.f16 = adapter.features.has("shader-f16");
  try {
    const ai = adapter.info || (adapter.requestAdapterInfo ? await adapter.requestAdapterInfo() : null);
    if (ai) info.adapter = [ai.vendor, ai.architecture, ai.description].filter(Boolean).join(" ");
  } catch { /* ignore */ }
  info.maxBufferMB = Math.round((adapter.limits.maxBufferSize || 0) / 2 ** 20);
  info.deviceMemoryGB = navigator.deviceMemory || null;
  info.ok = true;
  return info;
}

export const UNSUPPORTED_TEXT = {
  "insecure": "This page must be opened over HTTPS (or localhost) to use on-device AI.",
  "no-webgpu": "Your browser does not expose WebGPU, which the on-device AI needs. Use a recent desktop Chrome or Edge (version 113 or newer). Some other browsers support WebGPU only in newer versions or behind a setting.",
  "no-adapter": "Your browser supports WebGPU but found no usable graphics adapter. Update your graphics driver, turn on hardware acceleration in browser settings, or try another device.",
};

export function pickModelId(requested, support) {
  const m = MODELS.find((x) => x.id === requested || x.f32 === requested) || MODELS[0];
  return support && support.f16 ? m.id : m.f32; // devices without shader-f16 need the f32 build
}

export const TOP_K = 5;
const toLp = (x) => ({ token: x.token, p: Math.exp(x.logprob), top: (x.top_logprobs || []).map((t) => ({ token: t.token, p: Math.exp(t.logprob) })) });

export class WebLLMEngine {
  constructor() { this.engine = null; this.modelId = null; }

  // custom = { url, baseId } loads fine-tuned MLC weights from `url`, reusing the base model's WebGPU library.
  async load(modelId, onProgress, custom = null) {
    if (this.engine && this.modelId === modelId) return;
    await this.unload();
    let appConfig;
    if (custom) {
      const base = prebuiltAppConfig.model_list.find((m) => m.model_id === custom.baseId);
      if (!base) throw new Error(`Unknown base model ${custom.baseId}`);
      appConfig = { ...prebuiltAppConfig, model_list: [...prebuiltAppConfig.model_list, { ...base, model_id: modelId, model: custom.url }] };
    }
    this.worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
    try {
      this.engine = await CreateWebWorkerMLCEngine(this.worker, modelId, {
        appConfig,
        initProgressCallback: (r) => onProgress({ progress: r.progress, text: r.text, timeElapsed: r.timeElapsed }),
      });
      this.modelId = modelId;
    } catch (error) {
      await this.unload();
      throw error;
    }
  }

  async unload() {
    try { await this.engine?.unload(); } catch { /* ignore */ }
    this.worker?.terminate();
    this.engine = null; this.worker = null; this.modelId = null;
  }

  // logprobs: true also yields, per chunk, the sampled tokens with their probability and the top 5
  // alternatives (WebLLM copies the logits to the CPU for this, so generation is a little slower).
  async *stream(messages, { maxTokens = 400, temperature = 0.3, logprobs = false } = {}) {
    this.stopped = false;
    const chunks = await this.engine.chat.completions.create({
      messages, stream: true, temperature, top_p: 0.9, max_tokens: maxTokens, stream_options: { include_usage: true },
      ...(logprobs ? { logprobs: true, top_logprobs: TOP_K } : {}),
    });
    for await (const c of chunks) {
      const delta = c.choices?.[0]?.delta?.content;
      const lp = c.choices?.[0]?.logprobs?.content;
      if (delta) yield { type: "token", text: delta, ...(lp?.length ? { lp: lp.map(toLp) } : {}) };
      if (c.usage) yield { type: "usage", usage: c.usage };
    }
  }

  stop() { this.stopped = true; this.engine?.interruptGenerate(); }
}

// Deterministic stand-in used by automated tests and ?mock=1: simulates download/loading, then streams
// the best-matching FAQ answer. It never pretends to be the real model: answers are prefixed "[mock]".
export class MockEngine {
  constructor() { this.stopped = false; this.modelId = null; }
  async load(modelId, onProgress) {
    const steps = [["Fetching param cache", 0.1], ["Fetching param cache", 0.45], ["Fetching param cache", 0.8], ["Loading model onto GPU", 0.95], ["Finish loading", 1]];
    for (const [text, progress] of steps) { await sleep(120); onProgress({ progress, text: `${text} [${Math.round(progress * 100)}%] (mock)` }); }
    this.modelId = modelId;
  }
  async *stream(messages, { logprobs = false } = {}) {
    this.stopped = false;
    const ctx = messages[0].content;
    const user = messages[messages.length - 1].content;
    const ar = /[\u0600-\u06FF]/.test(user);
    let text;
    if (!ctx.includes("\nEntries:\n")) {
      text = ar ? `[mock] إجابة مباشرة عن: ${user}` : `[mock] Direct answer to: ${user}`;
    } else {
      const entries = ctx.split("\nEntries:\n")[1];
      const m = entries.match(/^\[1\] [^\n]*\n([\s\S]*?)(?:\n\n\[2\]|$)/);
      text = m ? `[mock] ${m[1].trim()} [1]` : (ar ? "[mock] لا تتوفر لدي هذه المعلومة. يرجى التواصل معنا." : "[mock] I don't have that information. Please contact us.");
    }
    let n = 0;
    for (const w of text.split(/(\s+)/)) {
      if (this.stopped) return;
      await sleep(logprobs ? 45 : 25); n++;
      yield { type: "token", text: w, ...(logprobs ? { lp: [mockLp(w, n)] } : {}) };
    }
    yield { type: "usage", usage: { completion_tokens: n, prompt_tokens: Math.round(ctx.length / 4) } };
  }
  stop() { this.stopped = true; }
  async unload() { this.modelId = null; }
}

// Made-up but stable token probabilities so the "watch it think" view can be tested without a GPU.
const MOCK_ALTS = [" the", " a", " to", " and", " of", " is", " it", " you", ",", "."];
function mockLp(token, n) {
  const r = ((n * 2654435761) >>> 0) / 2 ** 32;
  const p = token.trim() ? 0.3 + 0.68 * r : 0.97;
  let rest = 1 - p;
  const top = [{ token, p }];
  for (let i = 0; i < TOP_K - 1; i++) { const q = rest * (i === TOP_K - 2 ? 0.5 : 0.55); rest -= q; top.push({ token: MOCK_ALTS[(n + i * 3) % MOCK_ALTS.length], p: q }); }
  top.sort((a, b) => b.p - a.p);
  return { token, p, top };
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
