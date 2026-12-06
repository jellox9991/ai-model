// Loads a published configuration. Only names of files in ./configs/ are accepted, so an embed URL
// cannot point the widget at arbitrary content.
export async function loadPublishedConfig(name) {
  if (!/^[a-z0-9][a-z0-9-]{0,63}$/.test(name || "")) throw new Error(`Invalid config name "${name}". Use letters, digits and dashes.`);
  const url = new URL(`configs/${name}.json`, document.baseURI);
  const r = await fetch(url, { cache: "no-cache" });
  if (!r.ok) throw new Error(`Config "${name}" not found (${r.status}).`);
  return validateConfig(await r.json());
}

export function validateConfig(c) {
  if (!c || typeof c !== "object" || !Array.isArray(c.faqs)) throw new Error("Config must be an object with a faqs array.");
  c.site = c.site || {}; c.assistant = c.assistant || {};
  c.faqs = c.faqs.filter((f) => f && typeof f.q === "string" && typeof f.a === "string").map((f, i) => ({ id: f.id || `faq-${i + 1}`, q: f.q, a: f.a, url: f.url || null, lang: f.lang || null, kind: f.kind || "faq" }));
  return c;
}
