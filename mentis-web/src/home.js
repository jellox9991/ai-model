// Overview page: Needs your attention, summary, your work. Built from this browser's saved work only.
import { overview, readStore, relTime } from "./overview.js";
import { openOnboarding } from "./onboard-ui.js";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const when = (iso) => iso ? `<time datetime="${esc(iso)}">${esc(relTime(iso))}</time>` : `<span class="muted">Not recorded</span>`;

function render() {
  const o = overview(readStore(localStorage));
  document.body.classList.toggle("returning", !o.empty);
  $("overview").hidden = o.empty;
  if (o.empty) return;
  $("pageTitle").textContent = "Overview";

  // Needs your attention
  const attn = o.attention;
  $("attnCount").textContent = attn.filter((a) => a.tone === "attn").length || "";
  $("attnCount").hidden = !attn.some((a) => a.tone === "attn");
  $("attnList").innerHTML = attn.length ? attn.map((a) => `
    <li class="attn-row ${a.tone}" data-kind="${esc(a.kind)}">
      <span class="flag" aria-hidden="true"></span>
      <div class="attn-main"><b class="attn-project">${esc(a.project)}</b><span class="attn-reason" dir="auto">${esc(a.reason)}</span></div>
      <span class="attn-when">${when(a.when)}</span>
      <a class="btn sm" href="${esc(a.action.href)}">${esc(a.action.label)}</a>
    </li>`).join("")
    : `<li class="empty-state">Nothing needs you right now. Every saved assistant and Studio project is up to date.</li>`;

  // Summary: three separate measures, each with an honest empty state
  const m = o.metrics;
  $("mContent").innerHTML = m.content
    ? `<b>${m.content.faqs}</b><span>FAQs</span><b>${m.content.pages}</b><span>page sections</span>` : "";
  $("mContentNote").textContent = m.content ? `In ${m.content.name}` : "No assistant draft in this browser.";
  $("mExamples").innerHTML = m.examples
    ? `<b>${m.examples.approved}</b><span>of ${m.examples.total} approved</span>` : "";
  $("mExamplesNote").textContent = m.examples ? `${m.examples.held} marked held-out, never trained on` : "No Studio project in this browser.";
  $("mChecks").innerHTML = m.checks ? `<b>${m.checks.passed}</b><span>of ${m.checks.total} passed</span>` : "";
  $("mChecksNote").innerHTML = m.checks ? `Last run ${when(m.checks.at)}${m.checks.stale ? " · content changed since" : ""}` : "Checks have not been run yet.";
  for (const [id, has] of [["cardContent", m.content], ["cardExamples", m.examples], ["cardChecks", m.checks]]) $(id).classList.toggle("is-empty", !has);

  // Your work
  $("workBody").innerHTML = o.work.map((w) => `
    <tr>
      <td><b>${esc(w.name)}</b>${w.sample ? ` <span class="pill soon">Sample content</span>` : ""}</td>
      <td data-l="Type">${esc(w.type)}</td>
      <td data-l="Stage"><span class="stage">${esc(w.stage)}</span></td>
      <td data-l="Updated">${when(w.updated)}</td>
      <td class="act"><a class="btn ghost sm" href="${esc(w.next.href)}">${esc(w.next.label)}</a></td>
    </tr>`).join("");
}
render();
addEventListener("storage", render);
document.getElementById("startSetup")?.addEventListener("click", () => openOnboarding({ force: true }));
// first visit with nothing saved: ask a few questions to set up the first assistant
if (overview(readStore(localStorage)).empty && !new URLSearchParams(location.search).has("nosetup")) openOnboarding();
addEventListener("pageshow", render);
