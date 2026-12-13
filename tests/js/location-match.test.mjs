// BP09: matching and panel states, run with `node --test tests/js/`.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";

const here = new URL(".", import.meta.url);
const Match = createRequire(import.meta.url)("../../goengine/workbench/static/location-match.js");
const data = JSON.parse(fs.readFileSync(new URL("../../goengine/workbench/static/tn-districts-match.json", here)));
const towns = JSON.parse(fs.readFileSync(new URL("towns.json", here)));
const names = Object.keys(towns);
const districts = Match.prepare(data, names);
const at = (lon, lat, accuracy = 50) => Match.match(districts, lon, lat, accuracy);

test("the approved values are in force", () => {
  assert.deepEqual([Match.MARGIN, Match.WORST, Match.MOST], [500, 10000, 4]);
  assert.equal(districts.length, 38);
});

test("every district town is matched to its district", () => {
  for (const [name, [lon, lat]] of Object.entries(towns)) {
    const found = at(lon, lat);
    assert.equal(found.names[0], name, name);
    assert.ok(found.state === "one" || (found.state === "choose" && found.names.length <= 4), name);
  }
});

// Points on each district's own edge must never be a single certain answer
// for a neighbour, and a shared edge must offer both sides.
test("points on every boundary are asked about, never guessed", () => {
  let shared = 0, checked = 0;
  for (const d of districts) {
    const ring = d.rings.reduce((a, b) => (a.length > b.length ? a : b));
    for (let i = 0; i < ring.length; i += Math.ceil(ring.length / 25)) {
      const found = at(ring[i][0], ring[i][1], 0);
      checked++;
      if (found.state === "vague") continue; // more than four meet here
      assert.ok(found.names.includes(d.name), `${d.name} at ${ring[i]}`);
      if (found.names.length > 1) { assert.equal(found.state, "choose"); shared++; }
    }
  }
  assert.ok(checked > 800 && shared > checked / 2, `${shared} of ${checked}`);
});

test("a position between neighbours offers both, the containing one first", () => {
  // Walk from Salem town to Namakkal town until the answer changes.
  const [a, b] = [towns.Salem, towns.Namakkal];
  const along = (t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  let border;
  for (let t = 0; t <= 1; t += 0.001) if (at(...along(t), 0).state === "choose") { border = along(t); break; }
  const found = at(...border, 0);
  assert.deepEqual(found.names.slice(0, 2).sort(), ["Namakkal", "Salem"]);
  assert.equal(found.names[0], "Salem");
});

test("outside the State, at sea and in Puducherry are not Tamil Nadu districts", () => {
  for (const [lon, lat] of [[77.594, 12.972], [76.947, 8.506], [79.83, 11.934], [79.834, 10.925], [80.6, 12.5], [72.87, 19.07], [0, 0]])
    assert.deepEqual(at(lon, lat), { state: "outside", names: [] }, `${lon},${lat}`);
});

test("imprecise or unreadable positions suggest nothing", () => {
  const [lon, lat] = towns.Salem;
  for (const accuracy of [10001, 50000, -1, NaN, undefined, null])
    assert.deepEqual(Match.match(districts, lon, lat, accuracy), { state: "vague", names: [] }, String(accuracy));
  assert.equal(at(NaN, lat).state, "vague");
  assert.equal(at(lon, Infinity).state, "vague");
});

test("never more than four choices", () => {
  for (const accuracy of [0, 500, 2000, 5000, 10000])
    for (const [lon, lat] of Object.values(towns)) {
      const found = at(lon, lat, accuracy);
      assert.ok(found.names.length <= 4);
      if (found.state === "vague") assert.equal(found.names.length, 0);
    }
  // Somewhere a 10 km circle does touch more than four: nothing is offered.
  let crowded = 0;
  for (let lon = 77; lon < 80; lon += 0.05)
    for (let lat = 9; lat < 13; lat += 0.05) if (at(lon, lat, 10000).state === "vague") crowded++;
  assert.ok(crowded > 0, "no point touches five districts");
});

test("a different or damaged boundary file is refused", () => {
  const copy = () => JSON.parse(JSON.stringify(data));
  const bad = [(d) => (d.version = 2), (d) => d.districts.pop(), (d) => (d.districts[0].name = "Atlantis"),
    (d) => (d.districts[0].rings = []), (d) => (d.districts[0].rings[0] = [1, 2, 3]), (d) => (d.districts[0].rings[0][2] = "x")];
  for (const spoil of bad) {
    const d = copy();
    spoil(d);
    assert.throws(() => Match.prepare(d, names));
  }
  assert.throws(() => Match.prepare(null, names));
});

const run = (...events) => events.reduce((model, event) => Match.next(model, typeof event === "function" ? event(model) : event), Match.CLOSED);
const open = { type: "open" }, ask = { type: "ask" };
const loaded = (m) => ({ type: "loaded", run: m.run });
const result = (state, list) => (m) => ({ type: "result", run: m.run, result: { state, names: list } });
const failed = (code) => (m) => ({ type: "error", run: m.run, code });

test("the ordinary journeys", () => {
  assert.equal(run(open).state, "loading");
  assert.equal(run(open, loaded).state, "explain");
  assert.equal(run(open, loaded, ask).state, "waiting");
  assert.equal(run(open, loaded, ask, (m) => ({ type: "slow", run: m.run })).state, "slow");
  assert.deepEqual(run(open, loaded, ask, result("one", ["Salem"])).names, ["Salem"]);
  for (const state of ["one", "choose", "outside", "vague"]) assert.equal(run(open, loaded, ask, result(state, [])).state, state);
  assert.equal(run(open, loaded, ask, failed(1)).state, "denied");
  assert.equal(run(open, loaded, ask, failed(2)).state, "unavailable");
  assert.equal(run(open, loaded, ask, failed(3)).state, "timeout");
  assert.equal(run(open, loaded, ask, failed(99)).state, "unavailable");
  assert.equal(run(open, (m) => ({ type: "load-failed", run: m.run })).state, "file-error");
});

test("a position is only asked for from a press, after the file is ready", () => {
  assert.equal(run(ask).state, "closed");
  assert.equal(run(open, ask).state, "loading");
  assert.equal(run(open, (m) => ({ type: "load-failed", run: m.run }), ask).state, "file-error");
  assert.equal(run(open, loaded, ask, ask).state, "waiting"); // a second press asks nothing more
  assert.equal(run(open, loaded, ask, failed(1), ask).state, "denied"); // no retry once refused
  assert.equal(run(open, loaded, ask, failed(3), ask).state, "waiting");
});

test("answers that arrive late are ignored", () => {
  const waiting = run(open, loaded, ask);
  const answer = { type: "result", run: waiting.run, result: { state: "one", names: ["Salem"] } };
  const closed = Match.next(waiting, { type: "close" });
  assert.equal(Match.next(closed, answer), closed);
  const reopened = Match.next(Match.next(closed, open), { type: "loaded", run: closed.run + 1 });
  assert.equal(Match.next(reopened, answer), reopened);
  const again = Match.next(reopened, ask);
  assert.equal(Match.next(again, answer), again); // the earlier request's answer
  assert.equal(Match.next(again, { type: "slow", run: waiting.run }), again);
});
