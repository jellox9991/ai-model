import { PRODUCT, PRODUCT_AR } from "./brand.js";
import { MentisChat } from "./chat-ui.js";
import { MODELS, DEFAULT_MODEL, modelInfo } from "./engine.js";
import { CHAT_INSTRUCTIONS } from "./prompts.js";

const $ = (id) => document.getElementById(id);
const mock = new URLSearchParams(location.search).get("mock") === "1";
const sel = $("model");
for (const m of MODELS) sel.append(new Option(m.label, m.id));
sel.value = localStorage.getItem("mentis.chat.model") || DEFAULT_MODEL;

function start() {
  window.mentis?.engine?.stop?.();
  const m = MODELS.find((x) => x.id === sel.value);
  $("modelNote").textContent = `License: ${m.license}. Needs about ${modelInfo(m.id)?.vramMB || "?"} MB of GPU memory.`;
  window.mentis = new MentisChat($("chat"), {
    site: { name: "Private · runs in your browser" },
    assistant: { name: `${PRODUCT} Chat`, scope: "general", model: sel.value, instructions: CHAT_INSTRUCTIONS,
      greeting: { en: `Hi, I'm ${PRODUCT}. Ask me anything.`, ar: `مرحباً، أنا ${PRODUCT_AR}. اسألني أي شيء.` } },
    faqs: [],
  }, { mock, panelOpen: innerWidth > 1100, research: () => $("research").checked, watch: () => $("watch").checked });
}
$("watch").checked = localStorage.getItem("mentis.chat.watch") === "1";
$("watch").onchange = () => localStorage.setItem("mentis.chat.watch", $("watch").checked ? "1" : "0");
sel.onchange = () => { localStorage.setItem("mentis.chat.model", sel.value); start(); };
$("newChat").onclick = start;
document.querySelectorAll(".try button").forEach((b) => (b.onclick = () => window.mentis.ask(b.textContent)));
start();
