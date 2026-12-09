// Mentis Model Studio UI. Project state lives in localStorage; training runs outside the browser.
import { PRODUCT } from "./brand.js";
import { BASES, baseById, validate, toRow, jsonl, scoreAnswer, summarize, configYaml, localSteps, modelfile, notebook } from "./studio-lib.js";
import { parseFaqs } from "./faq-parse.js";
import { WebLLMEngine, MockEngine, detectSupport, pickModelId, modelInfo } from "./engine.js";
import { BEHAVIOR } from "./prompts.js";
import { zipFiles, trainingKit } from "./studio-lib.js";

const $ = (id) => document.getElementById(id);
const KEY = "mentis.studio.v1";
const mock = new URLSearchParams(location.search).get("mock") === "1";
const STEPS = ["goal", "examples", "train", "compare", "export"];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const today = () => new Date().toISOString().slice(0, 10);
let ds = load(), step = "goal", comparison = null, engine = null, support = null;

function load() {
  try { const d = JSON.parse(localStorage.getItem(KEY)); if (d && Array.isArray(d.examples)) return d; } catch { /* new */ }
  return { base: BASES[0].id, behavior: "", goal: "", approver: "", epochs: 3, examples: [], nextId: 1 };
}
const save = () => {
  localStorage.setItem(KEY, JSON.stringify(ds));
  try { const m = JSON.parse(localStorage.getItem("mentis.meta.v1") || "{}"); m.studio = new Date().toISOString(); localStorage.setItem("mentis.meta.v1", JSON.stringify(m)); } catch { /* storage blocked */ }
};

for (const b of BASES) $("base").append(new Option(`${b.label} — ${b.license}`, b.id));
function fillGoal() { $("base").value = ds.base; $("behavior").value = ds.behavior; $("goal").value = ds.goal; $("approver").value = ds.approver; $("epochs").value = ds.epochs; baseNote(); }
function baseNote() { const b = baseById(ds.base); $("baseNote").textContent = `${b.hf} · ${b.license} · trains on: ${b.gpu}. ${b.web ? "Small enough to also run in the browser after conversion." : "Too large for the browser: use it in the local My AI app or with Ollama."}`; }
for (const id of ["base", "behavior", "goal", "approver", "epochs"]) $(id).addEventListener("input", () => {
  ds.base = $("base").value; ds.behavior = $("behavior").value.trim().toLowerCase(); ds.goal = $("goal").value; ds.approver = $("approver").value; ds.epochs = Math.max(1, Math.min(10, +$("epochs").value || 3));
  baseNote(); save(); refresh();
});

// ---------- examples
function addExample(ex = {}) {
  const e = { id: ex.id || `ex-${String(ds.nextId++).padStart(4, "0")}`, prompt: ex.prompt || "", answer: ex.answer || "", system: ex.system || "",
    split: ex.split || (ds.examples.length % 5 === 4 ? "heldout" : "train"), approved: !!ex.approved, approved_at: ex.approved_at || "" };
  ds.examples.push(e);
  return e;
}
function renderExamples() {
  const box = $("examples"); box.innerHTML = "";
  for (const e of ds.examples) {
    const el = $("exTpl").content.firstElementChild.cloneNode(true);
    el.dataset.id = e.id;
    el.querySelector(".ex-id").textContent = `#${e.id}`;
    el.querySelector(".ex-split").value = e.split;
    el.querySelector(".ex-ok").checked = e.approved;
    el.querySelector(".ex-q").value = e.prompt; el.querySelector(".ex-a").value = e.answer;
    el.classList.toggle("heldout", e.split === "heldout"); el.classList.toggle("approved", e.approved);
    const upd = () => {
      const edited = el.querySelector(".ex-q").value !== e.prompt || el.querySelector(".ex-a").value !== e.answer;
      e.prompt = el.querySelector(".ex-q").value; e.answer = el.querySelector(".ex-a").value; e.split = el.querySelector(".ex-split").value;
      if (edited && e.approved) { e.approved = false; el.querySelector(".ex-ok").checked = false; }   // edits need re-approval
      else { e.approved = el.querySelector(".ex-ok").checked; }
      e.approved_at = e.approved ? (e.approved_at || today()) : "";
      el.classList.toggle("heldout", e.split === "heldout"); el.classList.toggle("approved", e.approved);
      save(); refresh(false);
    };
    el.addEventListener("input", upd); el.addEventListener("change", upd);
    el.querySelector(".ex-del").onclick = () => { ds.examples = ds.examples.filter((x) => x !== e); save(); renderExamples(); refresh(); };
    el.querySelector(".ex-draft").onclick = (ev) => draftAnswer(e, el, ev.target);
    box.append(el);
  }
}
$("addEx").onclick = () => { addExample(); save(); renderExamples(); refresh(); $("examples").lastElementChild?.querySelector(".ex-q").focus(); };
$("approveAll").onclick = () => {
  const ready = ds.examples.filter((e) => !e.approved && e.prompt.trim() && e.answer.trim());
  if (!ready.length) return;
  if (!confirm(`Approve ${ready.length} example(s)? Only do this if you have read every answer.`)) return;
  for (const e of ready) { e.approved = true; e.approved_at = today(); }
  save(); renderExamples(); refresh();
};
$("importJsonl").onchange = async (ev) => {
  const f = ev.target.files[0]; if (!f) return;
  let n = 0, bad = 0;
  for (const line of (await f.text()).split("\n")) {
    if (!line.trim()) continue;
    try {
      const r = JSON.parse(line);
      if (r._format_example) { bad++; continue; }
      const msgs = r.messages || [];
      const last = msgs[msgs.length - 1], user = [...msgs].reverse().find((m) => m.role === "user");
      if (!last || last.role !== "assistant" || !user) { bad++; continue; }
      addExample({ prompt: user.content, answer: last.content, system: msgs[0]?.role === "system" ? msgs[0].content : "", split: r.split === "heldout" ? "heldout" : "train", approved: false });
      n++;
    } catch { bad++; }
  }
  ev.target.value = ""; save(); renderExamples(); refresh();
  alert(`Imported ${n} example(s) as unapproved${bad ? `; skipped ${bad} line(s)` : ""}. Review and approve them.`);
};
$("fromBuilder").onclick = () => {
  let d = null; try { d = JSON.parse(localStorage.getItem("mentis.builder.v2")); } catch { /* none */ }
  const faqs = d ? parseFaqs(d.knowledge?.faq_text || "").faqs : [];
  if (!faqs.length) { alert("No Builder assistant with FAQs found in this browser. Create one in the Builder first."); return; }
  for (const f of faqs) addExample({ prompt: f.q, answer: f.a, system: d.assistant?.instructions || "" });
  save(); renderExamples(); refresh();
  alert(`Imported ${faqs.length} FAQ(s) from "${d.assistant?.name}" as unapproved examples. Rewrite answers into the style you want, then approve.`);
};

// ---------- engine (draft answers + comparison)
async function getEngine(modelId, custom, onText) {
  if (!support) support = mock ? { ok: true, f16: true } : await detectSupport();
  if (!support.ok) throw new Error("This browser can't run models (WebGPU unavailable). Use desktop Chrome or Edge, or upload comparison.json from Colab.");
  if (!engine) engine = mock ? new MockEngine() : new WebLLMEngine();
  await engine.load(modelId, (p) => onText?.(`${p.text || ""}`.slice(0, 90)), custom);
  return engine;
}
// Drafting adds the general BEHAVIOR prompt to get a usable first draft. Comparison does not: it must use the
// same messages the model was trained on (toRow / the notebook), or the adapter is measured under a prompt it never saw.
async function generate(eng, ex, { draft = false } = {}) {
  const sys = draft ? (ex.system ? ex.system + "\n\n" : "") + BEHAVIOR : (ex.system || "").trim();
  const messages = [...(sys ? [{ role: "system", content: sys }] : []), { role: "user", content: ex.prompt.trim() }];
  let text = ""; const t0 = performance.now();
  for await (const ev of eng.stream(messages, { maxTokens: 400, temperature: 0 })) if (ev.type === "token") text += ev.text;
  return { text: text.trim(), seconds: (performance.now() - t0) / 1000 };
}
async function draftAnswer(e, el, btn) {
  const b = baseById(ds.base);
  if (!b.web) { alert("Drafting runs in the browser and needs a browser-sized base model (Qwen2.5 0.5B or 1.5B)."); return; }
  if (!e.prompt.trim()) return;
  btn.disabled = true; const label = btn.textContent;
  try {
    const eng = await getEngine(pickModelId(b.id, support || { f16: true }), null, (t) => (btn.textContent = t || "Loading…"));
    btn.textContent = "Writing…";
    const { text } = await generate(eng, e, { draft: true });
    el.querySelector(".ex-a").value = text; e.answer = text; e.approved = false; el.querySelector(".ex-ok").checked = false;
    save(); refresh(false);
  } catch (err) { alert(err.message); } finally { btn.disabled = false; btn.textContent = label; }
}

// ---------- train
function refresh(full = true) {
  const v = validate(ds);
  $("stats").innerHTML = [["Training", v.stats.train], ["Held-out", v.stats.heldout], ["English", v.stats.english], ["Arabic", v.stats.arabic], ["Total written", ds.examples.length]]
    .map(([k, n]) => `<div class="stat"><b>${n}</b><span>${k}${k === "Training" || k === "Held-out" ? " (approved)" : ""}</span></div>`).join("");
  $("problems").innerHTML = [...v.errors.map((x) => `<li class="err">${esc(x)}</li>`), ...v.warnings.slice(0, 12).map((x) => `<li>${esc(x)}</li>`)].join("");
  const ok = !v.errors.length;
  $("trainBlock").innerHTML = ok ? `<p class="pill">Ready: ${v.stats.train} training and ${v.stats.heldout} held-out examples, behavior "${esc(ds.behavior)}".</p>`
    : `<p><b>Not ready yet.</b></p><ul class="errlist">${v.errors.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  for (const id of ["dlNotebook", "dlKit", "dlTrain", "dlHeld"]) $(id).disabled = !ok;
  $("localSteps").textContent = localSteps(ds);
  $("modelfile").textContent = modelfile(ds);
  $("hfBase").textContent = baseById(ds.base).hf;
  const b = baseById(ds.base);
  $("expect").textContent = b.qlora
    ? "QLoRA on an 8B model: about 1–3 hours for 100–200 examples on a 16 GB GPU (estimate). The adapter is roughly 100–200 MB."
    : "LoRA on a small model: usually 5–20 minutes for 100–200 examples on a Colab T4 (estimate). The adapter is roughly 20–80 MB.";
  return v;
}
function download(name, data, type = "application/json") {
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([data], { type })), download: name });
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const rows = (v) => ({ train: v.train.map((e) => toRow(e, ds)), held: v.heldout.map((e) => toRow(e, ds)) });
$("dlNotebook").onclick = () => { const v = refresh(); if (v.errors.length) return; const r = rows(v); download(`mentis-${ds.behavior}.ipynb`, JSON.stringify(notebook(ds, r.train, r.held), null, 1)); };
$("dlKit").onclick = () => {
  const v = refresh(); if (v.errors.length) return; const r = rows(v);
  // One download: browsers block or silently drop the 2nd and 3rd of several automatic downloads.
  download(`mentis-kit-${ds.behavior}.zip`, zipFiles(trainingKit(ds, r.train, r.held)), "application/zip");
};
$("dlTrain").onclick = () => { const v = refresh(); download(`${ds.behavior}-train.jsonl`, jsonl(rows(v).train), "application/jsonl"); };
$("dlHeld").onclick = () => { const v = refresh(); download(`${ds.behavior}-heldout.jsonl`, jsonl(rows(v).held), "application/jsonl"); };
$("dlProject").onclick = () => {
  let saved = null; try { saved = JSON.parse(localStorage.getItem(CMP_KEY)); } catch { /* none */ }
  download(`mentis-studio-${ds.behavior || "project"}.json`, JSON.stringify(saved ? { ...ds, comparison: saved } : ds, null, 2));
};
$("dlModelfile").onclick = () => download("Modelfile", modelfile(ds), "text/plain");

// ---------- compare
const CMP_KEY = "mentis.studio.comparison.v1";
function showComparison(c, persist = true) {
  if (persist) { try { localStorage.setItem(CMP_KEY, JSON.stringify(c)); } catch { /* storage full or blocked: keep it for this visit */ } }
  comparison = { ...c };
  const held = new Map(validate(ds).heldout.map((e) => [e.id, e]));
  const res = c.results.map((r) => {
    const ex = held.get(r.id) || { id: r.id, prompt: r.question, answer: r.reference, system: "" };
    return { ...r, question: r.question || ex.prompt, reference: r.reference || ex.answer,
      sa: { ...scoreAnswer(ex, r.base), seconds: r.base_seconds || 0 }, sb: { ...scoreAnswer(ex, r.tuned), seconds: r.tuned_seconds || 0 } };
  });
  const A = summarize(res.map((r) => r.sa)), B = summarize(res.map((r) => r.sb));
  const cls = (better) => (better ? "better" : "worse");
  const line = (label, a, b, fmt, higherBetter) => `<tr><td>${label}</td><td>${fmt(a)}</td><td class="${a === b ? "" : cls(higherBetter ? b > a : b < a)}">${fmt(b)}</td></tr>`;
  const pct = (x) => `${Math.round(x * 100)}%`;
  const wins = res.filter((r) => r.sb.overlap > r.sa.overlap + 0.02).length, losses = res.filter((r) => r.sb.overlap < r.sa.overlap - 0.02).length;
  $("cmpSummary").innerHTML = `<h3>${esc(c.label_base || "Original")} vs ${esc(c.label_tuned || "Fine-tuned")} · ${res.length} held-out questions</h3>
    <table class="results"><thead><tr><th>Metric</th><th>Original</th><th>Fine-tuned</th></tr></thead><tbody>
    ${line("Overlap with your reference answers (avg)", A.overlap, B.overlap, pct, true)}
    ${line("Unnecessary refusals", A.refusals, B.refusals, String, false)}
    ${line("Answers with made-up specifics", A.invented, B.invented, String, false)}
    ${line("Average length (words)", A.words, B.words, (x) => x.toFixed(0), null)}
    ${A.seconds ? line("Average time per answer (s)", A.seconds, B.seconds, (x) => x.toFixed(1), false) : ""}
    </tbody></table><p class="hint">Fine-tuned is closer to your reference on ${wins} question(s), further on ${losses}, about the same on ${res.length - wins - losses}. Word overlap is a rough signal; read the answers below before deciding.</p>`;
  $("cmpTable").innerHTML = `<table class="results cmp"><thead><tr><th>Question</th><th>Your reference</th><th>Original</th><th>Fine-tuned</th></tr></thead><tbody>${res.map((r) => `<tr>
    <td dir="auto">${esc(r.question)}</td><td dir="auto">${esc(r.reference)}</td>
    <td dir="auto">${esc(r.base)}<br><small>overlap ${pct(r.sa.overlap)}${r.sa.refused ? " · refusal" : ""}${r.sa.invented.length ? " · made-up: " + esc(r.sa.invented.join(", ")) : ""}</small></td>
    <td dir="auto">${esc(r.tuned)}<br><small>overlap ${pct(r.sb.overlap)}${r.sb.refused ? " · refusal" : ""}${r.sb.invented.length ? " · made-up: " + esc(r.sb.invented.join(", ")) : ""}</small></td></tr>`).join("")}</tbody></table>`;
  comparison.summary = { original: A, tuned: B, wins, losses, n: res.length };
  comparison.scored = res;
}
$("cmpFile").onchange = async (ev) => {
  const f = ev.target.files[0]; if (!f) return;
  try {
    const c = JSON.parse(await f.text());
    if (!Array.isArray(c.results) || !c.results.every((r) => "base" in r && "tuned" in r)) throw new Error(`Expected the comparison.json written by the ${PRODUCT} notebook.`);
    showComparison({ ...c, label_base: `${c.base_model || "Original"}`, label_tuned: `${c.behavior || "Fine-tuned"} adapter`, source: "colab" });
  } catch (err) { alert(`Could not read ${f.name}: ${err.message}`); }
  ev.target.value = "";
};
$("runCmp").onclick = async () => {
  const v = validate(ds), b = baseById(ds.base);
  if (!v.heldout.length) { $("cmpStatus").textContent = "Add and approve held-out examples first."; return; }
  if (!b.web) { $("cmpStatus").textContent = "In-browser comparison needs a browser-sized base model. For Qwen3 8B use finetune/compare.py with Ollama."; return; }
  const url = $("modelB").value.trim();
  if (!/^https:\/\/huggingface\.co\/[\w.-]+\/[\w.-]+\/?$/.test(url) && !mock) { $("cmpStatus").textContent = "Paste the Hugging Face URL of the converted model, e.g. https://huggingface.co/you/model-q4f16_1-MLC"; return; }
  $("runCmp").disabled = true;
  try {
    const baseId = pickModelId(b.id, support || (support = mock ? { ok: true, f16: true } : await detectSupport()));
    const out = v.heldout.map((e) => ({ id: e.id, question: e.prompt, reference: e.answer }));
    for (const [k, mid, custom] of [["base", baseId, null], ["tuned", `custom-${ds.behavior}`, { url: url || "mock", baseId }]]) {
      const eng = await getEngine(mid, custom, (t) => ($("cmpStatus").textContent = `Loading ${k === "base" ? "original" : "fine-tuned"} model: ${t}`));
      for (const [i, e] of v.heldout.entries()) {
        $("cmpStatus").textContent = `${k === "base" ? "Original" : "Fine-tuned"}: answering ${i + 1} of ${v.heldout.length}…`;
        const r = await generate(eng, e);
        out[i][k] = r.text; out[i][`${k}_seconds`] = r.seconds;
      }
      await eng.unload();
    }
    showComparison({ behavior: ds.behavior, base_model: b.hf, results: out, label_base: b.label, label_tuned: "Fine-tuned (browser)", source: "browser" });
    $("cmpStatus").textContent = "Done.";
  } catch (err) { $("cmpStatus").textContent = err.message; } finally { $("runCmp").disabled = false; }
};
$("dlReport").onclick = () => {
  if (!comparison?.summary) { alert("Run or load a comparison first."); return; }
  const s = comparison.summary, p = (x) => `${Math.round(x * 100)}%`;
  const md = `# Model Studio comparison: ${ds.behavior}\n\nBase model: ${baseById(ds.base).hf}  \nSource: ${comparison.source}  \nHeld-out questions: ${s.n}  \nGoal: ${ds.goal}\n\n| Metric | Original | Fine-tuned |\n|---|---|---|\n| Overlap with reference (avg) | ${p(s.original.overlap)} | ${p(s.tuned.overlap)} |\n| Unnecessary refusals | ${s.original.refusals} | ${s.tuned.refusals} |\n| Answers with made-up specifics | ${s.original.invented} | ${s.tuned.invented} |\n| Average length (words) | ${s.original.words.toFixed(0)} | ${s.tuned.words.toFixed(0)} |\n\nCloser to reference: ${s.wins} · further: ${s.losses} · same: ${s.n - s.wins - s.losses}\n\n` +
    comparison.scored.map((r) => `## ${r.question}\n\n**Reference:** ${r.reference}\n\n**Original** (${p(r.sa.overlap)}): ${r.base}\n\n**Fine-tuned** (${p(r.sb.overlap)}): ${r.tuned}\n`).join("\n");
  download(`comparison-${ds.behavior}.md`, md, "text/markdown");
};

// ---------- steps
function go(s) {
  step = s;
  for (const el of document.querySelectorAll("[data-step]")) el.hidden = el.dataset.step !== s;
  for (const b of document.querySelectorAll("[data-go]")) b.setAttribute("aria-selected", b.dataset.go === s);
  const i = STEPS.indexOf(s); $("prev").hidden = i === 0; $("next").hidden = i === STEPS.length - 1;
  history.replaceState(null, "", `#${s}`); refresh();
}
document.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => go(b.dataset.go)));
$("prev").onclick = () => go(STEPS[Math.max(0, STEPS.indexOf(step) - 1)]);
// links to another step of this page (sidebar "Your work", Overview actions) only change the hash
addEventListener("hashchange", () => { const h = location.hash.slice(1); if (STEPS.includes(h) && h !== step) go(h); });
$("next").onclick = () => go(STEPS[Math.min(STEPS.length - 1, STEPS.indexOf(step) + 1)]);
fillGoal(); renderExamples();
try { const saved = JSON.parse(localStorage.getItem(CMP_KEY)); if (saved && Array.isArray(saved.results)) showComparison(saved, false); } catch { /* no saved comparison */ }
go(STEPS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "goal");
window.studio = { get ds() { return ds; }, get comparison() { return comparison; } };
