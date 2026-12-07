// First-run setup: a few questions about the visitor's site, used to pre-fill their first assistant.
// Answers stay in this browser (localStorage). Data + pure helpers are exported for the unit tests.
import { PRODUCT } from "./brand.js";

export const ONBOARD_KEY = "mentis.onboarding.v1";

// Where to paste the embed. Wording says "usually": site builders move their menus around.
export const PLATFORMS = [
  { id: "wordpress", label: "WordPress", embed: "In WordPress, add the snippet to your footer: a Custom HTML block in the footer template (Site Editor) or a header-and-footer code plugin." },
  { id: "shopify", label: "Shopify", embed: "In Shopify, open Online Store → Themes → Edit code → theme.liquid and paste the snippet just before </body>." },
  { id: "wix", label: "Wix", embed: "In Wix, open Settings → Custom code → Add custom code, choose Body - end on all pages. Wix usually needs a paid plan for custom code." },
  { id: "squarespace", label: "Squarespace", embed: "In Squarespace, open Settings → Advanced → Code injection and paste the snippet into Footer. Code injection usually needs a paid plan." },
  { id: "webflow", label: "Webflow", embed: "In Webflow, open Site settings → Custom code, paste the snippet into Footer code, then publish. Custom code usually needs a site plan." },
  { id: "ghost", label: "Ghost", embed: "In Ghost, open Settings → Code injection and paste the snippet into Site footer." },
  { id: "github-pages", label: "GitHub Pages or static site", embed: "Paste the snippet just before </body> in each page (or your shared layout), then push." },
  { id: "html", label: "Hand-written HTML", embed: "Paste the snippet just before </body> on every page where the assistant should appear." },
  { id: "react", label: "React, Next.js or another framework", embed: "Add the snippet once to your root layout or index.html, before </body>. In Next.js, use the Script component with strategy=\"lazyOnload\"." },
  { id: "none", label: "No website yet", embed: "No website yet: open the assistant link to share it directly, and add the snippet later." },
  { id: "other", label: "Something else", embed: "Paste the snippet just before </body>, or wherever your site builder lets you add custom code to every page." },
];

export const GOALS = [
  { id: "faq", label: "Answer common questions", scope: "content_first", seed: "Answer visitors' common questions about the business, briefly and from the content first." },
  { id: "store", label: "Help shoppers (products, shipping, returns)", scope: "content_first", seed: "Help shoppers with products, shipping, returns and orders. Point to the right page when useful." },
  { id: "services", label: "Explain my services and how to hire me", scope: "content_first", seed: "Explain the services offered, who they suit, and how to get in touch or book." },
  { id: "bookings", label: "Bookings, opening hours and contact", scope: "strict", seed: "Answer questions about bookings, opening hours, location and contact details using only the content provided." },
  { id: "docs", label: "Support for my product or docs", scope: "strict", seed: "Answer support questions from the documentation only. Say clearly when the docs don't cover something." },
  { id: "general", label: "A general helper for visitors", scope: "general", seed: "Be a friendly general helper for visitors to the site." },
];

export const LANGS = [
  { id: "en", label: "English" },
  { id: "ar", label: "Arabic" },
  { id: "both", label: "English and Arabic" },
];

export const STARTS = [
  { id: "faqs", label: "A list of questions and answers", template: "blank", step: "content" },
  { id: "pages", label: "Text from my website pages", template: "blank", step: "content" },
  { id: "docs", label: "Documents (.txt or .md)", template: "blank", step: "content" },
  { id: "sample", label: "Nothing yet, show me a sample first", template: "sample", step: "assistant" },
];

const SAMPLE_FOR_GOAL = { store: "store-sample", services: "portfolio-sample" };

export const QUESTIONS = [
  { key: "platform", title: "Where does your website live?", hint: `${PRODUCT} works on any site that lets you add a snippet. We'll show you exactly where to paste it.`, search: "Search platforms…", options: PLATFORMS },
  { key: "goal", title: "What should your assistant do?", hint: "Pick the closest one. You can change the instructions later.", options: GOALS },
  { key: "lang", title: "Which languages do your visitors use?", hint: "The assistant replies in the visitor's language. This sets its greetings.", options: LANGS },
  { key: "start", title: "What can you give it to learn from?", hint: "It answers from your own content, so it doesn't make things up.", options: STARTS },
  { key: "name", title: "Name your assistant", hint: "Visitors see this name in the chat window.", input: true },
];

const find = (list, id) => list.find((o) => o.id === id);

// Turn answers into the Builder link and the fields to pre-fill. Skipped answers fall back to neutral defaults.
export function draftFromAnswers(a = {}) {
  const goal = find(GOALS, a.goal), start = find(STARTS, a.start), platform = find(PLATFORMS, a.platform);
  const template = start?.template === "sample" ? (SAMPLE_FOR_GOAL[a.goal] || "store-sample") : "blank";
  const greet = { en: "Hi! How can I help?", ar: "مرحباً! كيف أساعدك؟" };
  return {
    template,
    step: template === "blank" ? (start?.step || "assistant") : "assistant",
    fields: {
      asstName: (a.name || "").trim(),
      siteName: (a.siteName || "").trim(),
      instructions: template === "blank" ? (goal?.seed || "") : "",
      scope: template === "blank" ? (goal?.scope || "content_first") : "",
      greetEn: a.lang === "ar" ? "" : greet.en,
      greetAr: a.lang === "en" ? "" : greet.ar,
    },
    embedNote: platform?.embed || "",
  };
}

export function loadAnswers(storage) { try { return JSON.parse(storage.getItem(ONBOARD_KEY) || "null"); } catch { return null; } }
