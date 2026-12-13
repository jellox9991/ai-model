// Scorecard page: runs the fixed question set (public/scorecard/questions.json, built by eval/scorecard/build_set.py)
// through an in-browser WebLLM model with Mentis Chat's own system prompt, scores each answer, measures speed and
// keeps a history in localStorage. ?mock=1 uses the deterministic stand-in engine (for tests; it scores ~0).
import { MODELS, DEFAULT_MODEL, modelInfo, WebLLMEngine, MockEngine, detectSupport, pickModelId, UNSUPPORTED_TEXT } from "./engine.js";
import { buildSystemPrompt, CHAT_INSTRUCTIONS } from "./prompts.js";
import { scoreItem, summarize, pickItems, CATEGORIES, CATEGORY_LABELS } from "./scorecard-lib.js";

const $ = (id) => document.getElementById(id);
const mock = new URLSearchParams(location.search).get("mock") === "1";
const KEY = "mentis.scorecard.runs";
const KEEP = 12;
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const fmt = (v, nd = 0, suf = "") => (v === null || v === undefined ? "-" : `${Number(v).toFixed(nd)}${suf}`);

for (const m of MODELS) $("scModel").append(new Option(m.label, m.id));
$("scModel").value = localStorage.getItem("mentis.chat.model") || DEFAULT_MODEL;
const noteModel = () => {
  const m = MODELS.find((x) => x.id === $("scModel").value);
  $("scModelNote").textContent = `License: ${m.license}. Needs about ${modelInfo(m.id)?.vramMB || "?"} MB of GPU memory. The first run downloads the model once.`;
};
$("scModel").onchange = noteModel; noteModel();

let questions = null;
let engine = null;
let stopping = false;
let lastRun = null;

async function loadQuestions() {
  if (!questions) questions = await (await fetch("scorecard/questions.json")).json();
  return questions;
}

const history = () => { try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch { return []; } };
function saveRun(run) {
  let runs = [...history(), run].slice(-KEEP);
  for (;;) {
    try { localStorage.setItem(KEY, JSON.stringify(runs)); return; } catch {
      if (runs.length <= 1) return; // storage full even for one run: keep the download only
      runs = runs.slice(1);
    }
  }
}

function busy(on) {
  $("scStart").hidden = on; $("scStop").hidden = !on;
  for (const id of ["scModel", "scSize", "scNote"]) $(id).disabled = on;
}

async function run() {
  const qs = await loadQuestions();
  const items = pickItems(qs.items, Number($("scSize").value));
  const support = mock ? { ok: true, f16: true } : await detectSupport();
  if (!support.ok) { $("scStatus").textContent = UNSUPPORTED_TEXT[support.reason] || "This browser can't run the model."; return; }
  const modelId = pickModelId($("scModel").value, support);
  stopping = false; busy(true);
  $("scResult").hidden = true; $("scLive").hidden = false;
  try {
    if (!engine || engine.modelId !== modelId) {
      await engine?.unload();
      engine = mock ? new MockEngine() : new WebLLMEngine();
    }
    const t0 = performance.now();
    await engine.load(modelId, ({ text }) => { $("scStatus").textContent = text; });
    const loadS = (performance.now() - t0) / 1000;
    const system = buildSystemPrompt({ assistant: { scope: "general", instructions: CHAT_INSTRUCTIONS }, faqs: [] }, []);
    const rows = [];
    for (const [n, it] of items.entries()) {
      if (stopping) break;
      $("scStatus").textContent = `Question ${n + 1} of ${items.length}`;
      $("scQ").textContent = `${n + 1}/${items.length} · ${CATEGORY_LABELS[it.category]} · ${it.id}`;
      $("scPrompt").textContent = it.prompt;
      const ans = $("scAnswer"); ans.textContent = ""; ans.className = "sc-answer";
      const r = await ask(system, it, (text, live) => { ans.textContent = text; $("scSpeed").textContent = live; });
      if (stopping) break; // an answer cut off by Stop is not scored
      const s = r.error ? { score: 0, correct: false, checks: {}, extracted: null } : scoreItem(it, r.response);
      ans.classList.add(s.correct ? "ok" : "bad");
      rows.push({ id: it.id, category: it.category, lang: it.lang, ...r, ...s });
    }
    const done = items.slice(0, rows.length);
    if (!rows.length) { $("scStatus").textContent = "Stopped before the first answer."; return; }
    const summary = summarize(done, rows);
    summary.speed.load_s = Math.round(loadS * 10) / 10;
    const m = MODELS.find((x) => x.id === $("scModel").value);
    lastRun = {
      schema: 1, set_version: qs.set_version, created: new Date().toISOString().slice(0, 19), runner: "browser",
      quick: Number($("scSize").value) || 0, label: $("scNote").value.trim() || undefined,
      model: { id: modelId, label: (mock ? "[mock] " : "") + m.label, backend: mock ? "mock" : "webllm" },
      settings: { temperature: 0, max_tokens: "per question", system_prompt: "Mentis Chat" },
      env: { browser: navigator.userAgent, adapter: support.adapter || null },
      summary, items: rows,
    };
    if (stopping) lastRun.label = `${lastRun.label || ""} (stopped early)`.trim();
    saveRun(lastRun);
    showResult(lastRun, done);
    $("scStatus").textContent = stopping ? `Stopped after ${rows.length} questions. Partial result below.` : "Done.";
  } catch (e) {
    $("scStatus").textContent = `The run failed: ${e.message || e}`;
  } finally {
    busy(false); $("scLive").hidden = true; renderHistory();
  }
}

async function ask(system, it, onText) {
  const messages = [{ role: "system", content: system }, { role: "user", content: it.prompt }];
  const t0 = performance.now();
  let text = "", first = null, chunks = 0, usage = null, error = null;
  try {
    for await (const ev of engine.stream(messages, { maxTokens: it.max_tokens || 512, temperature: 0 })) {
      if (ev.type === "token") {
        if (first === null && ev.text.trim()) first = performance.now();
        text += ev.text; chunks++;
        const secs = first ? (performance.now() - first) / 1000 : 0;
        onText(text, secs > 0.3 ? `${(chunks / secs).toFixed(1)} tokens/s` : "");
      } else if (ev.type === "usage") usage = ev.usage;
    }
  } catch (e) { error = String(e.message || e); }
  const end = performance.now();
  const tokens = usage?.completion_tokens ?? chunks;
  const genS = first ? (end - first) / 1000 : 0;
  return {
    response: text, ttft_s: first ? Math.round(first - t0) / 1000 : null,
    gen_tps: genS > 0 && tokens > 1 ? Math.round((tokens / genS) * 10) / 10 : null,
    completion_tokens: tokens, total_s: Math.round(end - t0) / 1000, error,
  };
}

function catTable(summary) {
  const head = `<tr><th>Area</th><th>Score</th><th>Right</th></tr>`;
  const rows = CATEGORIES.filter((c) => summary.categories[c]).map((c) => {
    const v = summary.categories[c];
    return `<tr><td>${CATEGORY_LABELS[c]}</td><td>${fmt(v.score)}</td><td>${v.correct} of ${v.n}</td></tr>`;
  });
  return head + rows.join("");
}

function showResult(run, items) {
  const s = run.summary;
  $("scStats").innerHTML = [
    [fmt(s.overall, 1), "Overall (0-100)"], [`${fmt(s.speed.ttft_p50_s, 2)} s`, "First token (median)"],
    [fmt(s.speed.tps_p50, 1), "Tokens/s (median)"], [`${fmt(s.speed.load_s, 1)} s`, "Model load"],
  ].map(([b, l]) => `<div class="stat"><b>${esc(b)}</b><span>${esc(l)}</span></div>`).join("");
  $("scCats").innerHTML = catTable(s);
  const byId = Object.fromEntries(items.map((i) => [i.id, i]));
  const missed = run.items.filter((r) => !r.correct);
  $("scMissed").innerHTML = `<tr><th>Question</th><th>Area</th><th>Expected</th><th>Got</th><th>Reply (start)</th></tr>` + missed.map((r) => {
    const chk = byId[r.id].check;
    const got = r.error ? `error: ${r.error}` : chk.type === "rules" ? `failed ${Object.keys(r.checks).filter((k) => !r.checks[k]).join(", ")}` : `answered ${r.extracted ?? "nothing clear"}`;
    return `<tr><td>${esc(r.id)}</td><td>${esc(CATEGORY_LABELS[r.category])}</td><td>${esc(chk.type === "rules" ? "rules" : chk.answer)}</td><td>${esc(got)}</td><td dir="auto">${esc(r.response.replace(/\s+/g, " ").slice(0, 140))}</td></tr>`;
  }).join("");
  $("scResult").hidden = false;
}

// Change vs the previous run of the same model, on the questions both runs answered.
function change(prev, run) {
  const ids = run.items.map((r) => r.id).filter((id) => prev.items.some((p) => p.id === id));
  if (!ids.length) return null;
  const pick = (r) => ids.map((id) => r.items.find((x) => x.id === id));
  const items = pick(run).map((r) => ({ category: r.category }));
  return summarize(items, pick(run)).overall - summarize(items, pick(prev)).overall;
}

function renderHistory() {
  const runs = history();
  if (!runs.length) { $("scHistory").innerHTML = `<tr><td class="hint">No runs yet.</td></tr>`; $("scClear").hidden = true; return; }
  $("scClear").hidden = false;
  const head = `<tr><th>When</th><th>Model</th><th>Questions</th><th>Overall</th>${CATEGORIES.map((c) => `<th>${CATEGORY_LABELS[c]}</th>`).join("")}<th>Tokens/s</th><th>Change</th><th>Note</th></tr>`;
  const rows = runs.map((r, i) => {
    const prev = runs.slice(0, i).reverse().find((p) => p.model.id === r.model.id && p.set_version === r.set_version);
    const d = prev ? change(prev, r) : null;
    const dTxt = d === null ? "-" : `<span class="${d > 0 ? "sc-up" : d < 0 ? "sc-down" : ""}">${d > 0 ? "+" : ""}${d.toFixed(1)}</span>`;
    return `<tr><td>${esc(r.created.replace("T", " ").slice(0, 16))}</td><td>${esc(r.model.label)}</td><td>${r.summary.n}</td><td><b>${fmt(r.summary.overall, 1)}</b></td>${CATEGORIES.map((c) => `<td>${fmt(r.summary.categories[c]?.score)}</td>`).join("")}<td>${fmt(r.summary.speed.tps_p50, 1)}</td><td>${dTxt}</td><td>${esc(r.label || "")}</td></tr>`;
  }).reverse();
  $("scHistory").innerHTML = head + rows.join("");
}

$("scStart").onclick = run;
$("scStop").onclick = () => { stopping = true; engine?.stop(); $("scStatus").textContent = "Stopping after this question..."; };
$("scDownload").onclick = () => {
  if (!lastRun) return;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(lastRun, null, 1)], { type: "application/json" }));
  a.download = `${lastRun.created.replace(/[-:]/g, "").replace("T", "-")}_${lastRun.model.id}.json`;
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
$("scClear").onclick = () => { localStorage.removeItem(KEY); renderHistory(); };
renderHistory();
window.scorecard = { run, history, get lastRun() { return lastRun; } };
