// Fills the sidebar's "Your work" list and the attention count from work saved in this browser.
import { overview, readStore } from "./overview.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export function paintShell() {
  let o;
  try { o = overview(readStore(localStorage)); } catch { return; }
  const n = o.attention.filter((a) => a.tone === "attn").length;
  for (const el of document.querySelectorAll("[data-attn-count]")) { el.textContent = n; el.hidden = !n; el.title = `${n} need${n === 1 ? "s" : ""} your attention`; }
  for (const el of document.querySelectorAll("[data-attn-dot]")) el.hidden = !n;
  const list = document.querySelector("[data-side-work]");
  if (list && o.work.length) {
    list.innerHTML = o.work.map((w) => `<li><a href="${esc(w.next.href)}"><span>${esc(w.name)}</span><small>${esc(w.stage)}</small></a></li>`).join("");
  }
}
paintShell();
addEventListener("storage", paintShell);
window.mentisShell = { paint: paintShell };
