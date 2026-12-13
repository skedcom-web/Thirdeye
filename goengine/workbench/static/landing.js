/* Landing page only: the India to Tamil Nadu map, district search and the
   list filter. Without this file every district is still a plain link and
   the district box is an ordinary drop-down. */
(function () {
  "use strict";

  var stage, select, search, saved = [];

  function each(selector, fn, root) { Array.prototype.forEach.call((root || document).querySelectorAll(selector), fn); }
  function calm() { return window.matchMedia("(prefers-reduced-motion: reduce)").matches; }

  /* ── India and Tamil Nadu views ─────────────────────────────────────── */
  function show(view, focus) {
    var tn = view === "tn";
    stage.setAttribute("data-view", view);
    stage.querySelector("[data-map-status]").textContent = !focus ? "" : tn ? "Tamil Nadu. Choose one of 38 districts." : "Map of India.";
    reachable();
    if (!focus) return;
    var target = tn ? stage.querySelector("[data-map-heading]") : stage.querySelector(".lp-cta");
    target.focus({ preventScroll: true });
  }

  // Links in the hidden view must not be reachable by keyboard.
  function reachable() {
    var tn = stage.getAttribute("data-view") === "tn";
    stage.querySelector(".map-home").setAttribute("tabindex", tn ? "-1" : "0");
    stage.querySelector(".map-tn").toggleAttribute("inert", !tn);
    stage.querySelector(".map-india").toggleAttribute("inert", tn);
    each(".map-tn a", function (a) { a.setAttribute("tabindex", tn && a === current(stage) ? "0" : "-1"); }, stage);
  }

  function wireStage() {
    each("[data-map-open]", function (link) {
      link.addEventListener("click", function (e) {
        e.preventDefault();
        if (stage.getAttribute("data-view") !== "tn") history.pushState({ map: "tn" }, "");
        show("tn", true);
        if (link.hasAttribute("data-map-scroll")) window.scrollTo({ top: 0, behavior: calm() ? "auto" : "smooth" });
        else bringMapIntoView();
      });
    });
    each("[data-map-close]", function (link) {
      link.addEventListener("click", function (e) {
        if (location.search) return; // a district is chosen: follow the link and clear it
        e.preventDefault();
        if (history.state && history.state.map === "tn") history.back();
        else show("india", true);
      });
    });
    window.addEventListener("popstate", function () {
      if (!location.search) show(history.state && history.state.map === "tn" ? "tn" : "india", true);
    });
    if (history.state && history.state.map === "tn") show("tn", false);
    reachable();
  }

  // On a phone the map can be below the button that opened it.
  function bringMapIntoView() {
    var box = stage.querySelector(".lp-map").getBoundingClientRect();
    if (box.top < 60 || box.bottom > window.innerHeight) {
      window.scrollTo({ top: window.scrollY + box.top - 76, behavior: calm() ? "auto" : "smooth" });
    }
  }

  /* ── Districts on either map ────────────────────────────────────────── */
  function current(root) {
    return root.querySelector('.map-d[aria-current="true"]') || root.querySelector('.map-d[tabindex="0"]') || root.querySelector(".map-d");
  }

  function point(map, link) {
    var p = map.createSVGPoint();
    p.x = +link.getAttribute("data-x"); p.y = +link.getAttribute("data-y");
    return p.matrixTransform(link.getScreenCTM());
  }

  function wireMap(map) {
    var box = map.parentNode, tip = box.querySelector("[data-map-tip]"), top = map.querySelector("[data-map-top]");
    var links = Array.prototype.slice.call(map.querySelectorAll(".map-d")), pointer = "";

    function lift(link) {
      if (link) top.setAttribute("href", link.querySelector("use").getAttribute("href"));
      else top.removeAttribute("href");
    }
    function rest() { lift(map.querySelector('.map-d[aria-current="true"]')); tip.hidden = true; }
    function describe(link) {
      var n = +link.getAttribute("data-count"), at = point(map, link), edge = box.getBoundingClientRect();
      lift(link);
      tip.textContent = "";
      var name = document.createElement("strong"), count = document.createElement("span");
      name.textContent = link.getAttribute("data-district");
      count.textContent = n ? n + (n === 1 ? " order" : " orders") : "No orders yet";
      tip.appendChild(name); tip.appendChild(count);
      tip.hidden = false;
      var half = tip.offsetWidth / 2, x = at.x - edge.left;
      tip.style.left = Math.max(half - edge.left + 8, Math.min(x, document.documentElement.clientWidth - edge.left - half - 8)) + "px";
      tip.style.top = (at.y - edge.top) + "px";
    }
    map.mark = function (name) {
      links.forEach(function (a) {
        if (a.getAttribute("data-district") === name) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
      });
      rest();
    };

    map.addEventListener("pointerdown", function (e) { pointer = e.pointerType; });
    links.forEach(function (link) {
      link.addEventListener("pointerenter", function (e) { if (e.pointerType === "mouse") describe(link); });
      link.addEventListener("pointerleave", function (e) { if (e.pointerType === "mouse") rest(); });
      link.addEventListener("focus", function () { describe(link); });
      link.addEventListener("blur", rest);
      link.addEventListener("click", function (e) {
        var name = link.getAttribute("data-district");
        // Districts are small under a finger: the first tap chooses and names
        // the district, a second tap (or Show orders) opens it.
        if ((pointer === "touch" || pointer === "pen") && link.getAttribute("aria-current") !== "true" && !e.metaKey && !e.ctrlKey) {
          e.preventDefault();
          choose(name);
          describe(link);
        } else remember(name);
        pointer = "";
      });
      // One stop for the Tab key; arrow keys move between neighbours.
      link.addEventListener("keydown", function (e) {
        var way = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[e.key];
        if (!way) return;
        e.preventDefault();
        var from = point(map, link), best = null, least = Infinity;
        links.forEach(function (other) {
          if (other === link) return;
          var p = point(map, other), dx = p.x - from.x, dy = p.y - from.y;
          var along = dx * way[0] + dy * way[1], across = Math.abs(dx * way[1]) + Math.abs(dy * way[0]);
          if (along > 2 && along >= across * .6 && along + across * 1.6 < least) { least = along + across * 1.6; best = other; }
        });
        if (best) { link.setAttribute("tabindex", "-1"); best.setAttribute("tabindex", "0"); best.focus(); }
      });
    });
    var first = current(map);
    links.forEach(function (a) { a.setAttribute("tabindex", a === first ? "0" : "-1"); });
    rest();
    saved.push(map);
  }

  function remember(name) { try { localStorage.setItem("thirdeye-district", name); } catch (e) { /* storage unavailable */ } }

  // Keeps the box and both maps on the same district.
  function choose(name) {
    select.value = name;
    if (search) search.value = name;
    saved.forEach(function (map) { map.mark(name); });
    var crumb = document.querySelector("[data-map-crumb]");
    crumb.hidden = !name;
    crumb.querySelector("b").textContent = name;
    reachable();
  }

  /* ── Searchable district box, over the ordinary drop-down ───────────── */
  function wireSearch() {
    var box = document.querySelector("[data-district-search]");
    var options = Array.prototype.slice.call(select.options, 1), active = -1, shown = [];
    var list = document.createElement("ul");
    search = document.createElement("input");
    search.type = "text"; search.id = "home-district-search"; search.placeholder = "Search 38 districts";
    search.autocomplete = "off"; search.spellcheck = false; search.value = select.value;
    [["role", "combobox"], ["aria-autocomplete", "list"], ["aria-expanded", "false"], ["aria-controls", "home-district-list"]]
      .forEach(function (a) { search.setAttribute(a[0], a[1]); });
    list.id = "home-district-list"; list.className = "lp-options"; list.hidden = true;
    list.setAttribute("role", "listbox"); list.setAttribute("aria-label", "Districts");
    document.querySelector('label[for="home-district"]').htmlFor = search.id;
    select.hidden = true; select.required = false;
    box.appendChild(search); box.appendChild(list);

    function close() { list.hidden = true; active = -1; search.setAttribute("aria-expanded", "false"); search.removeAttribute("aria-activedescendant"); }
    function open(all) {
      var term = all ? "" : fold(search.value);
      shown = options.filter(function (o) { return matches(o.value, o.getAttribute("data-also"), term); });
      list.textContent = "";
      shown.forEach(function (o, i) {
        var li = document.createElement("li");
        li.id = "home-district-" + i; li.textContent = o.value;
        li.setAttribute("role", "option"); li.setAttribute("aria-selected", String(o.value === select.value));
        li.addEventListener("mousedown", function (e) { e.preventDefault(); });
        li.addEventListener("click", function () { choose(o.value); close(); });
        list.appendChild(li);
      });
      if (!shown.length) {
        var none = document.createElement("li");
        none.className = "lp-options-none"; none.textContent = "No Tamil Nadu district matches that name.";
        list.appendChild(none);
      }
      active = -1; list.hidden = false; search.setAttribute("aria-expanded", "true");
    }
    function move(step) {
      if (list.hidden) open(true);
      if (!shown.length) return;
      if (active > -1) list.children[active].classList.remove("is-active");
      active = (active + step + shown.length + (active < 0 && step < 0 ? 1 : 0)) % shown.length;
      list.children[active].classList.add("is-active");
      list.children[active].scrollIntoView({ block: "nearest" });
      search.setAttribute("aria-activedescendant", list.children[active].id);
    }
    // The district the typed text stands for, if it is clear which one.
    function typed() {
      var term = fold(search.value);
      if (!term) return "";
      var exact = options.filter(function (o) { return fold(o.value) === term || (o.getAttribute("data-also") || "").split("|").map(fold).indexOf(term) > -1; });
      var some = exact.length ? exact : options.filter(function (o) { return matches(o.value, o.getAttribute("data-also"), term); });
      return some.length === 1 ? some[0].value : "";
    }
    search.addEventListener("focus", function () { search.select(); open(true); });
    search.addEventListener("click", function () { if (list.hidden) open(true); });
    search.addEventListener("input", function () { open(false); });
    search.addEventListener("blur", function () { close(); if (typed()) choose(typed()); });
    search.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); move(e.key === "ArrowDown" ? 1 : -1); }
      else if (e.key === "Escape" && !list.hidden) { e.stopPropagation(); close(); }
      else if (e.key === "Enter" && active > -1 && !list.hidden) { e.preventDefault(); choose(shown[active].value); close(); }
    });
    // Runs before theme.js remembers the choice, so it stores the right one.
    select.form.addEventListener("submit", function (e) {
      var name = typed();
      if (name) choose(name);
      else { e.preventDefault(); e.stopImmediatePropagation(); search.focus(); open(false); }
    }, true);
  }

  function fold(text) { return (text || "").toLowerCase().replace(/[^a-z]/g, ""); }
  function matches(name, also, term) {
    return !term || fold(name).indexOf(term) > -1 || (also || "").split("|").some(function (a) { return fold(a).indexOf(term) === 0; });
  }

  /* ── District list filter ───────────────────────────────────────────── */
  function wireFilter() {
    var box = document.querySelector("[data-chip-filter]"), none = document.querySelector("[data-chip-none]"), field = box.querySelector("input");
    box.hidden = false;
    field.addEventListener("input", function () {
      var left = 0;
      each(".lp-chips a", function (a) {
        var ok = matches(a.getAttribute("data-name"), a.getAttribute("data-also"), fold(field.value));
        a.parentNode.hidden = !ok;
        left += ok ? 1 : 0;
      });
      none.textContent = left ? "" : "No Tamil Nadu district matches that name.";
    });
    field.addEventListener("keydown", function (e) {
      var only = document.querySelectorAll(".lp-chips li:not([hidden]) a");
      if (e.key === "Enter" && only.length === 1) only[0].click();
    });
    each(".lp-chips a", function (a) { a.addEventListener("click", function () { remember(a.getAttribute("data-name")); }); });
  }

  // Ambient motion stops while it cannot be seen.
  function wireRest() {
    if (!("IntersectionObserver" in window)) return;
    var watch = new IntersectionObserver(function (seen) {
      seen.forEach(function (s) { s.target.classList.toggle("is-away", !s.isIntersecting); });
    });
    each(".lp-hero, .lp-closing", function (el) { watch.observe(el); });
  }

  /* ── The district saved on this device ──────────────────────────────── */
  function wireSaved() {
    var line = document.querySelector("[data-saved]");
    function read() {
      var name = "";
      try { name = localStorage.getItem("thirdeye-district") || ""; } catch (e) { /* storage unavailable */ }
      var known = Array.prototype.some.call(select.options, function (o) { return o.value && o.value === name; });
      line.hidden = !known;
      line.querySelector("b").textContent = known ? name : "";
    }
    line.querySelector("[data-saved-clear]").addEventListener("click", function () {
      try { localStorage.removeItem("thirdeye-district"); } catch (e) { /* storage unavailable */ }
      if (location.search) { location.href = "/"; return; }
      choose("");
      read();
      search.focus();
    });
    window.addEventListener("pageshow", read);
    read();
  }

  /* What the location panel (location.js) may ask of this page. A suggested
     district is only highlighted: nothing is selected or saved until the
     citizen confirms it. */
  function offer() {
    window.thirdEyeLanding = {
      showTamilNadu: function () {
        if (stage.getAttribute("data-view") === "tn") return;
        history.pushState({ map: "tn" }, "");
        show("tn", false);
      },
      suggest: function (names) {
        each(".map-d", function (a) { a.classList.toggle("is-suggested", names.indexOf(a.getAttribute("data-district")) > -1); }, stage);
      },
      focusSearch: function () { search.focus(); },
      confirm: function (name) { choose(name); select.form.requestSubmit(); }
    };
  }

  document.addEventListener("DOMContentLoaded", function () {
    stage = document.querySelector("[data-stage]");
    select = document.getElementById("home-district");
    each("[data-map]", wireMap);
    wireSearch();
    if (select.value) choose(select.value);
    wireStage();
    wireFilter();
    wireRest();
    wireSaved();
    offer();
  });
})();
