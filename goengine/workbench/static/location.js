/* The "Use my location" panel on the landing page. A position is asked for
   once per press, matched to a district here in the browser, and dropped: it
   is never sent, stored or written anywhere. Only a district the citizen
   confirms is used, through the ordinary district form. */
(function () {
  "use strict";

  var SLOW_MS = 20000, ASK_MS = 8000;
  var Match = window.ThirdEyeMatch;

  document.addEventListener("DOMContentLoaded", function () {
    var panel = document.querySelector("[data-locate-panel]"), page = window.thirdEyeLanding;
    if (!panel || !page || !Match) return;
    var openers = document.querySelectorAll("[data-locate]");
    var usable = window.isSecureContext && "geolocation" in navigator && "fetch" in window;
    if (!usable) { document.querySelector("[data-locate-unsupported]").hidden = false; return; }
    Array.prototype.forEach.call(openers, function (b) { b.hidden = false; });

    var card = panel.parentNode, heading = panel.querySelector("h2"), message = panel.querySelector("[data-locate-message]");
    var actions = panel.querySelector("[data-locate-actions]"), url = panel.getAttribute("data-boundaries");
    var model = Match.CLOSED, districts = null, slow = 0;

    function send(event) {
      var after = Match.next(model, event);
      if (after === model) return false;
      model = after;
      if (model.state !== "waiting" && model.state !== "slow") window.clearTimeout(slow);
      draw();
      return true;
    }

    var TEXT = {
      loading: "Preparing…",
      explain: "We use your location once, on your device, to suggest your district. Your coordinates are not sent to Third Eye or stored. The district you confirm is saved on this device.",
      waiting: "Waiting for your location…",
      slow: "Still waiting. Check for a permission message, or choose from the list.",
      outside: "Your location appears to be outside Tamil Nadu. You can still choose a district.",
      vague: "Your device could not place you closely enough.",
      denied: "Location is turned off for this site. You can choose your district instead.",
      unavailable: "We could not get your location.",
      timeout: "We could not get your location.",
      "file-error": "Location matching is not available right now."
    };

    function button(label, kind, run) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "lp-btn " + kind;
      b.textContent = label;
      b.addEventListener("click", run);
      actions.appendChild(b);
    }

    function draw() {
      var state = model.state, names = model.names, hadFocus = panel.contains(document.activeElement);
      panel.hidden = state === "closed";
      card.classList.toggle("is-locating", state !== "closed");
      panel.setAttribute("data-state", state);
      actions.textContent = "";
      page.suggest(state === "one" || state === "choose" ? names : []);
      if (state === "closed") { message.textContent = ""; return; }

      if (state === "one") {
        message.textContent = "You appear to be in " + names[0] + " district. Is this correct?";
        button("Yes, show orders", "", function () { confirm(names[0]); });
        button("Change district", "lp-btn-quiet", manual);
      } else if (state === "choose") {
        message.textContent = "You seem to be near a district boundary. Which one is yours?";
        names.forEach(function (name) { button(name, "", function () { confirm(name); }); });
      } else message.textContent = TEXT[state];

      if (state === "explain") button("Continue", "", ask);
      if (state === "unavailable" || state === "timeout") button("Try again", "", ask);
      if (state !== "one") button("Choose from the list", "lp-btn-quiet", manual);
      if (state === "outside") {
        var all = document.createElement("a");
        all.className = "lp-link"; all.href = "/orders"; all.textContent = "See all orders";
        actions.appendChild(all);
      }
      // The pressed button has just been replaced; keep keyboard users here.
      if (hadFocus && !panel.contains(document.activeElement)) heading.focus({ preventScroll: true });
      // On a phone a taller message must not leave the choices off screen.
      panel.scrollIntoView({ block: "nearest" });
    }

    function load() {
      if (districts) return Promise.resolve();
      var names = Array.prototype.slice.call(document.getElementById("home-district").options, 1).map(function (o) { return o.value; });
      return fetch(url, { credentials: "same-origin" })
        .then(function (r) { if (!r.ok) throw new Error("not found"); return r.json(); })
        .then(function (data) { districts = Match.prepare(data, names); });
    }

    function open() {
      page.showTamilNadu();
      if (!send({ type: "open" })) { heading.focus(); return; }
      var run = model.run;
      heading.focus({ preventScroll: true });
      load().then(function () { send({ type: "loaded", run: run }); }, function () { send({ type: "load-failed", run: run }); });
    }

    // The one place a position is requested: one reading, on a press.
    function ask() {
      if (!districts || !send({ type: "ask" })) return;
      var run = model.run;
      heading.focus({ preventScroll: true });
      slow = window.setTimeout(function () { send({ type: "slow", run: run }); }, SLOW_MS);
      navigator.geolocation.getCurrentPosition(function (position) {
        if (run !== model.run) return;
        var result;
        try {
          result = Match.match(districts, position.coords.longitude, position.coords.latitude, position.coords.accuracy);
        } catch (e) { send({ type: "error", code: 2, run: run }); return; }
        send({ type: "result", result: result, run: run });
      }, function (error) {
        send({ type: "error", code: error.code, run: run });
      }, { enableHighAccuracy: false, timeout: ASK_MS, maximumAge: 0 });
    }

    function close() {
      send({ type: "close" });
    }

    function manual() {
      close();
      page.focusSearch();
    }

    function confirm(name) {
      close();
      page.confirm(name);
    }

    Array.prototype.forEach.call(openers, function (b) { b.addEventListener("click", open); });
    panel.querySelector("[data-locate-close]").addEventListener("click", function () {
      close();
      card.querySelector("[data-locate]").focus();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || model.state === "closed") return;
      close();
      card.querySelector("[data-locate]").focus();
    });
    // Going back to India, or using the district box or map, closes the panel.
    window.addEventListener("popstate", close);
    card.parentNode.parentNode.querySelector(".map-stage").addEventListener("click", function (e) {
      if (model.state !== "closed" && e.target.closest(".map-d, [data-map-close]")) close();
    });
    document.querySelector("[data-map-close]").addEventListener("click", close);
  });
})();
