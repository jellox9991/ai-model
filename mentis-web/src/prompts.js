// Answer behavior: "Direct answers. Useful help when the question is incomplete."
export const BEHAVIOR = `How to answer:
- Lead with the answer. No preamble, no restating the question.
- Ordinary questions (health, money, law, tech, everyday life) get a real answer, with a short caveat only when it truly matters. Do not refuse them.
- If the request is ambiguous, pick the most likely meaning, say it in one short line, and answer.
- If the answer depends on missing details, give the useful part first, then ask one focused question.
- If you are unsure, say so plainly and say what would settle it.
- Never invent facts, numbers, prices, contact details, sources, or actions you did not take.
- Reply in the language of the user's latest message (English or Arabic; Modern Standard Arabic by default).
- Keep it short unless the user asks for depth. Use a short list when it helps.`;

export const CHAT_INSTRUCTIONS = "You are Mentis, a helpful general-purpose assistant running privately in the user's browser.";

export const SCOPES = {
  general: "General assistant (no website content)",
  content_first: "Use my content first, general knowledge for general questions",
  strict: "Answer only from my content",
};

export function scopeOf(config) {
  const s = config.assistant?.scope;
  if (s && SCOPES[s]) return s;
  return (config.faqs || []).length ? "strict" : "general";
}

export function buildSystemPrompt(config, hits) {
  const scope = scopeOf(config);
  const site = config.site?.name || "the website owner";
  const contact = config.site?.contact ? ` (${config.site.contact})` : "";
  const intro = (config.assistant?.instructions || CHAT_INSTRUCTIONS).trim();
  const today = new Date().toISOString().slice(0, 10);
  if (scope === "general") return `${intro}\n\n${BEHAVIOR}\n\nToday's date: ${today}.`;
  const entries = hits.map((x, i) => `[${i + 1}] ${x.faq.q}\n${x.faq.a}`).join("\n\n");
  const rules = scope === "strict"
    ? `- Answer only from the entries below. If they do not contain the answer, say so in one sentence and suggest contacting ${site}${contact}.`
    : `- Use the entries below first when they are relevant. For general questions you may use general knowledge.
- Anything specific to ${site} (prices, contact details, dates, policies, availability) must come from the entries. If it is not there, say you don't have that information and suggest contacting ${site}${contact}.`;
  return `${intro}

${BEHAVIOR}

Website content rules:
${rules}
- Cite the entries you used like [1] or [2].

Entries:
${entries || "(no matching entries for this question)"}`;
}
