import * as esbuild from "esbuild";
import { cpSync, rmSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { compileKnowledge } from "./src/knowledge.js";

rmSync("dist", { recursive: true, force: true });
mkdirSync("dist", { recursive: true });
cpSync("public", "dist", { recursive: true });

// Sample assistants keep editable source in "knowledge"; compile it into retrievable entries for the widget.
const samples = [];
for (const f of readdirSync("dist/configs").filter((f) => f.endsWith(".json"))) {
  const c = JSON.parse(readFileSync(`dist/configs/${f}`, "utf8"));
  if (c.knowledge) {
    const { entries, warnings } = compileKnowledge(c.knowledge);
    if (warnings.length) throw new Error(`${f}: ${warnings.join("; ")}`);
    c.faqs = entries;
    writeFileSync(`dist/configs/${f}`, JSON.stringify(c, null, 2) + "\n");
  }
  samples.push({ slug: c.slug, name: c.assistant.name, site: c.site.name, count: c.faqs.length });
}
writeFileSync("dist/configs/index.json", JSON.stringify(samples, null, 2) + "\n");

await esbuild.build({
  entryPoints: { widget: "src/widget.js", builder: "src/builder.js", chat: "src/chat.js", studio: "src/studio.js", worker: "src/worker.js" },
  outdir: "dist/js", bundle: true, format: "esm", splitting: true, minify: true, sourcemap: false,
  target: ["chrome113", "edge113", "safari17", "firefox120"], logLevel: "info",
});
cpSync("node_modules/@mlc-ai/web-llm/LICENSE", "dist/js/WEB-LLM-LICENSE.txt");
