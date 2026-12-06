/* Mentis Website AI embed. Usage:
   <script src="https://<user>.github.io/<repo>/embed.js" data-assistant="1H4sI..." async></script>   (from the Builder)
   <script src="https://<user>.github.io/<repo>/embed.js" data-config="base-design" async></script>   (hosted config file)
   Optional: data-lang="en|ar", data-position="right|left", data-open="true", data-panel="false" */
(function () {
  var s = document.currentScript || document.querySelector('script[src*="embed.js"][data-config]');
  if (!s || window.__mentisEmbedded) return;
  window.__mentisEmbedded = true;
  var token = s.getAttribute("data-assistant");          // published assistant (config travels in the URL fragment)
  var cfg = (s.getAttribute("data-config") || "base-design").toLowerCase();  // or a hosted file in configs/
  if (token && !/^1[A-Za-z0-9_-]+$/.test(token)) { console.warn("Mentis: invalid data-assistant"); return; }
  if (!token && !/^[a-z0-9][a-z0-9-]{0,63}$/.test(cfg)) { console.warn("Mentis: invalid data-config"); return; }
  var base = new URL(".", s.src).href;
  var q = token ? "embed=1" : "config=" + encodeURIComponent(cfg);
  var lang = s.getAttribute("data-lang"); if (lang === "en" || lang === "ar") q += "&lang=" + lang;
  if (s.getAttribute("data-panel") === "false") q += "&panel=0";
  var left = s.getAttribute("data-position") === "left";
  var side = left ? "left" : "right";

  var btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute("aria-label", "Open chat assistant");
  btn.setAttribute("aria-expanded", "false");
  btn.style.cssText = "position:fixed;bottom:20px;" + side + ":20px;z-index:2147483000;width:60px;height:60px;border-radius:50%;border:0;cursor:pointer;" +
    "background:linear-gradient(135deg,#0f766e,#14b8a6);box-shadow:0 8px 24px rgba(15,118,110,.35);color:#fff;font:600 24px/1 system-ui";
  btn.innerHTML = '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg>';

  var frame = null;
  function open() {
    if (!frame) {
      frame = document.createElement("iframe");
      frame.src = base + "widget.html?" + q + (token ? "#a=" + token : "");
      frame.title = "Website assistant";
      frame.setAttribute("allow", "clipboard-write");
      frame.style.cssText = "position:fixed;bottom:92px;" + side + ":20px;z-index:2147483000;width:min(420px,calc(100vw - 40px));height:min(680px,calc(100vh - 120px));" +
        "border:0;border-radius:18px;box-shadow:0 18px 50px rgba(0,0,0,.22);background:#fff";
      document.body.appendChild(frame);
    } else frame.style.display = frame.style.display === "none" ? "" : "none";
    btn.setAttribute("aria-expanded", frame.style.display !== "none");
  }
  btn.addEventListener("click", open);
  function mount() { document.body.appendChild(btn); if (s.getAttribute("data-open") === "true") open(); }
  if (document.body) mount(); else document.addEventListener("DOMContentLoaded", mount);
})();
