/* Tests for the panel's pure helpers, plus an ES5 parse of both pages.

     node --expose-internals --test panel/tests/panel.test.js

   No packages needed. The ES5 check borrows the parser inside Node and
   is skipped without --expose-internals. The bridge never serves this
   folder. */
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const PANEL = path.join(__dirname, "..");
const read = (f) => fs.readFileSync(path.join(PANEL, f), "utf8");

const src = read("index.html")
  .split("/* HUD_PURE_BEGIN */")[1].split("/* HUD_PURE_END */")[0];
const h = new Function(src + `; return { fmtNum, fmtSigned, fmtMetres,
  fmtSeconds, isUnsure, levelClass, annInfo, aidInfo, weaponCounts,
  isScaleGuess, fmtPct, pctUnit, placeFromNav, parseScu, miningFinds, findTotals, autoMiningTab };`)();

test("missing numbers read as a dash, never as 0", () => {
  for (const v of [null, undefined, NaN, "7"]) {
    assert.equal(h.fmtNum(v), "—");
    assert.equal(h.fmtSigned(v), "—");
    assert.equal(h.fmtMetres(v), "—");
    assert.equal(h.fmtSeconds(v), "—");
    assert.equal(h.levelClass(v), "");
  }
  assert.equal(h.fmtNum(0), "0");
});

test("number formats", () => {
  assert.equal(h.fmtSigned(3.2, 0, " m/s"), "+3 m/s");
  assert.equal(h.fmtSigned(-0.2, 0), "0");
  assert.equal(h.fmtMetres(9500), "9500 m");
  assert.equal(h.fmtMetres(12500), "12.5 km");
  assert.equal(h.fmtMetres(4.2e10), "42.00 Gm");
  assert.equal(h.fmtSeconds(65), "1m 05s");
});

test("a 0 that may be unset is amber, a reported low is red", () => {
  const frame = { zero_or_unset: ["fuel_pct"] };
  assert.equal(h.isUnsure(frame, "fuel_pct"), true);
  assert.equal(h.isUnsure(frame, "shield_pct"), false);
  assert.equal(h.isUnsure(null, "fuel_pct"), false);
  assert.equal(h.levelClass(0, true), "warn");
  assert.equal(h.levelClass(0, false), "bad");
  assert.equal(h.levelClass(20), "warn");
  assert.equal(h.levelClass(80), "");
});

test("a percentage of unverified scale never reads as certain", () => {
  const frame = { scale_unverified: ["fuel_pct"], zero_or_unset: ["shield_pct"] };
  assert.equal(h.fmtPct(100, h.isScaleGuess(frame, "fuel_pct")), "100%?");
  assert.equal(h.fmtPct(60, false), "60%");
  assert.equal(h.fmtPct(null, true), "—");
  assert.equal(h.isScaleGuess(frame, "shield_pct"), false);
  assert.equal(h.isUnsure(frame, "fuel_pct"), false);
  assert.equal(h.isScaleGuess({}, "fuel_pct"), false);
});

test("the status strip sign: unverified, mock and missing differ", () => {
  const live = { scale_unverified: ["fuel_pct"] };
  const mock = { scale_unverified: [] };
  assert.equal(h.pctUnit(live, "fuel_pct", 100), "%?");
  assert.equal(h.pctUnit(live, "fuel_pct", 0), "%?");
  assert.equal(h.pctUnit(mock, "fuel_pct", 100), "%");
  assert.equal(h.pctUnit(live, "fuel_pct", null), "");
  assert.equal(h.pctUnit(null, "fuel_pct", undefined), "");
});

test("warning lights and flight aids", () => {
  assert.equal(h.annInfo("MAJOR_FLASHING").cls, "bad flash");
  assert.equal(h.annInfo(undefined).text, "—");
  assert.equal(h.aidInfo({ enabled: false, active: true }).text, "N/A");
  assert.equal(h.aidInfo({ enabled: true, active: true }).text, "ON");
  assert.equal(h.aidInfo(undefined).text, "—");
  assert.equal(h.weaponCounts({ items: [] }), null);
  assert.deepEqual(h.weaponCounts({ items: [{ ready: true }, {}] }),
    { ready: 1, total: 2 });
});

test("location parts for a find", () => {
  const nav = (...n) => ({ location: { hierarchy: n.map((name) => ({ name })) } });
  assert.equal(h.placeFromNav(null), null);
  assert.equal(h.placeFromNav(nav()), null);
  assert.deepEqual(h.placeFromNav(nav("Stanton")),
    { system: "Stanton", body: "", zone: "", label: "Stanton" });
  assert.deepEqual(h.placeFromNav(nav("Stanton", "Hurston", "Aberdeen")),
    { system: "Stanton", body: "Hurston", zone: "Aberdeen",
      label: "Stanton › Hurston › Aberdeen" });
});

test("SCU input", () => {
  assert.equal(h.parseScu(""), null);
  assert.equal(h.parseScu(" 12,5 "), 12.5);
  assert.ok(Number.isNaN(h.parseScu("lots")));
  assert.ok(Number.isNaN(h.parseScu("-3")));
});

test("finds: filtering, order, totals", () => {
  const mk = (o) => Object.assign({ kind: "mining", system: "Stanton",
    zone: "Aberdeen" }, o);
  const all = [mk({ resource: "Quantanium", scu: 0.1, created: 1 }),
    mk({ resource: "quantanium", scu: 0.2, created: 3 }),
    mk({ resource: "Gold", zone: "Daymar", created: 2 }),
    { kind: "danger", system: "Stanton", zone: "Aberdeen" }];
  const here = { system: "Stanton", body: "Hurston", zone: "Aberdeen" };
  assert.deepEqual(h.miningFinds(all, here, false).map((m) => m.created),
    [3, 2, 1]);
  assert.equal(h.miningFinds(all, here, true).length, 2);
  assert.equal(h.miningFinds(null, null, true).length, 0);
  const tot = h.findTotals(h.miningFinds(all, here, false));
  assert.equal(tot[0].scu, 0.3);
  assert.equal(tot[1].noAmount, 1);
});

test("auto-open Mining goes there and back, and leaves a manual move alone", () => {
  let s = h.autoMiningTab(null, "MINING", "hud", null);
  assert.deepEqual(s, { tab: "mining", back: "hud" });
  assert.equal(h.autoMiningTab("MINING", "MINING", "controls", "hud").tab, "controls");
  assert.deepEqual(h.autoMiningTab("MINING", "FLIGHT", "mining", "hud"),
    { tab: "hud", back: null });
  assert.equal(h.autoMiningTab("MINING", "FLIGHT", "controls", "hud").tab, "controls");
  assert.equal(h.autoMiningTab("FLIGHT", "FLIGHT", "controls", null).tab, "controls");
});

let acorn = null;
try { acorn = require("internal/deps/acorn/acorn/dist/acorn"); } catch (e) {}
test("a spool button follows the quantum drive, not the master mode", () => {
  const page = read("index.html");
  const code = page.slice(page.indexOf("var TRANSITION_STATES"),
    page.indexOf("function applyTileState"));
  const cls = new Function("derivedBinding",
    code + "; return stateClassFor;")(() => null);
  // Seen live: SCM, drive idle, master mode "spooled".
  const live = (q) => ({ "vehicle.master_mode.spooled": true,
    "vehicle.quantum.state": q });
  for (const state of ["vehicle.quantum.state", "vehicle.master_mode.spooled"]) {
    assert.equal(cls({ state }, live("IDLE")).cls, "off");
    assert.equal(cls({ state }, live("ALIGNING")).cls, "transition");
    assert.equal(cls({ state }, live("TRAVELING")).cls, "on");
    assert.equal(cls({ state }, { "vehicle.master_mode.spooled": true }).cls, "");
  }
});

test("both pages parse as ES5 (old iPad Safari)",
  { skip: acorn ? false : "run with --expose-internals" }, () => {
    for (const file of ["index.html", "map.html"]) {
      const re = /<script(?![^>]*\ssrc=)[^>]*>([\s\S]*?)<\/script>/g;
      let m, n = 0;
      const html = read(file);
      while ((m = re.exec(html))) { acorn.parse(m[1], { ecmaVersion: 5 }); n++; }
      assert.ok(n > 0, file);
    }
  });

// Execute the map's actual lifecycle/rendering functions with a synthetic
// clock, DOM and frames. No browser, sockets, game data or saved user state.
const mapSource = read("map.html");
function mapFunction(name) {
  const match = mapSource.match(new RegExp("^function " + name + "\\([^]*?^}", "m"));
  assert.ok(match, name);
  return match[0];
}
function mapHarness() {
  let now = 10000;
  const nodes = {}, docEvents = {}, calls = [], posts = [], alerts = [];
  function element() {
    return {
      textContent: "", innerHTML: "", className: "", style: {}, value: "",
      disabled: false, children: [], handlers: {},
      appendChild(child) { this.children.push(child); },
      addEventListener(type, fn) { this.handlers[type] = fn; },
      focus() {}
    };
  }
  const node = (id) => nodes[id] || (nodes[id] = element());
  const place = { id: "a", name: "Alpha", type: "planet", parentId: "s" };
  const destination = { id: "b", name: "Beta", type: "planet", parentId: "s" };
  const empty = () => ({ loc: null, systemId: null, system: null,
    herePlace: null, destPlace: null, heading: null, contract: null, quantum: null });
  const c = {
    Date: { now: () => now }, Math, JSON, Array,
    document: { hidden: false, getElementById: node, createElement: element,
      addEventListener(type, fn) { docEvents[type] = fn; } },
    lastFrameAt: 0, lastFrame: null, lastInfo: null, lastBody: null,
    telemetryExpired: false, dataReady: true, jumpTrack: {}, jumpStop: null,
    JUMP_START: 0.02, JUMP_END: 0.97, evBusy: false, builtSystemId: "s", ROUTE_KEY: "r", PLACE_LL: {},
    L: { latLng: (lat, lng) => ({ lat, lng }) },
    localStorage: { setItem() {}, removeItem() { calls.push("route-removed"); } },
    prevShipSystemId: null, lastRouteKey: "", lastContractKey: null,
    lastDoneIdx: -2, dynKey: "", galaxyDynKey: "",
    dynLayer: { clearLayers() { calls.push("clear-ship"); } },
    buildGalaxyDyn(id) { calls.push(["galaxy", id]); },
    view: { level: "galaxy", systemId: null }, followMode: false,
    mapSel: { systemId: "s", placeId: "b", source: "map" },
    route: { targetId: "b", steps: [{ placeId: "b", label: "Travel to Beta" }] },
    dangerTarget: null, dangerFromTelemetry: false,
    DANGER_LABELS: {},
    evItems: [], plannedStops: null, mapMarkers: [], serviceFilter: null,
    quantumActionId: "mock.spool", lastShipKey: null, learnedDirty: false,
    lastGamelog: null, evSeen: 0, lastMarkersRev: 0, lastOmRev: 0,
    PLACE_BY_ID: { a: place, b: destination },
    SYSTEM_BY_ID: { s: { id: "s", name: "Synthetic system" } },
    TYPE_LABELS: {}, MAP_UNIVERSE: { places: [place, destination] }, FIND_MAX: 12,
    mapNorm: (s) => String(s || "").toLowerCase(), esc: (s) => String(s),
    navInfo: (frame) => frame ? frame.info : empty(),
    systemOfPlace: (p) => p.parentId,
    planetOfPlace: () => null,
    alert: (message) => alerts.push(message),
    setText: (id, value) => { node(id).textContent = value; },
    renderNavLoc(info) { node("nav-loc").textContent = info.herePlace ? info.herePlace.name : "—"; },
    fmtEta: (v) => String(v), fmtDist: (v) => String(v), compass: () => "N",
    renderSysSeg: (info) => { node("system-current").textContent = info.systemId; },
    activeDangerAt: () => [], renderLearnedBox() {}, findPlaceInText: () => null,
    computeRouteFrom: (here, sys, target) => ({ steps: here === target ? [] : [{}] }),
    isAncestorPlace: (a, b) => a.id === b.id,
    renderContracts() { c.contracts = c.buildContracts(); },
    xhrJSON(method, url, body) { posts.push({ method, url, body }); },
    selectPlace(id, source) { c.mapSel = { systemId: "s", placeId: id, source }; },
    setFollow(on) { c.followMode = on; }
  };
  for (const name of ["drawRoute", "resolveOms", "learnQtName", "renderEvents",
    "fetchEvents", "loadMarkers", "fetchOms", "findQuantumAction", "rebuildForLearned",
    "enterSystem", "buildSystem", "refreshDyn", "renderMarkerLayer", "renderMarkerList", "fitHereDest",
    "handleFocus"]) c[name] = () => calls.push(name);
  vm.createContext(c);
  for (const name of ["streamStale", "expireMapTelemetry", "receiveMapFrame",
    "resumeMapTelemetry", "processFrame", "setPill", "renderCards", "renderSpoolState",
    "renderSelCard", "routeDoneIndex", "findPlaces", "placeFits", "placeHasFind",
    "renderFind", "buildContracts", "contractProgress", "openDangerForm",
    "markerWriteOK", "deleteMarker", "loadMarkers", "trackJump", "trackProgress",
    "endJump", "jumpOrigin", "originLL", "originNote", "spaceNoteFor", "shipPos", "setRoute",
    "renderRouteChip", "offRoute"])
    vm.runInContext(mapFunction(name), c);
  for (const id of ["marker-add", "nav-danger", "dg-save", "sel-danger",
    "sel-spool", "recenterBtn", "q-dest", "sel-mark"]) {
    const start = mapSource.indexOf('document.getElementById("' + id + '").addEventListener("click",');
    assert.ok(start >= 0, id);
    const end = mapSource.indexOf("\n  });", start);
    vm.runInContext(mapSource.slice(start, end + 6), c);
  }
  vm.runInContext('document.addEventListener("click", expireMapTelemetry, true);', c);
  function frame() {
    return { mock: true, ship: "Synthetic ship", quantum: "Spooling",
      states: { "vehicle.quantum.spool_ratio": 0.5 },
      info: { ...empty(), loc: { hierarchy: [{ name: "Synthetic system" }, { name: "Alpha" }] },
        herePlace: place, destPlace: destination, heading: 90, systemId: "s",
        contract: { title: "Synthetic contract", completed: 1, total: 3, objective: "" },
        quantum: { eta_s: 10, remaining_m: 500 }, destName: "Beta" } };
  }
  return { c, node, calls, posts, alerts, frame,
    advance(ms) { now += ms; },
    receive(f = frame()) { c.receiveMapFrame({ data: JSON.stringify(f) }); },
    click(id) { docEvents.click(); node(id).handlers.click(); }
  };
}

test("map timeout clears current telemetry, progress and controls but keeps manual selection", () => {
  const h = mapHarness();
  h.node("fd-text").value = "a";
  h.receive();
  assert.equal(h.node("nav-loc").textContent, "Alpha");
  assert.equal(h.node("sel-spool").disabled, false);
  assert.equal(h.c.contracts.length, 1);
  const selected = h.c.mapSel, route = h.c.route, view = h.c.view;
  h.advance(2501);
  h.c.expireMapTelemetry();
  assert.equal(h.c.lastInfo, null);
  assert.equal(h.c.lastFrame, null);
  assert.equal(h.c.lastBody, null);
  assert.equal(h.node("pillText").textContent, "NO DATA");
  for (const id of ["nav-loc", "nav-hdg", "q-eta", "q-dist", "q-state"])
    assert.equal(h.node(id).textContent, "—", id);
  for (const id of ["sel-spool", "nav-danger", "marker-add", "recenterBtn"])
    assert.equal(h.node(id).disabled, true, id);
  assert.equal(h.c.contracts.length, 0);
  assert.equal(h.c.findPlaces("a", null)[0].steps, null);
  assert.match(h.node("fd-note").textContent, /Alphabetical/);
  assert.equal(h.node("sel-flags").innerHTML, "");
  assert.equal(h.c.mapSel, selected);
  assert.equal(h.c.route, route);
  assert.equal(h.c.view, view);
  assert.equal(h.c.followMode, false);
  assert.ok(h.calls.includes("clear-ship"));
  assert.ok(h.calls.some((x) => Array.isArray(x) && x[0] === "galaxy" && x[1] === null));
});

test("stale map interactions cannot act on the old ship between timer ticks", () => {
  const h = mapHarness();
  h.receive();
  h.advance(2501);
  for (const id of ["sel-spool", "marker-add", "nav-danger", "q-dest", "recenterBtn"])
    h.click(id);
  assert.equal(h.posts.length, 0);
  assert.equal(h.c.mapSel.placeId, "b");
  assert.equal(h.c.followMode, false);
});

test("stale navigation danger form closes; deliberately selected place form survives", () => {
  const h = mapHarness();
  h.receive();
  h.click("nav-danger");
  assert.equal(h.c.dangerFromTelemetry, true);
  h.advance(2501);
  h.click("dg-save");
  assert.equal(h.posts.length, 0);
  assert.equal(h.c.dangerTarget, null);
  h.click("sel-danger");
  assert.equal(h.c.dangerFromTelemetry, false);
  assert.ok(h.c.dangerTarget);
  h.c.expireMapTelemetry();
  assert.ok(h.c.dangerTarget);
});

test("hidden tab return cannot repaint expired frames; a fresh frame recovers", () => {
  const h = mapHarness();
  h.receive();
  const old = h.c.lastFrame;
  h.c.document.hidden = true;
  h.advance(3000);
  h.c.document.hidden = false;
  h.c.resumeMapTelemetry();
  h.c.processFrame(old); // late asynchronous redraw must also stay expired
  assert.equal(h.node("pillText").textContent, "NO DATA");
  assert.equal(h.node("q-eta").textContent, "—");
  h.receive();
  assert.equal(h.node("pillText").textContent, "MOCK");
  assert.equal(h.node("nav-loc").textContent, "Alpha");
  assert.equal(h.node("q-eta").textContent, "10");
  assert.equal(h.node("sel-spool").disabled, false);
  assert.equal(h.node("marker-add").disabled, false);
  assert.equal(h.c.contracts.length, 1);
  assert.equal(h.c.mapSel.placeId, "b");
});

test("a fresh frame after an unobserved gap cannot reuse the old jump origin", () => {
  const h = mapHarness();
  h.receive();
  h.advance(3000);
  const next = h.frame();
  next.info.herePlace = null;
  h.receive(next);
  assert.equal(h.c.lastBody, null);
  assert.equal(h.c.prevShipSystemId, "s");
  assert.equal(h.node("pillText").textContent, "MOCK");
});

test("map marker write failures report errors and retain the form and list", () => {
  const h = mapHarness();
  h.receive();
  const markers = [{ id: "legacy", name: "Synthetic saved marker" }];
  h.c.mapMarkers = markers;
  h.c.xhrJSON = (method, url, body, callback) => {
    callback(503, { ok: false, error: "Synthetic write failure" });
  };
  h.node("marker-name").value = "New marker";
  h.click("marker-add");
  assert.equal(h.node("marker-name").value, "New marker");
  h.c.deleteMarker("legacy");
  h.click("sel-mark");
  h.click("sel-danger");
  h.click("dg-save");
  assert.equal(h.node("danger-form").style.display, "");
  assert.equal(h.c.mapMarkers, markers);
  assert.equal(h.alerts.length, 4);
  assert.ok(h.alerts.every((message) => message === "Synthetic write failure"));
});

test("map marker load failures are visible and do not replace the saved list", () => {
  const h = mapHarness();
  const previous = [{ id: "old", name: "Synthetic saved marker" }];
  h.c.mapMarkers = previous;
  h.c.xhrJSON = (method, url, body, callback) => {
    callback(503, { ok: false, error: "Existing marker data could not be read" });
  };
  h.c.loadMarkers();
  assert.equal(h.c.mapMarkers, previous);
  assert.match(h.node("marker-error").textContent, /could not be read/);
  h.c.xhrJSON = (method, url, body, callback) => callback(200, { markers: [] });
  h.c.loadMarkers();
  assert.equal(h.node("marker-error").textContent, "");
});

test("mining marker load failures are visible and clear after recovery", () => {
  const previous = [{ id: "old", kind: "mining", resource: "Synthetic ore" }];
  const messages = {};
  const context = {
    markers: previous, markersRev: 1,
    getJSON(url, callback) { callback(503, { error: "Existing marker data could not be read" }); },
    put(id, text) { messages[id] = text; }, renderFinds() {}
  };
  vm.createContext(context);
  const source = read("index.html").match(/^function loadFinds\([^]*?^}/m)[0];
  vm.runInContext(source + "\nloadFinds();", context);
  assert.equal(context.markers, previous);
  assert.equal(context.markersRev, null);
  assert.match(messages["find-error"], /could not be read/);
  context.getJSON = (url, callback) => callback(200, { markers: [] });
  vm.runInContext("loadFinds();", context);
  assert.equal(messages["find-error"], "");
});

/* ---- quantum stops, routes and events on the map ---- */
function jumpFrames(h) {
  h.c.view = { level: "system", systemId: "s" };
  h.c.PLACE_LL = { a: { lat: 0, lng: 0 }, b: { lat: 100, lng: 200 } };
  h.c.hereLatLng = (info) => h.c.PLACE_LL[info.herePlace.id];
  h.c.streamStale = () => false;
  return (here, dest, left) => {
    const f = h.frame();
    f.info.herePlace = here;
    f.info.destPlace = dest;
    f.info.quantum = dest ? { eta_s: 1, remaining_m: left } : null;
    h.receive(f);
    const pos = h.c.shipPos(h.c.lastInfo);
    return pos && pos.ll && [pos.ll.lat, pos.ll.lng];
  };
}

test("stopping quantum half way leaves the ship half way, not at the origin", () => {
  const h = mapHarness(), send = jumpFrames(h);
  const { a, b } = h.c.PLACE_BY_ID;
  h.c.route = null;
  send(a, null);
  send(a, b, 1000);
  assert.deepEqual(send(null, b, 1000), [0, 0]);
  assert.deepEqual(send(null, b, 500), [50, 100]);
  send(null, b, 0); // an unset distance is not an arrival
  assert.deepEqual(send(null, null), [50, 100]);
  assert.match(h.c.originNote(h.c.jumpOrigin("s")), /Stopped on the way to Beta/);
  assert.equal(h.node("nav-danger").disabled, true); // no place to flag
  // a new jump starts from the stop
  assert.deepEqual(send(null, b, 400), [50, 100]);
  assert.deepEqual(send(null, b, 200), [75, 150]);
  assert.deepEqual(send(null, null), [75, 150]);
  // a named place always wins
  assert.deepEqual(send(a, null), [0, 0]);
  assert.deepEqual(send(null, null), [0, 0]);
  assert.equal(h.c.jumpStop, null);
});

test("clearing a destination before jumping does not move the ship", () => {
  const h = mapHarness(), send = jumpFrames(h);
  const { a, b } = h.c.PLACE_BY_ID;
  send(a, b, 1000);
  send(null, b, 999);
  assert.deepEqual(send(null, null), [0, 0]);
  assert.equal(h.c.jumpStop, null);
});

test("a route ends on arrival, named by the feed or by the finished jump", () => {
  let h = mapHarness(), send = jumpFrames(h);
  let { a, b } = h.c.PLACE_BY_ID;
  send(a, b, 1000);
  assert.ok(h.c.route);
  send(b, null);
  assert.equal(h.c.route, null);
  assert.equal(h.node("routeChip").style.display, "none");

  h = mapHarness(); send = jumpFrames(h);
  ({ a, b } = h.c.PLACE_BY_ID);
  send(a, b, 1000);
  send(null, b, 10);
  assert.ok(h.c.route);
  assert.deepEqual(send(null, null), [100, 200]);
  assert.equal(h.c.route, null);
  assert.ok(h.calls.includes("route-removed"));
});

test("overlapping event fetches add nothing twice; a bridge restart starts over", () => {
  const h = mapHarness(), replies = [];
  h.c.xhrJSON = (m, url, body, cb) => replies.push({ url, cb });
  vm.runInContext(mapFunction("fetchEvents"), h.c);
  const ev = (...ids) => ids.map((id) => ({ id, type: "location" }));
  h.c.fetchEvents(); h.c.fetchEvents(); h.c.fetchEvents();
  assert.equal(replies.length, 1);
  replies[0].cb(200, { events: ev(1, 2, 2), latest: 2 });
  assert.deepEqual(h.c.evItems.map((e) => e.id), [1, 2]);
  h.c.fetchEvents();
  replies[1].cb(0, null); // a failed request must not block the next
  h.c.fetchEvents();
  replies[2].cb(200, { events: [], latest: 1 });
  assert.equal(replies[3].url, "/api/events?since=0");
  replies[3].cb(200, { events: ev(1), latest: 1 });
  assert.deepEqual(h.c.evItems.map((e) => e.id), [1]);
  assert.equal(h.c.evSeen, 1);
});

test("a route is drawn only from a known ship position", () => {
  const h = mapHarness(), send = jumpFrames(h), lines = [];
  const { a, b } = h.c.PLACE_BY_ID;
  h.c.PLACE_BY_ID.m = { id: "m", name: "Middle", parentId: "s" };
  h.c.PLACE_LL.m = { lat: 9, lng: 9 };
  h.c.routeLayer = { clearLayers() { lines.length = 0; }, addLayer(l) { lines.push(l); } };
  h.c.L.polyline = (pts) => pts.length;
  h.c.themeColor = () => "";
  h.c.route = { targetId: "b", steps: [{ placeId: "m" }, { placeId: "b" }] };
  vm.runInContext(mapFunction("drawRoute"), h.c);
  send(null, null); // open space after a reload
  h.c.drawRoute();
  assert.deepEqual(lines, []);
  send(a, null);
  h.c.drawRoute();
  assert.deepEqual(lines, [3]);
  h.c.lastInfo = null; // no data
  h.c.drawRoute();
  assert.deepEqual(lines, []);
});

test("a destination off the route hides its line; jumping there ends it", () => {
  const h = mapHarness(), send = jumpFrames(h), lines = [];
  const { a, b } = h.c.PLACE_BY_ID;
  const other = { id: "o", name: "Other", type: "station", parentId: "s" };
  h.c.PLACE_BY_ID.o = other;
  h.c.PLACE_LL.o = { lat: 9, lng: 9 };
  h.c.routeLayer = { clearLayers() { lines.length = 0; }, addLayer(l) { lines.push(l); } };
  h.c.L.polyline = (pts) => pts.length;
  h.c.themeColor = () => "";
  vm.runInContext(mapFunction("drawRoute"), h.c);
  send(a, null); h.c.drawRoute();
  assert.deepEqual(lines, [2]);
  send(null, other, 1000); h.c.drawRoute();
  assert.deepEqual(lines, []);
  assert.ok(h.c.route);              // only chosen, not under way
  send(null, null); h.c.drawRoute();
  assert.deepEqual(lines, [2]);      // cancelled: the route is back
  send(null, other, 1000);
  send(null, other, 900);
  assert.equal(h.c.route, null);
  // a jump along the route, or to a gateway on the way out, keeps it
  h.c.route = { targetId: "b", sysPath: ["s", "t"], steps: [{ placeId: "b" }] };
  assert.equal(h.c.offRoute(b), false);
  assert.equal(h.c.offRoute({ id: "g", name: "Pyro Gateway", type: "station" }), false);
  assert.equal(h.c.offRoute(other), true);
});
