/* Runs before the first paint: marks that scripts work (so content may start
   hidden for a reveal) and applies the saved theme, or the device's own. */
(function () {
  var root = document.documentElement, saved = null;
  root.classList.add("js");
  try { saved = localStorage.getItem("thirdeye-theme"); } catch (e) { /* storage unavailable */ }
  if (["light", "dark", "glass"].indexOf(saved) === -1) {
    saved = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  root.setAttribute("data-theme", saved);
})();
