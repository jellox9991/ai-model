// Mentis Builder: start → assistant → content → test → publish. Draft lives in localStorage.
import { MentisChat } from "./chat-ui.js";
import { loadPublishedConfig, validateConfig } from "./config-load.js";
import { faqsToText } from "./faq-parse.js";
import { compileKnowledge, knowledgeText } from "./knowledge.js";
import { MODELS, DEFAULT_MODEL } from "./engine.js";
import { SCOPES, scopeOf } from "./prompts.js";
import { encodeConfig, publishable } from "./share.js";
import { buildTestSet, grade } from "./checks.js";
import { KEYS, draftFingerprint } from "./overview.js";
import { draftFromAnswers, loadAnswers } from "./onboarding.js";

const $ = (id) => document.getElementById(id);
const KEY = "mentis.builder.v2";
const params = new URLSearchParams(location.search);
const mock = params.get("mock") === "1";
const STEPS = ["start", "assistant", "content", "test", "publish"];
let chat = null, step = "start";
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

for (const m of MODELS) $("model").append(new Option(`${m.label} — ${m.license}`, m.id));
for (const [k, v] of Object.entries(SCOPES)) $("scope").append(new Option(v, k));

const BLANK = { version: 1, slug: "my-assistant", site: { name: "", url: "", contact: "" },
  assistant: { name: "My assistant", scope: "content_first", model: DEFAULT_MODEL, instructions: "", greeting: { en: "Hi! How can I help?", ar: "مرحباً! كيف أساعدك؟" } },
  knowledge: { faq_text: "", documents: [] } };

// ---------- state <-> form
function fill(d) {
  $("asstName").value = d.assistant.name || ""; $("model").value = d.assistant.model || DEFAULT_MODEL;
  $("siteName").value = d.site.name || ""; $("siteUrl").value = d.site.url || ""; $("contact").value = d.site.contact || "";
  $("instructions").value = d.assistant.instructions || ""; $("scope").value = d.assistant.scope || "content_first";
  $("greetEn").value = d.assistant.greeting?.en || ""; $("greetAr").value = d.assistant.greeting?.ar || "";
  $("faqs").value = d.knowledge.faq_text || "";
  $("docs").innerHTML = "";
  for (const doc of d.knowledge.documents || []) addDoc(doc);
  $("customQs").value = (d.custom_tests || []).join("\n");
}

function read() {
  const documents = [...document.querySelectorAll("#docs .doc")].map((el) => ({ title: el.querySelector(".d-title").value, url: el.querySelector(".d-url").value, text: el.querySelector(".d-text").value }));
  const name = $("asstName").value.trim() || "My assistant";
  const d = {
    version: 1, slug: slugify($("siteName").value || name), demo: !!draftDemo,
    site: { name: $("siteName").value.trim(), url: $("siteUrl").value.trim(), contact: $("contact").value.trim() },
    assistant: { name, scope: $("scope").value, model: $("model").value, instructions: $("instructions").value.trim(),
      greeting: { en: $("greetEn").value.trim(), ar: $("greetAr").value.trim() } },
    knowledge: { faq_text: $("faqs").value, documents },
    custom_tests: $("customQs").value.split("\n").filter((x) => x.trim()),
  };
  const { entries, warnings } = compileKnowledge(d.knowledge);
  d.faqs = entries;
  return { d, warnings };
}
let draftDemo = false;
const slugify = (s) => (s || "my-assistant").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 64) || "my-assistant";

function addDoc(doc = {}) {
  const el = $("docTpl").content.firstElementChild.cloneNode(true);
  el.querySelector(".d-title").value = doc.title || ""; el.querySelector(".d-url").value = doc.url || ""; el.querySelector(".d-text").value = doc.text || "";
  el.querySelector(".d-del").onclick = () => { el.remove(); changed(); };
  $("docs").append(el);
  return el;
}

// ---------- status + publish outputs
let publishSeq = 0;
async function changed() {
  const { d, warnings } = read();
  localStorage.setItem(KEY, JSON.stringify(d));
  const nf = d.faqs.filter((e) => e.kind === "faq").length, nd = d.faqs.length - nf;
  $("entryCount").textContent = `${nf} FAQ${nf === 1 ? "" : "s"} · ${nd} page section${nd === 1 ? "" : "s"}`;
  $("warnings").innerHTML = warnings.map((w) => `<li>${esc(w)}</li>`).join("");
  if (d.assistant.scope !== "general" && !d.faqs.length) $("warnings").innerHTML += `<li>No content yet: add FAQs or pages, or set the scope to "General assistant".</li>`;
  const seq = ++publishSeq;
  const token = await encodeConfig(d);
  if (seq !== publishSeq) return;
  const base = new URL(".", location.href).href;
  const widget = `${base}widget.html?embed=1#a=${token}`;
  $("embedScript").value = `<script src="${base}embed.js" data-assistant="${token}" async></script>`;
  $("embedIframe").value = `<iframe src="${widget}" title="${esc(d.assistant.name)}" style="width:400px;height:640px;border:0;border-radius:16px" loading="lazy"></iframe>`;
  $("openLink").href = widget;
  $("publishSize").textContent = `Embed size: ${(token.length / 1024).toFixed(1)} KB.${token.length > 60000 ? " That's large: consider hosting the config as a file (below)." : ""}`;
  $("publishPath").textContent = `mentis-web/public/configs/${d.slug}.json`;
  $("hostedSnippet").textContent = `<script src="${base}embed.js" data-config="${d.slug}" async></script>`;
}

function preview() {
  const { d } = read();
  chat?.engine?.stop?.();
  chat = new MentisChat($("preview"), validateConfig(publishable(structuredClone(d))), { mock, panelOpen: innerWidth > 1300 });
  window.mentis = chat;
}

// ---------- steps
function go(s) {
  step = s;
  for (const el of document.querySelectorAll("[data-step]")) el.hidden = el.dataset.step !== s;
  for (const b of document.querySelectorAll("[data-go]")) b.setAttribute("aria-selected", b.dataset.go === s);
  const i = STEPS.indexOf(s);
  $("prev").hidden = i === 0; $("next").hidden = i === STEPS.length - 1;
  $("next").textContent = i === STEPS.length - 2 ? "Publish" : "Next";
  history.replaceState(null, "", `#${s}`);
  if (s === "publish" || s === "test") preview();
}
document.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => go(b.dataset.go)));
$("prev").onclick = () => go(STEPS[Math.max(0, STEPS.indexOf(step) - 1)]);
// links to another step of this page (sidebar "Your work", Overview actions) only change the hash
addEventListener("hashchange", () => { const h = location.hash.slice(1); if (STEPS.includes(h) && h !== step) go(h); });
$("next").onclick = () => go(STEPS[Math.min(STEPS.length - 1, STEPS.indexOf(step) + 1)]);

// ---------- templates
async function useTemplate(name) {
  let d;
  if (name === "blank") { d = structuredClone(BLANK); draftDemo = false; }
  else {
    const c = await loadPublishedConfig(name);
    d = { ...c, knowledge: c.knowledge || { faq_text: faqsToText(c.faqs.filter((f) => f.kind !== "doc")), documents: [] } };
    d.assistant.scope = scopeOf(c); draftDemo = !!c.demo;
  }
  fill(d); await changed(); preview(); go("assistant");
}
(async () => {
  try {
    const list = await (await fetch("configs/index.json", { cache: "no-cache" })).json();
    for (const s of list) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "tile"; b.dataset.template = s.slug;
      b.innerHTML = `<b>${esc(s.site || s.name)}</b><span>Sample · ${esc(s.name)} · ${s.count} entries</span>`;
      $("templates").append(b);
    }
  } catch { /* no samples list */ }
  $("templates").onclick = (e) => { const t = e.target.closest("[data-template]"); if (t) useTemplate(t.dataset.template); };
})();

$("importFile").onchange = async (e) => {
  const f = e.target.files[0]; if (!f) return;
  try {
    const c = validateConfig(JSON.parse(await f.text()));
    fill({ ...c, knowledge: c.knowledge || { faq_text: faqsToText(c.faqs.filter((x) => x.kind !== "doc")), documents: [] } });
    await changed(); preview(); go("assistant");
  } catch (err) { alert(`Could not import: ${err.message}`); }
};
$("addDoc").onclick = () => { addDoc().querySelector(".d-title").focus(); };
$("docFiles").onchange = async (e) => {
  for (const f of e.target.files) {
    if (f.size > 2_000_000) { alert(`${f.name} is larger than 2 MB.`); continue; }
    addDoc({ title: f.name.replace(/\.(txt|md|markdown)$/i, ""), text: await f.text() });
  }
  e.target.value = ""; changed();
};
$("editor").addEventListener("input", changed);
// last edit time, for the Overview (kept apart from the draft so it never reaches a published config)
const touch = () => { try { const m = JSON.parse(localStorage.getItem(KEYS.meta) || "{}"); m.builder = new Date().toISOString(); localStorage.setItem(KEYS.meta, JSON.stringify(m)); } catch { /* storage full or blocked */ } };
$("editor").addEventListener("input", touch);
$("previewBtn").onclick = preview;
$("download").onclick = () => {
  const { d } = read();
  const out = { ...publishable(d), knowledge: d.knowledge };
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([JSON.stringify(out, null, 2) + "\n"], { type: "application/json" })), download: `${d.slug}.json` });
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
document.querySelectorAll(".copy").forEach((b) => (b.onclick = async () => {
  const ta = $(b.dataset.copy);
  try { await navigator.clipboard.writeText(ta.value); b.textContent = "Copied"; } catch { ta.select(); b.textContent = "Press Ctrl+C"; }
  setTimeout(() => (b.textContent = "Copy"), 1500);
}));

// ---------- test run
$("runTests").onclick = async () => {
  const { d } = read();
  if (!chat) preview();
  const tests = buildTestSet(d, d.custom_tests);
  const ground = knowledgeText(d.faqs) + " " + JSON.stringify(d.site) + " " + d.assistant.instructions;
  const scope = d.assistant.scope;
  $("runTests").disabled = true;
  $("testResults").innerHTML = `<table class="results"><thead><tr><th>Question</th><th>Expected</th><th>Answer</th><th>Result</th></tr></thead><tbody></tbody></table>`;
  const tbody = $("testResults").querySelector("tbody");
  let passed = 0;
  const failed = [];
  try {
    for (const [i, t] of tests.entries()) {
      $("testStatus").textContent = `Running ${i + 1} of ${tests.length}…${chat.loaded ? "" : " (loading the model first)"}`;
      const r = await chat.answerFor(t.q);
      if (r.noModel) { $("testStatus").textContent = "The model can't run in this browser, so checks can't run here. Use desktop Chrome or Edge with WebGPU."; break; }
      const g = grade(t, r.text, ground, scope);
      if (g.pass) passed++; else failed.push(t.q);
      const tr = document.createElement("tr");
      tr.className = g.pass ? "ok" : "bad";
      tr.innerHTML = `<td dir="auto">${esc(t.q)}<br><small>${t.type}</small></td><td>${esc(t.expect)}</td><td dir="auto">${esc(r.text.slice(0, 400))}</td><td><b>${g.pass ? "Pass" : "Fail"}</b>${g.notes.length ? `<br><small>${esc(g.notes.join("; "))}</small>` : ""}</td>`;
      tbody.append(tr);
    }
    if (tbody.children.length) {
      $("testStatus").textContent = `${passed} of ${tbody.children.length} passed.`;
      // summary only (no answers), so the Overview can say what needs attention
      localStorage.setItem(KEYS.checks, JSON.stringify({ at: new Date().toISOString(), passed, total: tbody.children.length, failed, fingerprint: draftFingerprint(d) }));
      window.mentisShell?.paint();
    }
  } finally { $("runTests").disabled = false; }
};

// ---------- boot
(async () => {
  let d = null;
  const hadDraft = !!localStorage.getItem(KEY);
  try { d = JSON.parse(localStorage.getItem(KEY) || "null"); if (d) validateConfig(d); } catch { d = null; }
  const tpl = params.get("template");
  const setup = loadAnswers(localStorage);
  if (setup?.answers) {   // where to paste the snippet, from the first-run questions
    const note = draftFromAnswers(setup.answers).embedNote;
    if (note) { $("platformNote").textContent = note; $("platformNote").hidden = false; }
  }
  if (tpl && params.get("from") === "onboarding" && setup?.answers) {
    const plan = draftFromAnswers(setup.answers);
    await useTemplate(tpl);
    for (const [id, v] of Object.entries(plan.fields)) if (v) $(id).value = v;
    await changed(); preview();
    history.replaceState(null, "", `builder.html#${plan.step}`);   // a reload keeps the draft instead of re-applying the template
    return go(plan.step);
  }
  if (tpl) return useTemplate(tpl);
  if (!d) d = structuredClone(BLANK);
  draftDemo = !!d.demo;
  fill(d); await changed(); preview();
  const h = location.hash.slice(1);
  go(STEPS.includes(h) ? h : (hadDraft ? "assistant" : "start"));
})();
