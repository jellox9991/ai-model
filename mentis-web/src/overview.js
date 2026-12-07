// Overview: what to do next, built only from work saved in this browser (Builder draft, Studio project, last checks).
// Pure functions, no DOM, so they are unit-tested. Nothing here writes to storage.
import { validate } from "./studio-lib.js";

export const KEYS = { builder: "mentis.builder.v2", studio: "mentis.studio.v1", checks: "mentis.builder.checks.v1", meta: "mentis.meta.v1" };

// Short, stable fingerprint of what the checks depend on, so the overview can tell when content changed after a run.
export function draftFingerprint(d) {
  if (!d) return "";
  const a = d.assistant || {};
  const s = JSON.stringify([a.instructions || "", a.scope || "", a.model || "", a.greeting || {}, d.site || {}, d.faqs || [], d.custom_tests || []]);
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
  return (h >>> 0).toString(36);
}

export function readStore(storage) {
  const get = (k) => { try { return JSON.parse(storage.getItem(k) || "null"); } catch { return null; } };
  return { builder: get(KEYS.builder), studio: get(KEYS.studio), checks: get(KEYS.checks), meta: get(KEYS.meta) || {} };
}

// A Builder draft that is still the untouched blank template is not "work".
function hasBuilderWork(d) {
  if (!d || !d.assistant) return false;
  return !!((d.faqs || []).length || (d.assistant.instructions || "").trim() || (d.site?.name || "").trim() ||
    (d.knowledge?.documents || []).length || (d.assistant.name && d.assistant.name !== "My assistant"));
}
function hasStudioWork(s) {
  return !!(s && Array.isArray(s.examples) && (s.examples.length || (s.behavior || "").trim() || (s.goal || "").trim()));
}

const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

export function overview({ builder, studio, checks, meta = {} }) {
  const attention = [], work = [];
  const metrics = { content: null, examples: null, checks: null };

  if (hasBuilderWork(builder)) {
    const name = builder.assistant.name || "My assistant";
    const project = builder.site?.name ? `${name} · ${builder.site.name}` : name;
    const sample = !!builder.demo;
    const faqs = (builder.faqs || []).filter((e) => e.kind !== "doc").length, pages = (builder.faqs || []).length - faqs;
    metrics.content = { faqs, pages, name };
    const fp = draftFingerprint(builder);
    const ran = checks && checks.total > 0;
    const stale = ran && checks.fingerprint !== fp;
    if (ran) metrics.checks = { passed: checks.passed, total: checks.total, at: checks.at, stale };
    const updated = meta.builder || null;
    const item = (reason, when, label, step, tone = "attn") => attention.push({ id: `builder-${step}-${attention.length}`, kind: "assistant", project, reason, when, action: { label, href: `builder.html#${step}` }, tone });

    let stage, next;
    if (builder.assistant.scope !== "general" && !(builder.faqs || []).length) {
      item("No content yet. It can only answer general questions.", updated, "Add content", "content");
      stage = "Content"; next = { label: "Add content", href: "builder.html#content" };
    } else if (!ran) {
      item("Checks have not been run on this assistant.", updated, "Run checks", "test");
      stage = "Test"; next = { label: "Run checks", href: "builder.html#test" };
    } else if (checks.passed < checks.total && !stale) {
      item(`${checks.total - checks.passed} of ${checks.total} checks failed${checks.failed?.length ? `: ${checks.failed[0]}` : ""}`, checks.at, "Review failures", "test");
      stage = "Test"; next = { label: "Review failures", href: "builder.html#test" };
    } else if (stale) {
      item("Content changed since the last checks.", updated || checks.at, "Re-run checks", "test", "info");
      stage = "Test"; next = { label: "Re-run checks", href: "builder.html#test" };
    } else {
      stage = "Ready to publish"; next = { label: "Copy embed", href: "builder.html#publish" };
    }
    work.push({ id: "builder", kind: "assistant", name: project, type: sample ? "Assistant (from a sample)" : "Assistant", sample, stage, updated, next });
  }

  if (hasStudioWork(studio)) {
    const v = validate(studio);
    const total = studio.examples.length, approved = studio.examples.filter((e) => e.approved).length;
    const held = studio.examples.filter((e) => e.split === "heldout").length;
    metrics.examples = { approved, total, held, trainReady: v.stats.train, heldReady: v.stats.heldout };
    const project = studio.behavior ? `Fine-tune · ${studio.behavior}` : "Fine-tune (unnamed)";
    const updated = meta.studio || null;
    const item = (reason, label, step, tone = "attn") => attention.push({ id: `studio-${step}-${attention.length}`, kind: "studio", project, reason, when: updated, action: { label, href: `studio.html#${step}` }, tone });
    const goalMissing = v.errors.find((e) => /behavior|gap|approves/.test(e));
    const leak = v.errors.find((e) => /^Leak/.test(e));
    const unapproved = studio.examples.filter((e) => !e.approved && (e.prompt || "").trim() && (e.answer || "").trim()).length;
    let stage, next;
    if (goalMissing) {
      item(goalMissing, "Finish the goal", "goal");
      stage = "Goal"; next = { label: "Finish the goal", href: "studio.html#goal" };
    } else if (leak) {
      item(leak, "Fix held-out set", "examples");
      stage = "Examples"; next = { label: "Fix held-out set", href: "studio.html#examples" };
    } else if (unapproved) {
      item(`${plural(unapproved, "example")} waiting for your approval.`, "Review examples", "examples");
      stage = "Examples"; next = { label: "Review examples", href: "studio.html#examples" };
    } else if (v.errors.length) {
      item(v.errors[0], "Add examples", "examples");
      stage = "Examples"; next = { label: "Add examples", href: "studio.html#examples" };
    } else {
      item(`Ready to train: ${v.stats.train} training and ${v.stats.heldout} held-out examples.`, "Download training kit", "train", "info");
      stage = "Train"; next = { label: "Download training kit", href: "studio.html#train" };
    }
    work.push({ id: "studio", kind: "studio", name: project, type: "Fine-tune", sample: false, stage, updated, next });
  }

  // things that block come first, then informational ones
  attention.sort((a, b) => (a.tone === b.tone ? 0 : a.tone === "attn" ? -1 : 1));
  return { attention, metrics, work, empty: !work.length };
}

export function relTime(iso, now = Date.now()) {
  if (!iso) return "";
  const t = Date.parse(iso); if (Number.isNaN(t)) return "";
  const m = Math.round((now - t) / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60); if (h < 24) return `${h} h ago`;
  const d = Math.round(h / 24); if (d < 30) return `${d} day${d === 1 ? "" : "s"} ago`;
  return new Date(t).toISOString().slice(0, 10);
}
