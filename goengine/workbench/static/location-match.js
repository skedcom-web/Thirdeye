/* Turns a position into a district, and says what the location panel may do
   next. Pure functions only: nothing here reads the page, the network or
   storage, so a position passed in goes nowhere else. Tested by tests/js. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.ThirdEyeMatch = factory();
})(this, function () {
  "use strict";

  var MARGIN = 500;    // metres added to the device's accuracy
  var WORST = 10000;   // accuracy worse than this suggests nothing
  var MOST = 4;        // never offer more than this many districts
  var KY = 110574;     // metres per degree of latitude

  // Checks the boundary file and unpacks it. Throws if anything is off, so
  // the page never guesses from a damaged or different file.
  function prepare(data, expected) {
    if (!data || data.version !== 1 || !(data.scale > 0) || !Array.isArray(data.districts)) throw new Error("unknown boundary file");
    var names = data.districts.map(function (d) { return d.name; });
    if (names.length !== 38 || names.slice().sort().join("|") !== expected.slice().sort().join("|")) throw new Error("district names differ");
    return data.districts.map(function (d) {
      var box = [Infinity, Infinity, -Infinity, -Infinity];
      var rings = d.rings.map(function (flat) {
        if (!Array.isArray(flat) || flat.length < 6 || flat.length % 2) throw new Error("broken ring");
        var x = 0, y = 0, ring = [];
        for (var i = 0; i < flat.length; i += 2) {
          if (!Number.isFinite(flat[i]) || !Number.isFinite(flat[i + 1])) throw new Error("broken ring");
          x += flat[i]; y += flat[i + 1];
          var p = [x / data.scale, y / data.scale];
          box = [Math.min(box[0], p[0]), Math.min(box[1], p[1]), Math.max(box[2], p[0]), Math.max(box[3], p[1])];
          ring.push(p);
        }
        return ring;
      });
      if (!rings.length) throw new Error("district without a shape");
      return { name: d.name, rings: rings, box: box };
    });
  }

  // { state: "one" | "choose" | "outside" | "vague", names: [...] }
  function match(districts, lon, lat, accuracy) {
    if (!Number.isFinite(lon) || !Number.isFinite(lat) || !Number.isFinite(accuracy) || accuracy < 0 || accuracy > WORST) return { state: "vague", names: [] };
    var radius = accuracy + MARGIN, kx = 111320 * Math.cos(lat * Math.PI / 180), found = [];
    districts.forEach(function (d) {
      if (lon < d.box[0] - radius / kx || lon > d.box[2] + radius / kx || lat < d.box[1] - radius / KY || lat > d.box[3] + radius / KY) return;
      var inside = false, best = Infinity;
      d.rings.forEach(function (ring) {
        for (var i = 0, j = ring.length - 1; i < ring.length; j = i++) {
          var x1 = ring[j][0], y1 = ring[j][1], x2 = ring[i][0], y2 = ring[i][1];
          if ((y1 > lat) !== (y2 > lat) && lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1) inside = !inside;
          var ax = (x1 - lon) * kx, ay = (y1 - lat) * KY, dx = (x2 - x1) * kx, dy = (y2 - y1) * KY;
          var t = Math.max(0, Math.min(1, -(ax * dx + ay * dy) / (dx * dx + dy * dy || 1)));
          best = Math.min(best, Math.hypot(ax + t * dx, ay + t * dy));
        }
      });
      if (inside || best <= radius) found.push({ name: d.name, inside: inside, distance: inside ? 0 : best });
    });
    found.sort(function (a, b) { return b.inside - a.inside || a.distance - b.distance; });
    if (!found.length) return { state: "outside", names: [] };
    if (found.length > MOST) return { state: "vague", names: [] };
    return { state: found.length === 1 && found[0].inside ? "one" : "choose", names: found.map(function (f) { return f.name; }) };
  }

  /* The panel's states. `run` numbers each request, so an answer that comes
     after the citizen has closed the panel or moved on is ignored. */
  var CLOSED = { state: "closed", run: 0, names: [] };
  var ASKING = { waiting: true, slow: true };
  var ERRORS = { 1: "denied", 2: "unavailable", 3: "timeout" };

  function next(model, event) {
    function to(state, names, run) { return { state: state, run: run === undefined ? model.run : run, names: names || [] }; }
    var current = event.run === undefined || event.run === model.run;
    switch (event.type) {
      case "open": return model.state === "closed" ? to("loading", [], model.run + 1) : model;
      case "close": return to("closed", [], model.run + 1);
      case "loaded": return current && model.state === "loading" ? to("explain") : model;
      case "load-failed": return current && model.state === "loading" ? to("file-error") : model;
      case "ask": return ["explain", "timeout", "unavailable"].indexOf(model.state) > -1 ? to("waiting", [], model.run + 1) : model;
      case "slow": return current && model.state === "waiting" ? to("slow") : model;
      case "result": return current && ASKING[model.state] ? to(event.result.state, event.result.names) : model;
      case "error": return current && ASKING[model.state] ? to(ERRORS[event.code] || "unavailable") : model;
      default: return model;
    }
  }

  return { prepare: prepare, match: match, next: next, CLOSED: CLOSED, MARGIN: MARGIN, WORST: WORST, MOST: MOST };
});
