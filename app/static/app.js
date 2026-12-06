// My AI - web interface. Vanilla JS, no build step, works offline.
// Direct mode (chat with streaming + documents) and Project mode (task chat + Live Workspace).

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "html") n.innerHTML = v;
    else if (k.startsWith("on") && typeof v === "function") n.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(n.dataset, v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return n;
}

// ------------------------------------------------------------------ API helpers
class ApiError extends Error {
  constructor(status, message, body) { super(message); this.status = status; this.body = body; }
}

function errorText(body, status) {
  if (!body) return `Request failed (${status})`;
  const d = body.detail !== undefined ? body.detail : body;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => x.msg || JSON.stringify(x)).join("; ");
  if (d && typeof d === "object") {
    let s = d.error || d.message || JSON.stringify(d);
    if (Array.isArray(d.conflicts) && d.conflicts.length) s += "\n" + d.conflicts.join("\n");
    return s;
  }
  return `Request failed (${status})`;
}

async function api(method, url, body, opts = {}) {
  const init = { method, headers: {}, ...opts };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(url, init);
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError(0, "Can't reach the My AI server. Is it still running?");
  }
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("application/json") ? await res.json().catch(() => null) : await res.text().catch(() => "");
  if (!res.ok) throw new ApiError(res.status, errorText(typeof data === "string" ? { detail: data || res.statusText } : data, res.status), data);
  return data;
}

function toast(msg, kind = "info", ms = 5000) {
  const t = el("div", { class: `toast ${kind}`, dir: "auto", text: msg });
  $("#toasts").append(t);
  setTimeout(() => t.remove(), ms);
}

const fmtTime = (t) => {
  const d = new Date(t * 1000);
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map((x) => String(x).padStart(2, "0")).join(":");
};
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
const shortCmd = (s, n = 90) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");

// ------------------------------------------------------------------ Markdown
let mdReady = false;
function setupMarkdown() {
  if (mdReady || !window.marked) return;
  window.marked.use({ gfm: true, breaks: false });
  mdReady = true;
}

function renderMarkdown(target, text) {
  setupMarkdown();
  let html;
  try {
    html = window.marked ? window.marked.parse(text || "") : null;
  } catch { html = null; }
  if (html === null) { target.textContent = text || ""; return; }
  const clean = window.DOMPurify ? window.DOMPurify.sanitize(html, { USE_PROFILES: { html: true } }) : "";
  target.innerHTML = clean;
  for (const a of $$("a", target)) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
  for (const b of $$("p, li, h1, h2, h3, h4, h5, h6, blockquote, td, th", target)) b.setAttribute("dir", "auto");
  for (const pre of $$("pre", target)) {
    const code = pre.querySelector("code");
    if (!code) continue;
    const lang = ((code.className || "").match(/language-([\w+#-]+)/) || [])[1] || "";
    if (window.hljs) {
      try {
        if (lang && window.hljs.getLanguage(lang)) window.hljs.highlightElement(code);
        else { const r = window.hljs.highlightAuto(code.textContent); code.innerHTML = r.value; code.classList.add("hljs"); }
      } catch { /* leave plain */ }
    }
    const copy = el("button", { type: "button", class: "copy-btn", text: "Copy", "aria-label": "Copy code" });
    copy.addEventListener("click", () => copyText(code.textContent, copy));
    const wrap = el("div", { class: "codeblock", dir: "ltr" }, el("div", { class: "codeblock-bar" }, el("span", { text: lang || "code" }), copy));
    pre.replaceWith(wrap);
    wrap.append(pre);
  }
}

async function copyText(text, btn) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = el("textarea", { style: "position:fixed;opacity:0" });
    ta.value = text; document.body.append(ta); ta.select();
    try { document.execCommand("copy"); } catch { /* ignore */ }
    ta.remove();
  }
  if (btn) { const old = btn.textContent; btn.textContent = "Copied"; setTimeout(() => (btn.textContent = old), 1200); }
}

// ------------------------------------------------------------------ app state
const S = {
  mode: "direct",
  name: "My AI",
  chats: [],
  chatId: null,
  messages: [],
  docs: [],
  stream: null,        // {controller, chatId, msgEl, stopped}
  settings: null,
  models: {},
  revised: "",
  tasks: [],
  taskId: null,
  wsHidden: false,
};

// ------------------------------------------------------------------ name / status / settings
function setName(name) {
  S.name = name || "My AI";
  for (const n of $$("[data-name]")) n.textContent = S.name;
  document.title = S.mode === "project" ? `${S.name} · Project` : S.name;
  $("#prompt").placeholder = `Message ${S.name}…`;
}

async function refreshStatus() {
  const pill = $("#status-pill"), banner = $("#backend-banner");
  try {
    const st = await api("GET", "/api/status");
    setName(st.assistant_name);
    const label = st.model ? st.model.label || st.model.id : "No model";
    const ok = !!(st.backend && st.backend.ok);
    pill.dataset.state = ok ? "ok" : "error";
    $("#status-text").textContent = ok ? label : `${label} · not ready`;
    pill.title = ok ? `Model ready: ${label}` : (st.backend && st.backend.error) || "Model not ready";
    if (!ok) {
      const msg = (st.backend && st.backend.error) || "The model is not available.";
      banner.replaceChildren();
      // Make "Run: <command>" easy to copy
      const m = msg.match(/^(.*Run:\s*)(.+)$/);
      if (m) banner.append(m[1], el("code", { text: m[2] }));
      else banner.textContent = msg;
      banner.hidden = false;
    } else banner.hidden = true;
  } catch (e) {
    pill.dataset.state = "error";
    $("#status-text").textContent = "Server offline";
    banner.textContent = e.message;
    banner.hidden = false;
  }
}

async function openSettings() {
  const dlg = $("#settings-dialog");
  $("#settings-error").hidden = true;
  let data;
  try { data = await api("GET", "/api/settings"); } catch (e) { toast(e.message, "error"); return; }
  S.settings = data.settings; S.models = data.models; S.revised = data.revised_prompt;
  const s = data.settings;
  $("#set-name").value = s.assistant_name || "";
  const sel = $("#set-model");
  sel.replaceChildren(...Object.entries(data.models).map(([id, m]) => el("option", { value: id, text: m.label || id })));
  sel.value = s.model;
  updateModelInfo();
  for (const r of $$("input[name=spm]")) r.checked = r.value === (s.system_prompt_mode || "revised");
  $("#set-custom-prompt").value = s.system_prompt_custom || "";
  $("#revised-preview").value = data.revised_prompt || "";
  $("#set-instructions").value = s.custom_instructions || "";
  const g = s.generation || {};
  $("#set-thinking").checked = !!g.thinking;
  $("#set-temp").value = g.temperature === null || g.temperature === undefined ? "" : g.temperature;
  $("#set-max").value = g.max_tokens ?? "";
  updatePromptMode();
  dlg.showModal();
  $("#set-name").focus();
}

function updateModelInfo() {
  const m = S.models[$("#set-model").value] || {};
  const bits = [m.license ? `License: ${m.license}` : null, m.params ? `${m.params} parameters` : null,
    m.approx_size_gb ? `~${m.approx_size_gb} GB` : null, m.supports_thinking ? "supports thinking" : null].filter(Boolean);
  $("#set-model-info").textContent = bits.join(" · ");
}

function updatePromptMode() {
  const mode = ($("input[name=spm]:checked") || {}).value || "revised";
  $("#set-custom-prompt").hidden = mode !== "custom";
  $("#spm-extra-label").textContent = mode === "custom" ? "Custom prompt" : mode === "revised" ? "Revised prompt" : "";
  $("#revised-wrap").hidden = mode === "model_default";
}

async function saveSettings(ev) {
  ev.preventDefault();
  const s = S.settings || {};
  const g = s.generation || {};
  const patch = {};
  const name = $("#set-name").value.trim();
  if (name !== (s.assistant_name || "")) patch.assistant_name = name;
  if ($("#set-model").value !== s.model) patch.model = $("#set-model").value;
  const mode = ($("input[name=spm]:checked") || {}).value;
  if (mode && mode !== s.system_prompt_mode) patch.system_prompt_mode = mode;
  if ($("#set-custom-prompt").value !== (s.system_prompt_custom || "")) patch.system_prompt_custom = $("#set-custom-prompt").value;
  if ($("#set-instructions").value !== (s.custom_instructions || "")) patch.custom_instructions = $("#set-instructions").value;
  const gen = {};
  if ($("#set-thinking").checked !== !!g.thinking) gen.thinking = $("#set-thinking").checked;
  const tRaw = $("#set-temp").value.trim();
  const temp = tRaw === "" ? null : Number(tRaw);
  if (temp !== null && (Number.isNaN(temp) || temp < 0 || temp > 2)) return showSettingsError("Temperature must be between 0 and 2, or blank for the model default.");
  if (temp !== (g.temperature ?? null)) gen.temperature = temp;
  const mRaw = $("#set-max").value.trim();
  if (mRaw !== "") {
    const mt = parseInt(mRaw, 10);
    if (!(mt >= 16)) return showSettingsError("Max tokens must be a number of at least 16.");
    if (mt !== g.max_tokens) gen.max_tokens = mt;
  }
  if (Object.keys(gen).length) patch.generation = gen;
  if (!Object.keys(patch).length) { $("#settings-dialog").close(); return; }
  try {
    const res = await api("PUT", "/api/settings", patch);
    S.settings = res.settings;
    setName(res.settings.assistant_name);
    $("#settings-dialog").close();
    toast("Settings saved.");
    refreshStatus();
  } catch (e) { showSettingsError(e.message); }
}
function showSettingsError(msg) { const p = $("#settings-error"); p.textContent = msg; p.hidden = false; }

// ------------------------------------------------------------------ confirm dialog
function confirmDialog(title, body, okLabel = "OK", danger = false) {
  const dlg = $("#confirm-dialog");
  $("#confirm-title").textContent = title;
  const b = $("#confirm-body");
  b.replaceChildren(...(Array.isArray(body) ? body : [body]).map((x) => (typeof x === "string" ? el("p", { text: x, dir: "auto" }) : x)));
  const ok = $("#confirm-ok");
  ok.textContent = okLabel;
  ok.className = `btn ${danger ? "btn-danger" : "btn-primary"}`;
  return new Promise((resolve) => {
    const done = (v) => { cleanup(); if (dlg.open) dlg.close(); resolve(v); };
    const onOk = (e) => { e.preventDefault(); done(true); };
    const onCancel = () => done(false);
    const onClose = () => done(false);
    function cleanup() {
      ok.removeEventListener("click", onOk);
      $("#confirm-cancel").removeEventListener("click", onCancel);
      dlg.removeEventListener("close", onClose);
    }
    ok.addEventListener("click", onOk);
    $("#confirm-cancel").addEventListener("click", onCancel);
    dlg.addEventListener("close", onClose);
    dlg.showModal();
    ok.focus();
  });
}

// ------------------------------------------------------------------ routing
function setHash() {
  let h = "";
  if (S.mode === "direct") h = S.chatId ? `#chat=${S.chatId}` : "#direct";
  else h = S.taskId ? `#task=${S.taskId}` : "#project";
  if (location.hash !== h) history.replaceState(null, "", h);
}

function setMode(mode) {
  S.mode = mode;
  document.body.dataset.mode = mode;
  $("#mode-direct").setAttribute("aria-pressed", String(mode === "direct"));
  $("#mode-project").setAttribute("aria-pressed", String(mode === "project"));
  setName(S.name);
  setHash();
  if (mode === "project") { loadTasks(); if (!S.taskId) showNewTaskForm(); }
  else loadChats();
}

// ================================================================== DIRECT MODE
async function loadChats() {
  try { S.chats = await api("GET", "/api/chats"); } catch (e) { toast(e.message, "error"); return; }
  renderChatList();
}

function renderChatList() {
  const ul = $("#chat-list");
  ul.replaceChildren(...S.chats.map((c) => {
    const li = el("li", { class: "item" + (c.id === S.chatId ? " active" : ""), dataset: { id: c.id } });
    const main = el("button", { type: "button", class: "item-main", "aria-current": c.id === S.chatId ? "true" : null },
      el("span", { class: "item-title", dir: "auto", text: c.title }));
    main.addEventListener("click", () => selectChat(c.id));
    const ren = el("button", { type: "button", class: "icon-btn rename-btn", "aria-label": `Rename ${c.title}`, title: "Rename", text: "✎" });
    ren.addEventListener("click", () => startRename(li, c));
    const del = el("button", { type: "button", class: "icon-btn delete-btn", "aria-label": `Delete ${c.title}`, title: "Delete", text: "🗑" });
    del.addEventListener("click", () => deleteChat(c));
    li.append(main, el("span", { class: "item-actions" }, ren, del));
    return li;
  }));
  $("#chat-list-empty").hidden = S.chats.length > 0;
}

function startRename(li, c) {
  const input = el("input", { class: "rename", dir: "auto", "aria-label": "Chat title", maxlength: "200" });
  input.value = c.title;
  li.replaceChildren(input);
  input.focus(); input.select();
  let finished = false;
  const finish = async (save) => {
    if (finished) return; finished = true;
    const title = input.value.trim();
    if (save && title && title !== c.title) {
      try { await api("PATCH", `/api/chats/${c.id}`, { title }); c.title = title; } catch (e) { toast(e.message, "error"); }
    }
    renderChatList();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    else if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

async function deleteChat(c) {
  const ok = await confirmDialog("Delete chat?", [`“${c.title}” and its uploaded documents will be removed from this computer.`], "Delete", true);
  if (!ok) return;
  try { await api("DELETE", `/api/chats/${c.id}`); } catch (e) { toast(e.message, "error"); return; }
  if (S.chatId === c.id) newChat();
  loadChats();
}

function newChat() {
  if (S.stream) return;
  S.chatId = null; S.messages = []; S.docs = [];
  renderMessages(); renderChips(); renderChatList(); setHash();
  $("#prompt").focus();
}

async function ensureChat() {
  if (S.chatId) return S.chatId;
  const c = await api("POST", "/api/chats");
  S.chatId = c.id; S.messages = []; S.docs = [];
  S.chats.unshift(c);
  renderChatList(); setHash();
  return c.id;
}

async function selectChat(id) {
  if (S.stream) { toast("Stop the current answer first."); return; }
  let chat;
  try { chat = await api("GET", `/api/chats/${id}`); } catch (e) {
    toast(e.status === 404 ? "That chat no longer exists." : e.message, "error");
    if (e.status === 404) { S.chatId = null; setHash(); renderMessages(); }
    return;
  }
  S.chatId = id; S.messages = chat.messages; S.docs = chat.documents;
  renderMessages(); renderChips(); renderChatList(); setHash();
}

function renderMessages() {
  const box = $("#messages");
  box.replaceChildren();
  if (!S.messages.length) {
    box.append(el("div", { id: "welcome", class: "welcome" },
      el("h1", {}, "Hello, I'm ", el("span", { "data-name": "", text: S.name }), "."),
      el("p", { text: "I run on this computer. Ask anything in English or العربية, or attach a PDF, text, Markdown or code file to ask about it." })));
    return;
  }
  const lastA = [...S.messages].reverse().find((m) => m.role === "assistant");
  for (const m of S.messages) box.append(messageEl(m, m === lastA));
  box.scrollTop = box.scrollHeight;
}

function messageEl(m, isLast = false) {
  if (m.role === "user") {
    return el("div", { class: "msg user", dataset: { id: m.id || "" } },
      el("div", { class: "bubble", dir: "auto", text: m.content }));
  }
  const wrap = el("div", { class: "msg assistant", dataset: { id: m.id || "" } });
  wrap.append(el("div", { class: "who", "data-name": "", text: S.name }));
  const bubble = el("div", { class: "bubble" });
  const think = el("details", { class: "thinking", hidden: true }, el("summary", { text: "Thinking" }), el("div", { class: "thinking-body", dir: "auto" }));
  const body = el("div", { class: "md msg-body", dir: "auto" });
  bubble.append(think, body);
  wrap.append(bubble, el("div", { class: "msg-foot" }));
  fillAssistant(wrap, m.content, m.meta || {}, isLast);
  return wrap;
}

function fillAssistant(wrap, text, meta, isLast, streaming = false) {
  const body = $(".msg-body", wrap);
  renderMarkdown(body, text);
  const think = $(".thinking", wrap);
  if (meta.thinking) { think.hidden = false; $(".thinking-body", think).textContent = meta.thinking; }
  if (meta.error) {
    body.append(el("p", { class: "fail", dir: "auto", text: `Error: ${meta.error}` }));
  }
  if (streaming) {
    body.append(el("span", { class: "spinner", "aria-label": "Generating" }, el("i"), el("i"), el("i")));
  }
  const foot = $(".msg-foot", wrap);
  foot.replaceChildren();
  if (streaming) return;
  if (meta.stopped) foot.append(el("span", { class: "note-stopped", text: "Stopped" }));
  const st = meta.stats || {};
  const stats = [];
  if (st.gen_tps) stats.push(`${st.gen_tps} tokens/s`);
  if (st.ttft_s !== undefined && st.ttft_s !== null) stats.push(`first token ${st.ttft_s}s`);
  if (st.completion_tokens) stats.push(`${st.completion_tokens} tokens`);
  if (st.total_s) stats.push(`${st.total_s}s`);
  if (stats.length) foot.append(el("span", { class: "stats", text: stats.join(" · ") }));
  if (meta.sources && meta.sources.length) {
    foot.append(el("span", { class: "sources" }, "Sources:",
      ...meta.sources.map((s) => el("span", { class: "source", dir: "auto", text: s }))));
  }
  const actions = el("span", { class: "actions" });
  const copy = el("button", { type: "button", class: "btn btn-ghost", text: "Copy" });
  copy.addEventListener("click", () => copyText(text, copy));
  actions.append(copy);
  if (isLast) {
    const regen = el("button", { type: "button", class: "btn btn-ghost regen-btn", text: "Regenerate" });
    regen.addEventListener("click", regenerate);
    actions.append(regen);
  }
  foot.append(actions);
}

function setStreamingUI(on) {
  $("#send-btn").hidden = on;
  $("#stop-btn").hidden = !on;
  $("#attach-btn").disabled = on;
  for (const b of $$(".regen-btn")) b.disabled = on;
}

async function sendMessage() {
  const ta = $("#prompt");
  const content = ta.value.trim();
  if (!content || S.stream) return;
  let cid;
  try { cid = await ensureChat(); } catch (e) { toast(e.message, "error"); return; }
  ta.value = ""; autoGrow(ta);
  const userMsg = { role: "user", content };
  if (!S.messages.length) $("#messages").replaceChildren();
  S.messages.push(userMsg);
  for (const b of $$(".regen-btn")) b.remove();
  $("#messages").append(messageEl(userMsg));
  await streamAnswer(`/api/chats/${cid}/messages`, { content }, cid);
  loadChats();
}

async function regenerate() {
  if (S.stream || !S.chatId) return;
  // drop trailing assistant messages locally (server does the same)
  while (S.messages.length && S.messages[S.messages.length - 1].role === "assistant") S.messages.pop();
  renderMessages();
  await streamAnswer(`/api/chats/${S.chatId}/regenerate`, undefined, S.chatId);
}

async function streamAnswer(url, body, cid) {
  const box = $("#messages");
  const m = { role: "assistant", content: "", meta: {} };
  const wrap = messageEl({ ...m }, false);
  fillAssistant(wrap, "", {}, false, true);
  box.append(wrap);
  box.scrollTop = box.scrollHeight;
  const controller = new AbortController();
  const st = { controller, chatId: cid, wrap, done: false };
  S.stream = st;
  setStreamingUI(true);
  let text = "", thinking = "", meta = {}, pending = false;
  const stick = () => box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  const paint = () => {
    pending = false;
    if (st.done) return;
    const atBottom = stick();
    fillAssistant(wrap, text, { ...meta, thinking }, false, true);
    if (thinking) $(".thinking", wrap).hidden = false;
    if (atBottom) box.scrollTop = box.scrollHeight;
  };
  const schedule = () => { if (!pending) { pending = true; requestAnimationFrame(paint); } };
  try {
    const res = await fetch(url, {
      method: "POST", signal: controller.signal,
      headers: body !== undefined ? { "Content-Type": "application/json" } : {},
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      const data = await res.json().catch(() => null);
      throw new ApiError(res.status, errorText(data, res.status));
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    outer: while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        const data = chunk.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trimStart()).join("\n");
        if (!data) continue;
        let ev; try { ev = JSON.parse(data); } catch { continue; }
        switch (ev.type) {
          case "start": m.id = ev.message_id; wrap.dataset.id = ev.message_id; meta.sources = ev.sources || []; break;
          case "token": text += ev.text; schedule(); break;
          case "thinking": thinking += ev.text; schedule(); break;
          case "done": meta.stats = ev.stats; break;
          case "stopped": meta.stopped = true; break;
          case "error": meta.error = ev.error; break;
          case "end": break outer;
        }
      }
    }
  } catch (e) {
    if (e.name === "AbortError") meta.stopped = true;
    else meta.error = e.message;
  } finally {
    st.done = true;
    if (thinking) meta.thinking = thinking;
    m.content = text; m.meta = meta;
    S.messages.push(m);
    fillAssistant(wrap, text, meta, true, false);
    S.stream = null;
    setStreamingUI(false);
    $("#prompt").focus();
  }
}

async function stopStreaming() {
  const st = S.stream;
  if (!st) return;
  try { await api("POST", `/api/chats/${st.chatId}/stop`); } catch { /* abort anyway */ }
  // give the server a moment to send "stopped" so the partial answer is saved cleanly, then abort
  const t0 = Date.now();
  while (!st.done && Date.now() - t0 < 1500) await new Promise((r) => setTimeout(r, 50));
  if (!st.done) st.controller.abort();
}

// ---- documents
function unitLabel(d) {
  const n = d.n_units;
  if (d.kind === "pdf") return plural(n, "page");
  if (d.kind === "markdown") return plural(n, "section");
  return plural(n, "part");
}

function renderChips(extra = []) {
  const box = $("#doc-chips");
  box.replaceChildren(...S.docs.map((d) => {
    const rm = el("button", { type: "button", "aria-label": `Remove ${d.filename}`, title: "Remove", text: "✕" });
    rm.addEventListener("click", () => removeDoc(d));
    return el("span", { class: "chip", dataset: { id: d.id }, title: d.filename },
      el("span", { class: "chip-name", dir: "auto", text: d.filename }),
      el("span", { class: "chip-meta", text: unitLabel(d) }), rm);
  }), ...extra);
}

async function removeDoc(d) {
  try { await api("DELETE", `/api/documents/${d.id}`); } catch (e) { toast(e.message, "error"); return; }
  S.docs = S.docs.filter((x) => x.id !== d.id);
  renderChips();
}

async function uploadFiles(files) {
  files = [...files];
  if (!files.length) return;
  let cid;
  try { cid = await ensureChat(); } catch (e) { toast(e.message, "error"); return; }
  for (const f of files) {
    const tmp = el("span", { class: "chip uploading" }, el("span", { class: "chip-name", dir: "auto", text: f.name }), el("span", { class: "chip-meta", text: "uploading…" }));
    renderChips([tmp]);
    const fd = new FormData();
    fd.append("file", f, f.name);
    try {
      const d = await api("POST", `/api/chats/${cid}/documents`, fd);
      if (S.chatId === cid) S.docs.push(d);
    } catch (e) {
      toast(`Couldn't add ${f.name}: ${e.message}`, "error", 8000);
    }
    renderChips();
  }
  loadChats();
}

function autoGrow(ta) {
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 220) + "px";
}

// ================================================================== PROJECT MODE
const STATUS_LABEL = {
  queued: ["Working", "working"], planning: ["Working", "working"], running: ["Working", "working"], verifying: ["Working", "working"],
  awaiting_approval: ["Waiting for approval", "approval"], done: ["Finished", "done"], failed: ["Failed", "failed"],
  stopped: ["Stopped", "stopped"], paused: ["Paused", "paused"], error: ["Error", "error"],
};
const STEP_LABEL = { pending: "Pending", in_progress: "In progress", done: "Done", skipped: "Skipped", "done*": "Closed at verification" };
const ACTIVE = new Set(["queued", "planning", "running", "verifying"]);

// Current task view state
const T = {
  id: null, lastSeq: 0, es: null, reconnectTimer: null, snap: null, cmds: new Map(),
  snapTimer: null, snapLast: 0, changesTimer: null, diffPath: null, termStick: true, feedStick: true, gen: 0,
};

async function loadTasks() {
  try { S.tasks = await api("GET", "/api/tasks"); } catch (e) { toast(e.message, "error"); return; }
  renderTaskList();
}

function renderTaskList() {
  const ul = $("#task-list");
  ul.replaceChildren(...S.tasks.map((t) => {
    const [label, cls] = STATUS_LABEL[t.status] || [t.status, ""];
    const li = el("li", { class: "item" + (t.id === S.taskId ? " active" : ""), dataset: { id: t.id } });
    const main = el("button", { type: "button", class: "item-main", "aria-current": t.id === S.taskId ? "true" : null },
      el("span", { class: "item-title", dir: "auto", text: t.title }),
      el("span", { class: "item-sub" }, el("span", { class: "badge", dataset: { status: cls }, text: label })));
    main.addEventListener("click", () => selectTask(t.id));
    li.append(main);
    return li;
  }));
  $("#task-list-empty").hidden = S.tasks.length > 0;
}

function showNewTaskForm() {
  closeTaskStream();
  S.taskId = null; T.id = null;
  setHash(); renderTaskList();
  $("#task-form").hidden = false;
  $("#task-chat").hidden = true;
  $("#task-empty").hidden = true;
  $("#workspace").hidden = true;
  $("#tf-error").hidden = true;
  setTimeout(() => $("#tf-folder").focus(), 0);
}

async function submitTask(ev) {
  ev.preventDefault();
  const body = {
    folder: $("#tf-folder").value.trim(), test_cmd: $("#tf-test").value.trim(),
    instruction: $("#tf-instruction").value.trim(),
  };
  const title = $("#tf-title").value.trim();
  if (title) body.title = title;
  const err = $("#tf-error");
  err.hidden = true;
  if (!body.folder || !body.instruction) { err.textContent = "Folder and instruction are required."; err.hidden = false; return; }
  const btn = $("#tf-submit");
  btn.disabled = true; btn.textContent = "Copying folder…";
  try {
    const snap = await api("POST", "/api/tasks", body);
    $("#tf-instruction").value = ""; $("#tf-title").value = "";
    await loadTasks();
    await selectTask(snap.id);
  } catch (e) {
    err.textContent = e.message; err.hidden = false;
  } finally {
    btn.disabled = false; btn.textContent = "Start task";
  }
}

function closeTaskStream() {
  if (T.es) { T.es.close(); T.es = null; }
  clearTimeout(T.reconnectTimer); clearTimeout(T.snapTimer); clearTimeout(T.changesTimer);
}

async function selectTask(id) {
  closeTaskStream();
  const gen = ++T.gen;
  Object.assign(T, { id, lastSeq: 0, snap: null, cmds: new Map(), diffPath: null, termStick: true, feedStick: true });
  S.taskId = id;
  setHash(); renderTaskList();
  $("#task-form").hidden = true;
  $("#task-empty").hidden = true;
  $("#task-chat").hidden = false;
  $("#workspace").hidden = S.wsHidden;
  $("#ws-reopen").hidden = !S.wsHidden;
  $("#feed").replaceChildren();
  $("#task-messages").replaceChildren();
  $("#terminal").replaceChildren(el("p", { class: "muted pad", text: "No commands yet." }));
  $("#change-list").replaceChildren();
  $("#diff-title").textContent = "";
  $("#diff-view").replaceChildren(el("p", { class: "muted pad", text: "Select a file to see its changes." }));
  let snap, events;
  try {
    [snap, events] = await Promise.all([api("GET", `/api/tasks/${id}`), api("GET", `/api/tasks/${id}/timeline?after=0`)]);
  } catch (e) {
    if (gen !== T.gen) return;
    toast(e.status === 404 ? "That task no longer exists." : e.message, "error");
    if (e.status === 404) { loadTasks(); showNewTaskForm(); }
    return;
  }
  if (gen !== T.gen) return;
  T.snap = snap;
  renderSnapshot();
  for (const ev of events) handleEvent(ev, true);
  scrollFeedBottom(true); scrollTermBottom(true);
  refreshChanges();
  openTaskStream();
}

function openTaskStream() {
  if (!T.id) return;
  if (T.es) T.es.close();
  const id = T.id, gen = T.gen;
  const es = new EventSource(`/api/tasks/${id}/events?after=${T.lastSeq}`);
  T.es = es;
  es.addEventListener("ev", (e) => {
    if (gen !== T.gen) return;
    let ev; try { ev = JSON.parse(e.data); } catch { return; }
    handleEvent(ev, false);
  });
  es.onerror = () => {
    if (gen !== T.gen) return;
    if (es.readyState === EventSource.CLOSED) {
      // browser gave up: reconnect manually from the last seq we saw
      clearTimeout(T.reconnectTimer);
      T.reconnectTimer = setTimeout(() => { if (gen === T.gen && T.es === es) openTaskStream(); }, 2000);
    }
  };
}

const SNAP_KINDS = new Set(["status", "stage", "plan", "step", "report", "finish", "applied", "approval", "decision_user", "user", "error", "info", "task"]);
const CHANGE_KINDS = new Set(["edit", "applied", "report"]);

function handleEvent(ev, replay) {
  if (!ev || typeof ev.seq !== "number" || ev.seq <= T.lastSeq) return;  // dedupe
  T.lastSeq = ev.seq;
  if (ev.kind === "cmd_output") { termOutput(ev); return; }
  if (ev.kind === "cmd_start") termStart(ev);
  if (ev.kind === "cmd_end") termEnd(ev);
  addFeedRow(ev);
  addConversation(ev);
  if (!replay) {
    if (SNAP_KINDS.has(ev.kind)) scheduleSnapshot();
    if (CHANGE_KINDS.has(ev.kind)) scheduleChanges();
  }
}

function scheduleSnapshot() {
  if (T.snapTimer) return;
  const wait = Math.max(0, 500 - (Date.now() - T.snapLast));
  T.snapTimer = setTimeout(async () => {
    T.snapTimer = null; T.snapLast = Date.now();
    const id = T.id, gen = T.gen;
    try {
      const snap = await api("GET", `/api/tasks/${id}`);
      if (gen !== T.gen) return;
      const statusChanged = !T.snap || T.snap.status !== snap.status;
      T.snap = snap; renderSnapshot();
      if (statusChanged) loadTasks();
    } catch { /* next event retries */ }
  }, wait);
}

function scheduleChanges() {
  clearTimeout(T.changesTimer);
  T.changesTimer = setTimeout(refreshChanges, 400);
}

// ---- snapshot-driven UI
function renderSnapshot() {
  const s = T.snap;
  if (!s) return;
  $("#task-title").textContent = s.title;
  $("#task-folder").textContent = s.folder + (s.test_cmd ? `   ·   tests: ${s.test_cmd}` : "");
  const [label, cls] = STATUS_LABEL[s.status] || [s.status, ""];
  const badge = $("#ws-status");
  badge.textContent = label; badge.dataset.status = cls;
  badge.title = `status: ${s.status}, stage: ${s.stage}`;

  // stepper
  const stages = (s.stages || ["plan", "execute", "verify", "done"]).slice();
  if (s.stage === "repair" || (s.repairs || 0) > 0) stages.splice(stages.indexOf("verify"), 0, "repair");
  const cur = stages.indexOf(s.stage);
  const finished = s.stage === "done";
  $("#ws-stepper").replaceChildren(...stages.map((st, i) => {
    const cls2 = [st === "repair" ? "repair" : "",
      finished ? (st === "done" ? "current" : "complete") : i < cur ? "complete" : i === cur ? "current" : "",
      st === "done" && finished && s.status === "failed" ? "failed" : ""].filter(Boolean).join(" ");
    return el("li", { class: cls2, "aria-current": i === cur ? "step" : null, text: st === "done" ? "Done" : st[0].toUpperCase() + st.slice(1) });
  }));

  // plan steps
  const steps = s.plan_steps || [];
  $("#ws-plan").replaceChildren(...(steps.length ? steps.map((p) => el("li", { dataset: { status: p.status, n: p.n } },
    el("span", { class: "pst", text: STEP_LABEL[p.status] || p.status }),
    el("span", { class: "ptext", dir: "auto", text: `${p.n}. ${p.text}` })))
    : [el("li", { class: "muted", text: s.stage === "plan" ? "Planning…" : "No plan steps." })]));

  // approval
  const waiting = s.status === "awaiting_approval" && s.pending && !s.pending.decision;
  $("#ws-approval").hidden = !waiting;
  if (waiting) {
    const p = s.pending;
    $("#ws-approval-text").textContent = p.name === "run_command" ? `$ ${p.args.command}` : p.name === "delete_file" ? `Delete file: ${p.args.path}` : `${p.name} ${JSON.stringify(p.args)}`;
  }

  // controls
  const active = s.running || ACTIVE.has(s.status);
  $("#ws-stop").hidden = !(active || s.status === "awaiting_approval");
  $("#ws-resume").hidden = !(!s.running && ["paused", "stopped", "error"].includes(s.status) && s.stage !== "done");
  $("#ws-apply").hidden = !!s.running;
  $("#ws-apply").textContent = s.applied ? "Apply again" : "Apply changes to folder";

  // follow-up
  $("#followup").hidden = !!s.running || s.status === "awaiting_approval";
  $("#followup-busy").hidden = !s.running;
  $("#term-live").hidden = !s.running;
}

// ---- conversation (left pane), built from events
function addConversation(ev) {
  const box = $("#task-messages");
  let node = null;
  switch (ev.kind) {
    case "task": {
      const first = T.snap && T.snap.chat && T.snap.chat[0];
      node = el("div", { class: "msg user" }, el("div", { class: "bubble", dir: "auto", text: (first && first.content) || (T.snap && T.snap.instruction) || "" }));
      break;
    }
    case "user":
      node = el("div", { class: "msg user" }, el("div", { class: "bubble", dir: "auto", text: ev.text }));
      break;
    case "decision":
      node = el("div", { class: "msg assistant small" }, el("div", { class: "bubble", dir: "auto", text: ev.text }));
      break;
    case "approval":
      node = el("div", { class: "msg system" }, el("div", { class: "bubble", dir: "auto", text: `Needs your approval: ${ev.text}` }));
      break;
    case "decision_user":
      node = el("div", { class: "msg system" }, el("div", { class: "bubble", text: `You ${ev.approved ? "approved" : "denied"} ${ev.name === "run_command" ? "the command" : ev.name}.` }));
      break;
    case "error":
      node = el("div", { class: "msg assistant error" }, el("div", { class: "bubble", dir: "auto", text: ev.text }));
      break;
    case "applied":
      node = el("div", { class: "msg system" }, el("div", { class: "bubble", text: ev.files && ev.files.length ? `Applied to your folder: ${ev.files.join(", ")}` : "Nothing to apply." }));
      break;
    case "report":
      node = reportEl(ev);
      break;
    default:
      if (ev.kind === "info" && /^Stopped by user/.test(ev.text || "")) {
        node = el("div", { class: "msg system" }, el("div", { class: "bubble", text: ev.text }));
      }
  }
  if (!node) return;
  node.dataset.seq = ev.seq;
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  box.append(node);
  if (atBottom) box.scrollTop = box.scrollHeight;
}

function reportEl(r) {
  const wrap = el("div", { class: "msg assistant report-msg" });
  wrap.append(el("div", { class: "who" }, el("span", { "data-name": "", text: S.name }), " · report"));
  const bubble = el("div", { class: "bubble report" });
  // Facts box: ONLY values recorded by the app (not the model's words)
  const files = r.changed_files || [];
  const passed = r.tests_passed === true ? el("span", { class: "pass", text: "Passed" })
    : r.tests_passed === false ? el("span", { class: "fail", text: "Failed" }) : el("span", { class: "muted", text: "No tests run" });
  const dl = el("dl", {},
    el("dt", { text: "Changed files" }),
    el("dd", {}, files.length ? el("ul", {}, ...files.map((f) => el("li", {}, el("span", { class: "mono", text: f.path }), ` (${f.change})`))) : "None"),
    el("dt", { text: "Tests" }), el("dd", { class: "facts-tests" }, passed),
    el("dt", { text: "Exit code" }), el("dd", { class: "mono", text: r.tests_exit_code === null || r.tests_exit_code === undefined ? "–" : String(r.tests_exit_code) }),
    el("dt", { text: "Repairs" }), el("dd", { text: String(r.repairs ?? 0) }),
    el("dt", { text: "Elapsed" }), el("dd", { text: r.elapsed_s !== undefined ? `${r.elapsed_s}s` : "–" }));
  bubble.append(el("section", { class: "facts", "aria-label": "Facts recorded by the app" },
    el("h3", { text: "Facts (recorded by the app)" }), dl));
  const review = el("section", { class: "review" },
    el("h3", { class: "review-title" }, "Model review", r.verdict ? el("span", { class: "verdict", style: "margin-inline-start:8px", text: r.verdict }) : null));
  const md = el("div", { class: "md", dir: "auto" });
  renderMarkdown(md, r.model_review || "(no review)");
  review.append(md);
  bubble.append(review);
  if (r.claim) {
    const d = el("details", { class: "thinking" }, el("summary", { text: "Worker's own summary" }), el("div", { class: "thinking-body", dir: "auto", text: r.claim }));
    bubble.append(d);
  }
  wrap.append(bubble);
  return wrap;
}

// ---- activity feed
const KIND_LABEL = {
  task: "task", status: "status", stage: "stage", plan: "plan", step: "step", decision: "thinking", list: "list",
  read: "read", search: "search", edit: "edit", tool: "tool", approval: "approval", decision_user: "you",
  cmd_start: "run", cmd_end: "exit", finish: "finish", report: "report", info: "info", error: "error", user: "you", applied: "applied",
};

function fileLink(path) {
  const b = el("button", { type: "button", class: "file-link", text: path, title: `Show changes in ${path}` });
  b.addEventListener("click", (e) => { e.stopPropagation(); openFileDiff(path); });
  return b;
}

function feedContent(ev) {
  // returns {text: Node[], detail: () => Node | null, cls}
  const mono = (s) => el("span", { class: "mono", text: s });
  switch (ev.kind) {
    case "task": return { text: [`Task created · ${plural(ev.files || 0, "file")} copied to a private workspace`], detail: () => pre(`Folder: ${ev.folder}\nTest command: ${ev.test_cmd || "(none)"}`) };
    case "status": return { text: [`Status → ${(STATUS_LABEL[ev.status] || [ev.status])[0]}`, ev.note ? ` · ${ev.note}` : ""] };
    case "stage": return { text: [`Stage → ${ev.stage}`], cls: ev.stage === "repair" ? "bad" : "" };
    case "plan": return { text: [`Plan ready · ${plural((ev.steps || []).length, "step")}`], detail: () => mdBlock(ev.text) };
    case "step": return { text: [`Step ${ev.step} → ${STEP_LABEL[ev.status] || ev.status}: `, el("span", { dir: "auto", text: ev.text || "" })] };
    case "decision": return { text: [el("span", { dir: "auto", text: ev.text })] };
    case "list": return { text: ["Listed ", mono(ev.path || "."), ` · ${plural(ev.count || 0, "file")}`], detail: () => pre(ev.detail) };
    case "read":
      if (ev.error) return { text: ["Read ", fileLink(ev.path), " failed"], cls: "bad", detail: () => pre(ev.error) };
      return { text: ["Read ", fileLink(ev.path), ` · ${plural(ev.lines || 0, "line")}`], detail: () => pre(ev.detail) };
    case "search": return { text: ["Searched ", mono(ev.pattern), ev.glob ? [" in ", mono(ev.glob)] : "", ` · ${plural(ev.count || 0, "hit")}`], detail: () => searchHits(ev.detail) };
    case "edit":
      if (ev.error) return { text: ["Edit ", fileLink(ev.path), " failed"], cls: "bad", detail: () => pre(ev.error) };
      return {
        text: [ev.op === "delete" ? "Deleted " : ev.op === "write_file" ? "Wrote " : "Edited ", fileLink(ev.path), " ",
          el("span", { class: "pass", text: `+${ev.added || 0}` }), " ", el("span", { class: "fail", text: `−${ev.removed || 0}` })],
        detail: () => {
          const d = el("div");
          const v = el("div", { class: "diff-view" }); renderDiff(v, ev.diff || "");
          const b = el("button", { type: "button", class: "btn btn-sm", text: "Open this edit in the diff viewer" });
          b.addEventListener("click", (e) => { e.stopPropagation(); showEventDiff(ev); });
          d.append(v, b); return d;
        },
      };
    case "tool": return { text: [`Tool ${ev.name} failed`], cls: "bad", detail: () => pre(`${ev.error || ""}\n\nargs: ${JSON.stringify(ev.args, null, 2)}`) };
    case "approval": return { text: [el("strong", { text: "Needs approval: " }), mono(ev.text || "")], detail: () => pre(JSON.stringify(ev.args, null, 2)) };
    case "decision_user": return { text: [`You ${ev.approved ? "approved" : "denied"} ${ev.name}`], cls: ev.approved ? "good" : "bad" };
    case "cmd_start": return { text: [mono(`$ ${shortCmd(ev.command)}`), el("span", { class: "muted", text: `  (${ev.label})` })], detail: () => pre(ev.command) };
    case "cmd_end": {
      const st = ev.killed ? `stopped (${ev.killed})` : `exit ${ev.exit_code}`;
      return {
        text: [`Command ${ev.killed ? "" : "finished · "}`, el("strong", { class: ev.killed ? "" : ev.exit_code === 0 ? "pass" : "fail", text: st }), ` · ${ev.seconds}s`,
          ev.failures && ev.failures.length ? ` · ${plural(ev.failures.length, "failure")}` : ""],
        cls: ev.killed ? "" : ev.exit_code === 0 ? "good" : "bad",
        detail: ev.failures && ev.failures.length ? () => pre(ev.failures.join("\n")) : null,
      };
    }
    case "finish": return { text: ["Worker finished: ", el("span", { dir: "auto", text: shortCmd(ev.text, 140) })], detail: () => mdBlock(ev.text) };
    case "report": return {
      text: ["Report · tests ", ev.tests_passed === true ? el("strong", { class: "pass", text: "passed" }) : ev.tests_passed === false ? el("strong", { class: "fail", text: "failed" }) : "not run",
        ` · ${plural((ev.changed_files || []).length, "changed file")}`, ev.verdict ? ` · reviewer: ${ev.verdict}` : ""],
      detail: () => pre(ev.test_tail || ""),
    };
    case "info": return { text: [el("span", { dir: "auto", text: ev.text })] };
    case "error": return { text: [el("span", { dir: "auto", text: ev.text })], cls: "bad" };
    case "user": return { text: ["Follow-up: ", el("span", { dir: "auto", text: ev.text })] };
    case "applied": return { text: [`Applied to folder: ${(ev.files || []).join(", ") || "nothing to apply"}`], cls: "good" };
    default: return { text: [JSON.stringify(ev)] };
  }
}

function pre(s) { return s ? el("pre", { text: s }) : null; }
function mdBlock(s) { const d = el("div", { class: "md", dir: "auto" }); renderMarkdown(d, s || ""); return d; }
function searchHits(detail) {
  if (!detail) return null;
  const box = el("pre");
  for (const line of detail.split("\n")) {
    const m = line.match(/^([^:\n]+):(\d+):(.*)$/);
    if (m) box.append(fileLink(m[1]), `:${m[2]}:${m[3]}\n`);
    else box.append(line + "\n");
  }
  return box;
}

function addFeedRow(ev) {
  const feed = $("#feed");
  const c = feedContent(ev);
  const row = el("li", { class: `feed-row ${c.cls || ""}`, dataset: { seq: ev.seq, kind: ev.kind } });
  const line = el("div", { class: "feed-line" },
    el("time", { class: "feed-time", datetime: new Date(ev.t * 1000).toISOString(), text: fmtTime(ev.t) }),
    el("span", { class: "feed-kind", text: KIND_LABEL[ev.kind] || ev.kind }),
    el("span", { class: "feed-text" }, ...c.text));
  row.append(line);
  if (c.detail) {
    row.classList.add("expandable");
    const caret = el("span", { class: "feed-caret", "aria-hidden": "true", text: "▶" });
    line.append(caret);
    line.tabIndex = 0;
    line.setAttribute("role", "button");
    line.setAttribute("aria-expanded", "false");
    const toggle = () => {
      const open = row.classList.toggle("open");
      line.setAttribute("aria-expanded", String(open));
      let d = $(".feed-detail", row);
      if (open && !d) { const n = c.detail(); d = el("div", { class: "feed-detail" }, n || el("p", { class: "muted", text: "No details." })); row.append(d); }
      if (d) d.hidden = !open;
    };
    line.addEventListener("click", toggle);
    line.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
  }
  const stick = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
  feed.append(row);
  if (stick) feed.scrollTop = feed.scrollHeight;
}

function scrollFeedBottom() { const f = $("#feed"); f.scrollTop = f.scrollHeight; }

// ---- terminal
function termBlock(cmdId, command, label) {
  let b = T.cmds.get(cmdId);
  if (b) return b;
  const term = $("#terminal");
  const ph = $("p.muted", term); if (ph) ph.remove();
  const badge = el("span", { class: "exit-badge running", text: "running" });
  const out = el("pre", { class: "term-out" });
  const node = el("div", { class: "term-block", dataset: { cmd: cmdId } },
    el("div", { class: "term-head" }, el("span", { class: "term-cmd", text: `$ ${command || ""}` }), el("span", { class: "term-label", text: label || "" }), badge),
    out);
  term.append(node);
  b = { node, out, badge, partial: "", partialNode: null };
  T.cmds.set(cmdId, b);
  return b;
}

function termStart(ev) { termBlock(ev.cmd_id, ev.command, ev.label); scrollTermBottom(); }

function classifyLine(line) {
  if (/^(FAILED|ERROR)\b/.test(line) || /\bfailed\b.*\bin [\d.]+s/.test(line) || /^E\s/.test(line)) return "fail-line";
  if (/\bpassed\b.*\bin [\d.]+s/.test(line) && !/failed/.test(line)) return "pass-line";
  return "";
}

function appendLines(b, text) {
  const all = b.partial + text;
  const parts = all.split("\n");
  b.partial = parts.pop();
  if (b.partialNode) { b.partialNode.remove(); b.partialNode = null; }
  const frag = document.createDocumentFragment();
  for (const line of parts) {
    const cls = classifyLine(line);
    frag.append(cls ? el("span", { class: cls, text: line + "\n" }) : document.createTextNode(line + "\n"));
  }
  b.out.append(frag);
  if (b.partial) { b.partialNode = document.createTextNode(b.partial); b.out.append(b.partialNode); }
}

function termOutput(ev) {
  const b = termBlock(ev.cmd_id, "", "");
  appendLines(b, ev.text || "");
  scrollTermBottom();
}

function termEnd(ev) {
  const b = termBlock(ev.cmd_id, ev.command, ev.label);
  if (b.partial) { const p = b.partial; b.partial = ""; if (b.partialNode) { b.partialNode.remove(); b.partialNode = null; } appendLines(b, p + "\n"); }
  if (ev.killed) { b.badge.className = "exit-badge stopped"; b.badge.textContent = /stopped/.test(ev.killed) ? "stopped" : ev.killed; }
  else { b.badge.className = `exit-badge ${ev.exit_code === 0 ? "ok" : "bad"}`; b.badge.textContent = `exit ${ev.exit_code}`; }
  b.badge.title = `${ev.seconds}s`;
  b.node.dataset.exit = ev.killed ? "stopped" : String(ev.exit_code);
  if (ev.failures && ev.failures.length) {
    b.node.append(el("div", { class: "term-failures" }, el("strong", { text: "Failures" }), ...ev.failures.map((f) => el("div", { text: f }))));
  }
  scrollTermBottom();
}

function scrollTermBottom(force) {
  const t = $("#terminal");
  if (force || T.termStick) t.scrollTop = t.scrollHeight;
}

// ---- changes + diff viewer
async function refreshChanges() {
  if (!T.id) return;
  const id = T.id, gen = T.gen;
  let list;
  try { list = await api("GET", `/api/tasks/${id}/changes`); } catch { return; }
  if (gen !== T.gen) return;
  T.changes = list;
  const ul = $("#change-list");
  ul.replaceChildren(...(list.length ? list.map((c) => {
    const b = el("button", { type: "button", "aria-current": c.path === T.diffPath ? "true" : null, title: c.path },
      el("span", { class: `change-tag ${c.change}`, text: c.change[0].toUpperCase() }), el("span", { text: c.path }));
    b.addEventListener("click", () => openFileDiff(c.path));
    return el("li", {}, b);
  }) : [el("li", { class: "muted small pad", text: "No changes yet." })]));
  $("#tab-changes").textContent = list.length ? `Changes (${list.length})` : "Changes";
  if (T.diffPath && T.diffMode === "file") loadFileDiff(T.diffPath, false);
}

async function openFileDiff(path) {
  showTab("changes");
  T.diffPath = path; T.diffMode = "file";
  for (const b of $$("#change-list button")) b.setAttribute("aria-current", String(b.title === path));
  await loadFileDiff(path, true);
}

async function loadFileDiff(path, showLoading) {
  const id = T.id, gen = T.gen;
  const view = $("#diff-view");
  $("#diff-title").textContent = `${path} · compared with your folder`;
  if (showLoading) view.replaceChildren(el("p", { class: "muted pad", text: "Loading…" }));
  try {
    const r = await api("GET", `/api/tasks/${id}/diff?path=${encodeURIComponent(path)}`);
    if (gen !== T.gen || T.diffPath !== path) return;
    if (!r.diff) view.replaceChildren(el("p", { class: "muted pad", text: `No changes to ${path}.` }));
    else renderDiff(view, r.diff);
  } catch (e) {
    view.replaceChildren(el("p", { class: "fail pad", text: e.message }));
  }
}

function showEventDiff(ev) {
  showTab("changes");
  T.diffPath = ev.path; T.diffMode = "event";
  for (const b of $$("#change-list button")) b.setAttribute("aria-current", "false");
  $("#diff-title").textContent = `${ev.path} · single edit at ${fmtTime(ev.t)}`;
  renderDiff($("#diff-view"), ev.diff || "");
}

function renderDiff(view, text) {
  const table = el("table", { class: "diff-table" });
  const tb = el("tbody");
  table.append(tb);
  let oldN = 0, newN = 0;
  const row = (cls, a, b, sign, code) => tb.append(el("tr", { class: cls },
    el("td", { class: "ln", text: a }), el("td", { class: "ln", text: b }), el("td", { class: "code", text: sign + code })));
  for (const line of (text || "").replace(/\n$/, "").split("\n")) {
    if (line.startsWith("--- ")) continue;
    if (line.startsWith("+++ ")) { tb.append(el("tr", { class: "file" }, el("td", { colspan: "3", text: line.slice(4).replace(/^b\//, "") }))); continue; }
    const h = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$/);
    if (h) { oldN = +h[1]; newN = +h[2]; tb.append(el("tr", { class: "hunk" }, el("td", { colspan: "3", text: line }))); continue; }
    if (line.startsWith("+")) row("add", "", newN++, "+", line.slice(1));
    else if (line.startsWith("-")) row("del", oldN++, "", "-", line.slice(1));
    else if (line.startsWith("\\")) row("meta", "", "", "", line);
    else if (line.startsWith("Binary file")) row("meta", "", "", "", line);
    else row("ctx", oldN++, newN++, " ", line.slice(1));
  }
  view.replaceChildren(text ? table : el("p", { class: "muted pad", text: "Empty diff." }));
}

// ---- tabs
function showTab(name) {
  for (const t of ["activity", "changes", "terminal"]) {
    $(`#tab-${t}`).setAttribute("aria-selected", String(t === name));
    $(`#panel-${t}`).hidden = t !== name;
  }
  if (name === "terminal") scrollTermBottom();
  if (name === "changes") refreshChanges();
  if (S.wsHidden) toggleWorkspace(true);
}

function toggleWorkspace(show) {
  S.wsHidden = !show;
  $("#workspace").hidden = !show || !T.id;
  $("#ws-reopen").hidden = show;
  if (show && T.id) {
    if (!T.es || T.es.readyState === EventSource.CLOSED) openTaskStream();  // reconnect if needed
    scheduleSnapshot();
    setTimeout(() => { scrollFeedBottom(); scrollTermBottom(); }, 0);
  }
}

// ---- task actions
async function taskAction(path, body, okMsg) {
  if (!T.id) return;
  try {
    await api("POST", `/api/tasks/${T.id}/${path}`, body);
    if (okMsg) toast(okMsg);
  } catch (e) { toast(e.message, "error", 8000); }
  scheduleSnapshot();
}

async function applyTask() {
  if (!T.id) return;
  let list;
  try { list = await api("GET", `/api/tasks/${T.id}/changes`); } catch (e) { toast(e.message, "error"); return; }
  if (!list.length) { toast("There are no changes to apply."); return; }
  const body = [
    el("p", {}, "These files will be written to ", el("span", { class: "mono", text: T.snap ? T.snap.folder : "your folder" }), ":"),
    el("ul", { class: "apply-files" }, ...list.map((c) => el("li", {}, el("span", { class: "mono", text: c.path }), ` (${c.change})`))),
    el("p", { class: "muted small", text: "Files you changed yourself since the task started are never overwritten." }),
  ];
  if (!(await confirmDialog("Apply changes to your folder?", body, "Apply changes"))) return;
  try {
    const r = await api("POST", `/api/tasks/${T.id}/apply`);
    toast(`Applied ${plural(r.applied.length, "file")} to your folder.`);
  } catch (e) {
    const d = e.body && e.body.detail;
    if (e.status === 409 && d && d.conflicts) {
      await confirmDialog("Nothing was applied", [d.error || "Some files changed in your folder.",
        el("ul", {}, ...d.conflicts.map((p) => el("li", { class: "mono", text: p })))], "OK");
    } else toast(e.message, "error", 8000);
  }
  scheduleSnapshot(); refreshChanges();
}

async function deleteTask() {
  if (!T.id) return;
  const title = T.snap ? T.snap.title : "this task";
  if (!(await confirmDialog("Delete task?", [`“${title}” and its private workspace copy will be deleted. Your real folder is not touched.`], "Delete", true))) return;
  try { await api("DELETE", `/api/tasks/${T.id}`); } catch (e) { toast(e.message, "error"); return; }
  showNewTaskForm();
  loadTasks();
}

async function sendFollowUp(ev) {
  ev.preventDefault();
  const ta = $("#followup-input");
  const text = ta.value.trim();
  if (!text || !T.id) return;
  try {
    await api("POST", `/api/tasks/${T.id}/message`, { text });
    ta.value = ""; autoGrow(ta);
  } catch (e) { toast(e.message, "error"); }
  scheduleSnapshot();
}

// ================================================================== wiring
function wire() {
  $("#mode-direct").addEventListener("click", () => setMode("direct"));
  $("#mode-project").addEventListener("click", () => setMode("project"));
  $("#open-settings").addEventListener("click", openSettings);
  $("#status-pill").addEventListener("click", () => { refreshStatus(); });
  $("#settings-form").addEventListener("submit", saveSettings);
  $("#settings-cancel").addEventListener("click", () => $("#settings-dialog").close());
  $("#set-model").addEventListener("change", updateModelInfo);
  for (const r of $$("input[name=spm]")) r.addEventListener("change", updatePromptMode);

  // direct
  $("#new-chat").addEventListener("click", newChat);
  $("#composer").addEventListener("submit", (e) => { e.preventDefault(); sendMessage(); });
  const ta = $("#prompt");
  ta.addEventListener("input", () => autoGrow(ta));
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendMessage(); }
  });
  $("#stop-btn").addEventListener("click", stopStreaming);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && S.stream && !document.querySelector("dialog[open]")) stopStreaming();
  });
  $("#attach-btn").addEventListener("click", () => $("#file-input").click());
  $("#file-input").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });
  const view = $("#direct-view"), overlay = $("#drop-overlay");
  let depth = 0;
  view.addEventListener("dragenter", (e) => { if ([...e.dataTransfer.types].includes("Files")) { depth++; overlay.hidden = false; e.preventDefault(); } });
  view.addEventListener("dragover", (e) => { if ([...e.dataTransfer.types].includes("Files")) e.preventDefault(); });
  view.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) overlay.hidden = true; });
  view.addEventListener("drop", (e) => {
    e.preventDefault(); depth = 0; overlay.hidden = true;
    if (S.stream) { toast("Wait for the answer to finish before adding files."); return; }
    if (e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
  });

  // project
  $("#new-task").addEventListener("click", showNewTaskForm);
  $("#task-form").addEventListener("submit", submitTask);
  $("#ws-close").addEventListener("click", () => toggleWorkspace(false));
  $("#ws-reopen").addEventListener("click", () => toggleWorkspace(true));
  $("#ws-stop").addEventListener("click", () => taskAction("stop", undefined, "Stopping…"));
  $("#ws-resume").addEventListener("click", () => taskAction("resume"));
  $("#ws-approve").addEventListener("click", () => taskAction("approve", { approved: true }));
  $("#ws-deny").addEventListener("click", () => taskAction("approve", { approved: false }));
  $("#ws-apply").addEventListener("click", applyTask);
  $("#ws-delete").addEventListener("click", deleteTask);
  $("#followup").addEventListener("submit", sendFollowUp);
  const fu = $("#followup-input");
  fu.addEventListener("input", () => autoGrow(fu));
  fu.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#followup").requestSubmit(); } });
  for (const t of ["activity", "changes", "terminal"]) $(`#tab-${t}`).addEventListener("click", () => showTab(t));
  $(".tabs").addEventListener("keydown", (e) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const tabs = $$(".tabs [role=tab]");
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    const n = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    n.focus(); n.click();
  });
  $("#terminal").addEventListener("scroll", () => {
    const t = $("#terminal");
    if (t.clientHeight) T.termStick = t.scrollHeight - t.scrollTop - t.clientHeight < 40;
  });

  window.addEventListener("hashchange", () => route(false));
}

async function route(initial) {
  const h = location.hash.slice(1);
  const [key, val] = h.split("=");
  if (key === "task" && val) {
    S.mode = "project"; document.body.dataset.mode = "project";
    setMode("project");
    if (S.taskId !== val || initial) await selectTask(val);
  } else if (key === "project") {
    setMode("project");
  } else {
    setMode("direct");
    if (key === "chat" && val && (S.chatId !== val || initial)) await selectChat(val);
  }
}

async function init() {
  wire();
  refreshStatus();
  setInterval(refreshStatus, 20000);
  // load the other list in the background so switching modes is instant
  loadChats(); loadTasks();
  await route(true);
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();
