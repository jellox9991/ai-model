import { MentisChat } from "./chat-ui.js";
import { loadPublishedConfig } from "./config-load.js";

const p = new URLSearchParams(location.search);
const root = document.getElementById("mentis");
loadPublishedConfig(p.get("config") || "base-design")
  .then((config) => {
    document.title = `${config.assistant.name || "Mentis"} — ${config.site.name || ""}`;
    window.mentis = new MentisChat(root, config, {
      mock: p.get("mock") === "1",
      panelOpen: p.get("panel") !== "0",
      lang: ["en", "ar"].includes(p.get("lang")) ? p.get("lang") : null,
    });
  })
  .catch((e) => { root.innerHTML = `<p class="m-err" style="padding:1rem">${String(e.message).replace(/</g, "&lt;")}</p>`; });
