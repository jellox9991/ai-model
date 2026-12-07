// Owner dashboard: edit FAQs and instructions, preview answers, export the config to publish.
import { PRODUCT } from "./brand.js";
import { MentisChat } from "./chat-ui.js";
import { loadPublishedConfig, validateConfig } from "./config-load.js";
import { parseFaqs, faqsToText } from "./faq-parse.js";
import { MODELS, DEFAULT_MODEL } from "./engine.js";

const $ = (id) => document.getElementById(id);
const KEY = "mentis.draft.v1";
const mock = new URLSearchParams(location.search).get("mock") === "1";
let chat = null;

const modelSel = $("model");
for (const m of MODELS) modelSel.append(new Option(`${m.label} — ${m.license}`, m.id));

function fill(c) {
  $("siteName").value = c.site.name || ""; $("siteUrl").value = c.site.url || ""; $("contact").value = c.site.contact || "";
  $("slug").value = c.slug || "my-site"; $("asstName").value = c.assistant.name || PRODUCT;
  $("instructions").value = c.assistant.instructions || ""; $("greetEn").value = c.assistant.greeting?.en || ""; $("greetAr").value = c.assistant.greeting?.ar || "";
  modelSel.value = c.assistant.model || DEFAULT_MODEL; $("faqs").value = faqsToText(c.faqs);
}

function current() {
  const { faqs, warnings } = parseFaqs($("faqs").value);
  const c = {
    version: 1, slug: ($("slug").value || "my-site").toLowerCase().replace(/[^a-z0-9-]/g, "-").replace(/^-+/, "").slice(0, 64) || "my-site",
    site: { name: $("siteName").value.trim(), url: $("siteUrl").value.trim(), contact: $("contact").value.trim() },
    assistant: { name: $("asstName").value.trim() || PRODUCT, instructions: $("instructions").value.trim(), model: modelSel.value,
      greeting: { en: $("greetEn").value.trim(), ar: $("greetAr").value.trim() } },
    faqs,
  };
  return { c, warnings };
}

function refreshStatus() {
  const { c, warnings } = current();
  $("faqCount").textContent = `${c.faqs.length} FAQ${c.faqs.length === 1 ? "" : "s"} parsed`;
  $("warnings").innerHTML = warnings.map((w) => `<li>${w.replace(/</g, "&lt;")}</li>`).join("");
  const base = new URL(".", location.href).href;
  $("embedScript").value = `<script src="${base}embed.js" data-config="${c.slug}" async></script>`;
  $("embedIframe").value = `<iframe src="${base}widget.html?config=${c.slug}" title="${c.assistant.name}" style="width:400px;height:640px;border:0;border-radius:16px" loading="lazy"></iframe>`;
  $("publishPath").textContent = `mentis-web/public/configs/${c.slug}.json`;
  localStorage.setItem(KEY, JSON.stringify(c));
}

function preview() {
  const { c } = current();
  chat?.engine?.stop?.();
  chat = new MentisChat($("preview"), validateConfig(structuredClone(c)), { mock, panelOpen: true });
  window.mentis = chat;
}

$("editor").addEventListener("input", refreshStatus);
$("previewBtn").onclick = preview;
$("download").onclick = () => {
  const { c } = current();
  const blob = new Blob([JSON.stringify(c, null, 2) + "\n"], { type: "application/json" });
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: `${c.slug}.json` });
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
$("reset").onclick = async () => { localStorage.removeItem(KEY); fill(await loadPublishedConfig("base-design")); refreshStatus(); preview(); };
for (const id of ["copyScript", "copyIframe"]) $(id).onclick = async (e) => {
  const ta = $(id === "copyScript" ? "embedScript" : "embedIframe");
  try { await navigator.clipboard.writeText(ta.value); e.target.textContent = "Copied"; } catch { ta.select(); e.target.textContent = "Press Ctrl+C"; }
  setTimeout(() => (e.target.textContent = "Copy"), 1500);
};

(async () => {
  let c = null;
  try { c = validateConfig(JSON.parse(localStorage.getItem(KEY) || "null")); } catch { c = null; }
  if (!c) c = await loadPublishedConfig("base-design");
  fill(c); refreshStatus(); preview();
})();
