// Publish without a server: the assistant config is gzip-compressed into the widget URL fragment (#a=...).
// The fragment never reaches the web server; it is read only by the widget page in the visitor's browser.
const b64u = (bytes) => { let s = ""; for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000)); return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); };
const unb64u = (s) => { const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)); return Uint8Array.from(bin, (c) => c.charCodeAt(0)); };

async function pipe(bytes, stream) { return new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(stream)).arrayBuffer()); }

export async function encodeConfig(config) {
  const json = new TextEncoder().encode(JSON.stringify(publishable(config)));
  return "1" + b64u(await pipe(json, new CompressionStream("gzip")));
}

export async function decodeConfig(token) {
  if (!token || token[0] !== "1") throw new Error("Unknown assistant link format.");
  if (token.length > 1_500_000) throw new Error("Assistant link is too large.");
  return JSON.parse(new TextDecoder().decode(await pipe(unb64u(token.slice(1)), new DecompressionStream("gzip"))));
}

// Only what the widget needs: no editing drafts, no raw documents.
export function publishable(c) {
  return { version: 1, slug: c.slug, demo: !!c.demo, site: c.site, assistant: c.assistant, faqs: c.faqs };
}
