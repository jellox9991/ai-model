import { PRODUCT } from "./brand.js";
import { MentisChat } from "./chat-ui.js";
import { loadPublishedConfig, validateConfig } from "./config-load.js";
import { decodeConfig } from "./share.js";

const p = new URLSearchParams(location.search);
const root = document.getElementById("mentis");
const hash = new URLSearchParams(location.hash.slice(1));

async function getConfig() {
  if (hash.get("a")) return validateConfig(await decodeConfig(hash.get("a"))); // published link (config inside the URL fragment)
  return loadPublishedConfig(p.get("config") || "base-design");               // hosted config file in configs/
}

getConfig()
  .then((config) => {
    document.title = `${config.assistant.name || PRODUCT}${config.site.name ? " — " + config.site.name : ""}`;
    window.mentis = new MentisChat(root, config, {
      mock: p.get("mock") === "1",
      panelOpen: p.get("panel") !== "0",
      lang: ["en", "ar"].includes(p.get("lang")) ? p.get("lang") : null,
    });
  })
  .catch((e) => { root.innerHTML = `<p class="m-err" style="padding:1rem">${String(e.message).replace(/</g, "&lt;")}</p>`; });
