// Stepped first-run dialog: progress bar, Back, Skip, searchable choices. Opens on a first visit with no saved work.
import { QUESTIONS, ONBOARD_KEY, draftFromAnswers, loadAnswers } from "./onboarding.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const initials = (label) => label.replace(/[^A-Za-z ]/g, " ").trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || "•";
const ARROW_L = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12H5M11 6l-6 6 6 6"/></svg>`;
const ARROW_R = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`;
const SEARCH = `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/></svg>`;

export function openOnboarding({ force = false } = {}) {
  const prev = loadAnswers(localStorage);
  if (!force && prev) return null;
  const answers = { ...(prev?.answers || {}) };
  let i = 0;
  const dlg = document.createElement("dialog");
  dlg.className = "onboard";
  dlg.setAttribute("aria-labelledby", "obTitle");
  document.body.append(dlg);

  const save = (status) => { try { localStorage.setItem(ONBOARD_KEY, JSON.stringify({ status, answers, at: new Date().toISOString() })); } catch { /* storage blocked */ } };
  const close = (status) => { save(status); dlg.close(); dlg.remove(); };

  function finish() {
    save("done");
    const d = draftFromAnswers(answers);
    const q = new URLSearchParams({ template: d.template, from: "onboarding" });
    location.href = `builder.html?${q}#${d.step}`;
  }
  const next = () => { if (i < QUESTIONS.length - 1) { i++; render(); } else finish(); };

  function render() {
    const q = QUESTIONS[i];
    const bars = QUESTIONS.map((_, k) => `<i class="${k <= i ? "on" : ""}"></i>`).join("");
    dlg.innerHTML = `
      <div class="ob-top">
        <button type="button" class="ob-icon" data-act="back" aria-label="Back" ${i === 0 ? "disabled" : ""}>${ARROW_L}</button>
        <div class="ob-progress" role="progressbar" aria-valuemin="1" aria-valuemax="${QUESTIONS.length}" aria-valuenow="${i + 1}" aria-label="Step ${i + 1} of ${QUESTIONS.length}">${bars}</div>
        <button type="button" class="ob-skip" data-act="skip">Skip ${ARROW_R}</button>
      </div>
      <h2 id="obTitle">${esc(q.title)}</h2>
      <p class="ob-hint">${esc(q.hint)}</p>
      ${q.input ? `
        <form class="ob-form" data-act="name">
          <label for="obName">Assistant name</label><input id="obName" autocomplete="off" placeholder="e.g. Ava" value="${esc(answers.name || "")}">
          <label for="obSite">Website or business name <span class="muted">(optional)</span></label><input id="obSite" autocomplete="off" value="${esc(answers.siteName || "")}">
          <button class="btn ob-go" type="submit">Create my assistant</button>
        </form>` : `
        ${q.search ? `<div class="ob-search">${SEARCH}<input type="search" id="obSearch" placeholder="${esc(q.search)}" aria-label="${esc(q.search)}" autocomplete="off"></div>` : ""}
        <ul class="ob-list" role="listbox" aria-labelledby="obTitle">
          ${q.options.map((o) => `<li><button type="button" role="option" class="ob-opt" data-id="${esc(o.id)}" aria-selected="${answers[q.key] === o.id}"><span class="ob-mono" aria-hidden="true">${esc(initials(o.label))}</span><span>${esc(o.label)}</span></button></li>`).join("")}
          <li class="ob-none" hidden>No match. Pick “Something else”.</li>
        </ul>`}
      <p class="ob-foot"><button type="button" class="linkbtn" data-act="later">Not now</button><span class="muted">Answers stay in this browser.</span></p>`;

    dlg.querySelector('[data-act="back"]').onclick = () => { if (i > 0) { i--; render(); } };
    dlg.querySelector('[data-act="skip"]').onclick = () => { delete answers[q.key]; next(); };
    dlg.querySelector('[data-act="later"]').onclick = () => close("dismissed");
    for (const b of dlg.querySelectorAll(".ob-opt")) b.onclick = () => { answers[q.key] = b.dataset.id; next(); };
    const s = dlg.querySelector("#obSearch");
    if (s) s.oninput = () => {
      const t = s.value.trim().toLowerCase(); let shown = 0;
      for (const li of dlg.querySelectorAll(".ob-list li:not(.ob-none)")) { const ok = !t || li.textContent.toLowerCase().includes(t); li.hidden = !ok; shown += ok; }
      dlg.querySelector(".ob-none").hidden = shown > 0;
    };
    const f = dlg.querySelector(".ob-form");
    if (f) f.onsubmit = (e) => { e.preventDefault(); answers.name = dlg.querySelector("#obName").value.trim(); answers.siteName = dlg.querySelector("#obSite").value.trim(); finish(); };
    (s || dlg.querySelector("#obName") || dlg.querySelector('.ob-opt[aria-selected="true"]') || dlg.querySelector(".ob-opt"))?.focus();
  }
  dlg.addEventListener("cancel", (e) => { e.preventDefault(); close("dismissed"); });
  dlg.showModal();
  render();
  window.mentisOnboarding = { dlg, get step() { return i; }, answers };
  return dlg;
}
