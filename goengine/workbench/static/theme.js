/* Third Eye front-end behavior: theme persistence, count-up metrics,
   mobile nav toggle. No framework, no build step. */
(function () {
  "use strict";

  var STORAGE_KEY = "thirdeye-theme";
  var THEMES = ["light", "dark", "glass"];

  function applyTheme(name) {
    if (THEMES.indexOf(name) === -1) return;
    document.documentElement.setAttribute("data-theme", name);
    // Force a synchronous style recalculation. Belt-and-braces: an
    // attribute-selector cascade change should repaint on its own, but this
    // guarantees it in any embedding context that defers style recalc for a
    // backgrounded/non-composited view.
    void document.documentElement.offsetHeight;
    document.querySelectorAll("[data-theme-btn]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", String(btn.getAttribute("data-theme-btn") === name));
    });
  }

  function wireThemeToggle() {
    // theme-init.js already chose the theme; only a person's click is saved,
    // so a device that switches to dark mode is still followed.
    applyTheme(document.documentElement.getAttribute("data-theme") || "light");
    document.querySelectorAll("[data-theme-btn]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var name = btn.getAttribute("data-theme-btn");
        applyTheme(name);
        try { localStorage.setItem(STORAGE_KEY, name); } catch (e) { /* storage unavailable */ }
      });
    });
  }

  function wireMobileNav() {
    // Generic over both header shells (public .site-header and the admin
    // app-header) -- each page only ever has one of them.
    document.querySelectorAll("[data-nav-toggle]").forEach(function (toggle) {
      var header = toggle.closest(".site-header, .app-header");
      if (!header) return;
      function set(open) {
        header.classList.toggle("nav-open", open);
        toggle.setAttribute("aria-expanded", String(open));
        toggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
      }
      function isOpen() { return header.classList.contains("nav-open"); }
      toggle.addEventListener("click", function () { set(!isOpen()); });
      header.addEventListener("click", function (e) {
        if (isOpen() && e.target.closest("nav a[href]")) set(false);
      });
      document.addEventListener("click", function (e) {
        if (isOpen() && !header.contains(e.target)) set(false);
      });
      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && isOpen()) { set(false); toggle.focus(); }
      });
    });
  }

  // The landing page's district choice is remembered on this device only.
  function wireDistrictChoice() {
    var form = document.querySelector("[data-district-form]");
    if (!form) return;
    var field = form.querySelector("select"), KEY = "thirdeye-district", saved = "";
    try { saved = localStorage.getItem(KEY) || ""; } catch (e) { /* storage unavailable */ }
    if (!field.value && saved) field.value = saved;
    form.addEventListener("submit", function () {
      try { localStorage.setItem(KEY, field.value); } catch (e) { /* storage unavailable */ }
    });
    document.querySelectorAll("[data-district-clear]").forEach(function (link) {
      link.addEventListener("click", function () {
        try { localStorage.removeItem(KEY); } catch (e) { /* storage unavailable */ }
      });
    });
  }

  // A show/hide button inside each password box on the sign-in pages. Added
  // here because it needs script; without script the box works as before.
  function wirePasswordToggle() {
    var EYE = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.600-7 10-7 10 7 10 7-3.600 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/><path class="pw-slash" d="m4 4 16 16"/></svg>';
    document.querySelectorAll('.auth-field-icon input[type="password"]').forEach(function (input) {
      var label = document.querySelector('label[for="' + input.id + '"]');
      var name = (label ? label.textContent : "password").trim().toLowerCase();
      var button = document.createElement("button");
      button.type = "button";
      button.className = "pw-toggle";
      button.innerHTML = EYE;
      function set(shown) {
        input.type = shown ? "text" : "password";
        button.classList.toggle("is-shown", shown);
        button.title = (shown ? "Hide " : "Show ") + name;
        button.setAttribute("aria-label", button.title);
      }
      set(false);
      button.addEventListener("click", function () { set(input.type === "password"); });
      // Hidden again before sending, so browsers still treat it as a password.
      input.form.addEventListener("submit", function () { set(false); });
      input.setAttribute("spellcheck", "false");
      input.setAttribute("autocapitalize", "none");
      input.parentNode.appendChild(button);
      input.parentNode.classList.add("has-pw-toggle");
    });
  }

  function wireAutosubmit() {
    document.querySelectorAll("[data-autosubmit]").forEach(function (field) {
      field.addEventListener("change", function () { field.form.submit(); });
    });
  }

  // Progressive enhancement over a plain checkbox list: the checkboxes
  // (name="departments", same values as always) stay exactly as they are in
  // the DOM the whole time -- this only adds a dropdown shell around them,
  // so the submitted form payload never changes and works identically with
  // JS disabled (the panel just renders inline instead of collapsing).
  // Written generically over [data-dept-multiselect] rather than one bucket
  // list specifically, so it keeps working unchanged if the option count
  // later grows from today's 4 buckets to the full department directory.
  function wireDeptMultiselect() {
    document.querySelectorAll("[data-dept-multiselect]").forEach(function (root) {
      var toggle = root.querySelector("[data-dept-toggle]");
      var panel = root.querySelector("[data-dept-panel]");
      var search = root.querySelector("[data-dept-search]");
      var summary = root.querySelector("[data-dept-summary]");
      var selectAllBtn = root.querySelector("[data-dept-select-all]");
      var clearBtn = root.querySelector("[data-dept-clear]");
      var options = Array.prototype.slice.call(root.querySelectorAll("[data-dept-option]"));
      if (!toggle || !panel) return;

      function checkboxes() {
        return options.map(function (opt) { return opt.querySelector("[data-dept-checkbox]"); });
      }

      function updateSummary() {
        var checked = checkboxes().filter(function (cb) { return cb.checked; });
        if (checked.length === 0) {
          summary.textContent = "All Departments";
        } else if (checked.length === options.length) {
          summary.textContent = "All Departments";
        } else {
          summary.textContent = checked.length + " selected";
        }
      }

      function open() {
        panel.hidden = false;
        toggle.setAttribute("aria-expanded", "true");
        if (search) search.focus();
      }
      function close() {
        panel.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
      }

      toggle.addEventListener("click", function () {
        if (panel.hidden) open(); else close();
      });
      document.addEventListener("click", function (e) {
        if (!root.contains(e.target)) close();
      });
      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && !panel.hidden) {
          close();
          toggle.focus();
        }
      });

      if (search) {
        search.addEventListener("input", function () {
          var term = search.value.trim().toLowerCase();
          options.forEach(function (opt) {
            var text = opt.getAttribute("data-dept-text") || "";
            opt.style.display = text.indexOf(term) === -1 ? "none" : "";
          });
        });
      }

      if (selectAllBtn) {
        selectAllBtn.addEventListener("click", function () {
          checkboxes().forEach(function (cb) { cb.checked = true; });
          updateSummary();
        });
      }
      if (clearBtn) {
        clearBtn.addEventListener("click", function () {
          checkboxes().forEach(function (cb) { cb.checked = false; });
          updateSummary();
        });
      }

      checkboxes().forEach(function (cb) {
        cb.addEventListener("change", updateSummary);
      });

      updateSummary();
    });
  }

  function wireAutoRefresh() {
    // Was a plain <meta http-equiv="refresh" content="2"> on job/diagnostic-
    // run pages -- a real usability bug: it reloaded the whole page (nav
    // included) every 2s regardless of what the admin was doing, so opening
    // a nav dropdown while a job ran meant it vanished out from under you
    // within moments. This still auto-refreshes a live-running job, just
    // never while a dropdown is actually open (checked again shortly after
    // instead of giving up), and on a gentler interval.
    var marker = document.querySelector("[data-auto-refresh]");
    if (!marker) return;
    var delay = parseInt(marker.getAttribute("data-auto-refresh"), 10) || 4000;
    function attempt() {
      var openDropdown = document.querySelector('.nav-group-toggle[aria-expanded="true"]');
      if (openDropdown) {
        setTimeout(attempt, 1500);
        return;
      }
      location.reload();
    }
    setTimeout(attempt, delay);
  }

  function countUp(el) {
    var target = parseFloat(el.getAttribute("data-count-to") || "0");
    var duration = 1100;
    var start = null;
    var isInt = Number.isInteger(target);
    function step(ts) {
      if (start === null) start = ts;
      var progress = Math.min((ts - start) / duration, 1);
      var eased = 1 - Math.pow(1 - progress, 3);
      var value = target * eased;
      el.textContent = isInt ? Math.round(value).toLocaleString() : value.toFixed(1);
      if (progress < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  function wireCountUp() {
    var els = document.querySelectorAll("[data-count-to]");
    if (!els.length) return;
    if (!("IntersectionObserver" in window) || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      els.forEach(function (el) { el.textContent = el.getAttribute("data-count-to"); });
      return;
    }
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          countUp(entry.target);
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.4 });
    els.forEach(function (el) { observer.observe(el); });
  }

  // Fade/slide-in as `.reveal` elements enter the viewport. Unobserves
  // after firing once -- this is a first-impression flourish, not something
  // that should re-trigger every time a user scrolls back past a section.
  function wireScrollReveal() {
    var els = document.querySelectorAll(".reveal");
    if (!els.length) return;
    if (!("IntersectionObserver" in window) || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      els.forEach(function (el) { el.classList.add("revealed"); });
      return;
    }
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("revealed");
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.15, rootMargin: "0px 0px -60px 0px" });
    els.forEach(function (el) { observer.observe(el); });
  }

  document.addEventListener("DOMContentLoaded", function () {
    wireThemeToggle();
    wireMobileNav();
    wireAutosubmit();
    wireDistrictChoice();
    wirePasswordToggle();
    wireDeptMultiselect();
    wireAutoRefresh();
    wireCountUp();
    wireScrollReveal();
  });
})();
