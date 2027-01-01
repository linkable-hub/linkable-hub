// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The satellite map under the network map: pictures from a map service that the user turned on (imagery.py). Leaflet does the panning, zooming and tiles.
// This page can't reach that service. A frame does, and may reach nothing else. So the service gets no cookies. It does see the user's internet address and
// the area, but not the address under which Home Assistant is opened. Only a service that asks for that ("named": OpenStreetMap) gets it, without the page.
import {h, choose, confirmFirst, iconButton, say, toast} from "./util.js";
import {card} from "./parts.js";
import {carry} from "./property.js";

const TILE = 256, WORLD = 40075016.685578488, LEVELS = 22;        // LEVELS as in imagery.py
const NEAR = 16, HOUSE = 19, FAR_AWAY = {spot: [39.8, -98.6], zoom: 4};        // placing needs NEAR, and starts at HOUSE. Without a home: the whole country
const STEP = 6, FAR_STEP = 40, SAVE_MS = 1200, SLOW_MS = 1500, FRAME_MS = 15000;

let L = null, loading = false, failed = false;
let map = null, box = null, note = null, source = "", drawn = null;     // drawn: where the svg was drawn: its zoom, and what stands at its 0, 0
let tiles = null;                 // the frame that fetches the pictures, and what is asked for
let editing = false, picked = null, asked = false, tidy = false, context = null, things = [];
const later = new Set();          // skipped while placing
const moved = new Map(), saving = new Map();          // as in property.js
let unsaid = null, held = false;       // the placed bridge that the arrow keys move. It is saved, with one question, when the user goes on to something else

const onBridge = target => target.closest?.("[data-k]")?.dataset.k === `hub-${unsaid}`;
addEventListener("pointerdown", () => { held = true; }, true);
for (const kind of ["pointerup", "pointercancel"]) addEventListener(kind, () => { held = false; }, true);
addEventListener("click", e => { if (unsaid && !onBridge(e.target)) setTimeout(settle); });
document.addEventListener("focusin", e => { if (unsaid && !held && !onBridge(e.target)) setTimeout(settle); });
function settle() {
  const id = unsaid;
  unsaid = null;
  if (id) save(id, true, true);
}

const same = (a, b) => a && b ? Math.abs(a.lat - b.lat) < 1e-6 && Math.abs(a.lon - b.lon) < 1e-6 : !a && !b;
export function groundOf(id, saved) {
  if (moved.has(id) && !saving.has(id) && same(moved.get(id), saved)) moved.delete(id);
  return moved.has(id) ? moved.get(id) : saved || null;
}
export const placingGround = () => editing;
export function startGround({view, render}) {
  editing = Boolean(view.map.satellite.source);          // else the user chooses a map service first
  render();
  scrollTo(0, 0);
}
export function leaveGround() {          // Escape
  const was = editing;
  if (picked) picked = null; else if (editing) done();
  return was;
}
export function forgetGround() {          // another page: there is no time for the question
  if (unsaid) send(unsaid, moved.get(unsaid), false);
  unsaid = null;
  editing = asked = false; picked = null;
  later.clear();
}
function done() {
  editing = false;
  asked = true;
  picked = null;
  later.clear();
  settle();
}

// -- the pictures ----------------------------------------------------------------------------------------------------------------

class Tiles {
  constructor(about) {
    const {port1, port2} = new MessageChannel();
    this.jobs = new Map();       // number -> what waits for the picture
    this.last = 0;
    this.named = !!about.named;
    this.port = port1;
    this.alive = true;
    port1.onmessage = ({data: {ready, id, status, picture}}) => {
      if (ready) { clearTimeout(this.timer); return; }
      this.jobs.get(id)?.(status, picture);
      this.jobs.delete(id);
    };
    this.frame = h("iframe", {sandbox: about.named ? null : "allow-scripts", src: `api/map/frame?v=${encodeURIComponent(about.id)}-${++Tiles.count}`, class: "hidden", title: "Map pictures", "aria-hidden": "true", tabindex: -1});
    this.frame.addEventListener("load", () => this.frame.contentWindow.postMessage("pictures", "*", [port2]), {once: true});
    this.timer = setTimeout(() => { for (const job of this.jobs.values()) job(0, null); this.jobs.clear(); this.alive = false; }, FRAME_MS);
    document.body.append(this.frame);
  }
  get(url, then) {
    if (!this.alive) { setTimeout(() => then(0, null)); return 0; }
    this.jobs.set(++this.last, then);
    this.port.postMessage({id: this.last, url, named: this.named});
    return this.last;
  }
  drop(id) { if (this.jobs.delete(id)) this.port.postMessage({id}); }
  end() { clearTimeout(this.timer); this.port.close(); this.frame.remove(); }
}
Tiles.count = 0;

// Services answer with one plain color where they have no picture.
async function plain(picture) {
  const bitmap = await createImageBitmap(picture), paper = Object.assign(document.createElement("canvas"), {width: 8, height: 8}).getContext("2d");
  paper.drawImage(bitmap, 0, 0, 8, 8);
  bitmap.close();
  const seen = paper.getImageData(0, 0, 8, 8).data;
  return seen.every((v, i) => v === seen[i % 4]);
}

function address(template, {x, y, z}) {
  const size = TILE * (devicePixelRatio > 1 ? 2 : 1), wide = WORLD / 2 ** z, left = x * wide - WORLD / 2, top = WORLD / 2 - y * wide;
  const parts = {x, y, z, size, bbox: [left, top - wide, left + wide, top].map(v => v.toFixed(4)).join(",")};
  return template.replace(/\{(\w+)\}/g, (_, name) => parts[name]);
}

const results = new Map();        // tile -> "wait", "good", "none" (no picture of this area) or "bad"
let slow = 0;
function tell() {
  const all = [...results.values()], has = kind => all.includes(kind), {name} = context.view.map.satellite.source || {};
  clearTimeout(slow);
  const text = has("bad") ? has("good") ? "Some pictures did not come." : `No pictures come from ${name}. You may be offline, or the service is down or blocked. Your lamps still work.`
    : has("wait") ? "" : all.length && !has("good") ? `${name} has no picture of this area.` : "";
  if (has("wait") && !has("bad")) slow = setTimeout(() => write("Loading pictures…"), SLOW_MS);
  write(text, has("bad"));
}
function write(text, again) {
  if (note.dataset.text === text) return;
  note.dataset.text = text;
  note.replaceChildren(...text ? [h("span", null, text), again && h("button", {type: "button", class: "tonal", onclick: retry}, "Try again")].filter(Boolean) : []);
}
function retry() {
  if (!tiles.alive) { tiles.end(); tiles = new Tiles(context.view.map.satellite.source); }
  map.eachLayer(layer => layer.redraw?.());
}

function layers(about) {
  const Pictures = L.GridLayer.extend({
    createTile(at, ready) {
      const img = h("img", {alt: "", draggable: "false"}), {template} = this.options;
      const end = kind => { if (!results.has(img)) return; results.set(img, kind); ready(kind === "good" ? null : new Error(kind), img); tell(); };
      results.set(img, "wait");
      const area = this._tileCoordsToBounds(at), inside = !about.boxes || about.boxes.some(([w, s, e, n]) => area.intersects([[s, w], [n, e]]));
      if (!inside) setTimeout(() => end("none"));
      else img.job = tiles.get(address(template, at), async (status, picture) => {
        if (!picture) { end(status >= 400 && status < 500 && status !== 429 ? "none" : "bad"); return; }
        let none;
        try { none = !about.drawn && await plain(picture); } catch { end("bad"); return; }
        if (none || !results.has(img)) { end("none"); return; }
        img.onload = () => end("good");
        img.onerror = () => end("bad");
        img.src = URL.createObjectURL(picture);
      });
      setTimeout(tell);
      return img;
    },
  });
  return about.layers.map(([template, from, to], i) => new Pictures({template, minZoom: from, maxZoom: LEVELS, maxNativeZoom: to, noWrap: true, keepBuffer: 1, zIndex: i + 1})
    .on("tileunload", ({tile}) => { tiles?.drop(tile.job); results.delete(tile); if (tile.src) URL.revokeObjectURL(tile.src); setTimeout(tell); }));
}

// -- the map ---------------------------------------------------------------------------------------------------------------------

async function load() {
  if (loading) return;
  loading = true;
  failed = false;
  try {
    const style = h("link", {rel: "stylesheet", href: "leaflet.css"});
    await Promise.all([import("./leaflet.js"), new Promise((good, bad) => { style.onload = good; style.onerror = bad; document.head.prepend(style); })]);
    L = globalThis.L.noConflict();
  } catch { failed = true; }
  loading = false;
  context.render();
}

const spots = () => things.map(t => t.spot).filter(Boolean).map(s => [s.lat, s.lon]);
function overview(animate) {
  const all = spots(), {home} = context.view.map.satellite;
  if (all.length) map.fitBounds(all, {padding: [58, 56], maxZoom: HOUSE, animate});
  else if (home) map.setView([home.lat, home.lon], HOUSE, {animate});
  else map.setView(FAR_AWAY.spot, FAR_AWAY.zoom, {animate});
}

function open(about) {
  if (!map) {
    let from = null;
    map = L.map(box, {zoomControl: false, attributionControl: false, minZoom: 2, maxZoom: LEVELS, wheelPxPerZoomLevel: 120, maxBounds: [[-85, -180], [85, 180]]});
    map.createPane("things").style.zIndex = 450;
    map.on("movestart zoomstart", () => context.hold(true));
    map.on("zoomanim", e => stretch(e.zoom, e.center));
    map.on("zoom", () => stretch(map.getZoom()));
    map.on("moveend", () => context.hold(false, true));          // other words fit now
    map.on("click", e => { if (editing && !e.originalEvent.target.closest?.(".node")) drop(e.latlng); });
    // The end of a drag is not a tap on the lamp under the finger.
    box.addEventListener("pointerdown", e => { from = [e.clientX, e.clientY]; }, true);
    box.addEventListener("click", e => { if (e.detail && from && Math.hypot(e.clientX - from[0], e.clientY - from[1]) > STEP) e.stopPropagation(); }, true);
    overview(false);
  }
  const now = JSON.stringify(about);
  if (now === source) return;
  source = now;
  close();
  tiles = new Tiles(about);
  for (const layer of layers(about)) layer.addTo(map);
}
function close() {
  map?.eachLayer(layer => layer.remove());
  tiles?.end();
  tiles = null;
  results.clear();
}

// While the zoom changes, the drawing is stretched with the pictures. What must keep its size is shrunk by as much (style.css, --back).
function stretch(zoom, middle) {
  if (!drawn) return;
  const by = map.getZoomScale(zoom, drawn.zoom), at = middle ? map._latLngToNewLayerPoint(drawn.corner, zoom, middle) : map.latLngToLayerPoint(drawn.corner);
  drawn.scene.style.transform = `translate(${at.x}px, ${at.y}px) scale(${by})`;
  drawn.scene.style.setProperty("--back", 1 / by);
}

// Where things are in the drawing at the present zoom. null: there is no map yet.
export function ground(now, some, width) {
  context = now;
  things = some;
  if (!map) return null;
  const small = width < 700, lamp = small ? 11 : 16, bridge = small ? 15 : 24, at = {bridges: {}, lamps: {}, lamp, bridge, words: 112, width, height: 0};
  const first = editing && things.some(t => t.kind === "bridges" && !t.spot && !later.has(t.id));
  at.waiting = things.filter(t => !t.spot && !(first && t.kind === "lamps"));
  for (const t of things) if (t.spot) { const {x, y} = map.latLngToLayerPoint([t.spot.lat, t.spot.lon]); at[t.kind][t.id] = {x, y}; }
  const [a, b] = [[0, 0], [map.getSize().x, map.getSize().y]].map(p => map.containerPointToLayerPoint(p));
  at.taken = [[b.x - 60, a.y, b.x, a.y + 164], [a.x, b.y - 24, b.x, b.y]];          // by the buttons and the credit
  at.seen = [a.x + 6, a.y + 6, b.x - 6, b.y - 6];                // where words can be read
  return at;
}

// The map with the drawing on it. scene: null while there is no map.
export function frame(width, svg, scene) {
  const about = context.view.map.satellite.source, height = Math.round(Math.max(300, Math.min(innerHeight * (width < 700 ? .62 : .72), width)));
  if (!L && !failed) load();
  if (!box) {
    box = h("div", {class: "ground", k: "ground", role: "application", "aria-label": "Map. The arrow keys move it, plus and minus zoom."});
    note = h("div", {class: "ground-note", role: "status"});
  }
  box.style.height = `${height}px`;
  if (svg) {
    map.getPane("things").replaceChildren(svg);
    drawn = {scene, zoom: map.getZoom(), corner: map.layerPointToLatLng([0, 0])};
  }
  if (map) map.doubleClickZoom[editing ? "disable" : "enable"]();
  if (L) queueMicrotask(() => {                // now it is in the page and has its size
    if (!box.isConnected) return;
    const fresh = !map;
    open(about);
    map.invalidateSize({animate: false, pan: true});
    if (fresh) context.render();
  });
  const zoom = by => () => map?.setZoom(Math.round(map.getZoom()) + by);
  return h("div", {class: "ground-box"}, box, h("div", {class: "ground-tools"}, iconButton("add", "Zoom in", zoom(1)), iconButton("less", "Zoom out", zoom(-1)), iconButton("whole", "Show everything", () => map && overview())),
    failed ? h("div", {class: "ground-note"}, h("span", null, "The map did not load."), h("button", {type: "button", class: "tonal", k: "map-again", onclick: load}, "Try again")) : note,
    h("p", {class: "credit"}, about.terms ? h("a", {href: about.terms, target: "_blank", rel: "noopener"}, about.credit) : about.credit));
}

// -- placing -----------------------------------------------------------------------------------------------------------------------

const next = () => things.find(t => t.id === picked) || things.find(t => !t.spot && !later.has(t.id) && t.kind === "bridges") || things.find(t => !t.spot && !later.has(t.id));

// keep: closing the question keeps the new place, as a correction. Else the thing goes back.
async function save(id, ask, keep) {
  const spot = moved.get(id), bridge = things.find(t => t.id === id && t.kind === "bridges"), before = context.view.map.ground[id];
  if (ask && bridge && before && spot && !same(before, spot)) {
    let answer = null;
    const node = choose("Did you move the bridge itself, or only correct the map?", [[true, `I moved ${bridge.name}`, "What it measured before turns gray, because it no longer fits the new place."],
      [false, "I only corrected the map", "Its numbers stay as they are."]], undefined, value => { answer = value; });
    await new Promise(end => node.addEventListener("close", end));
    if (answer === null && keep) toast("Saved as a correction of the map.");
    else if (answer === null) { saving.delete(id); moved.delete(id); context.render(); return; }
    await send(id, spot, Boolean(answer));
  } else await send(id, spot, false);
}
async function send(id, spot, really) {
  saving.delete(id);
  if (!await context.act.call("map/spot", {thing: id, spot, moved: really}) && moved.get(id) === spot) moved.delete(id);
  context.render();
}
function put(id, spot, wait = 0) {
  if (unsaid === id) unsaid = null;
  const mine = spot && {lat: Math.min(85, Math.max(-85, spot.lat)), lon: Math.min(180, Math.max(-180, spot.lng ?? spot.lon))};
  moved.set(id, mine);
  clearTimeout(saving.get(id));
  saving.set(id, setTimeout(() => save(id, true), wait));
  context.render();
}

function drop(spot) {
  const one = next();
  if (!one) { toast("Tap a lamp or a bridge first, then its place."); return; }
  if (map.getZoom() < NEAR) { toast("Zoom in first, until you see your house."); return; }
  picked = null;
  later.delete(one.id);
  put(one.id, spot);
}

export function movableGround(thing) {
  return carry(thing, context.hold, next()?.id === thing.id, {
    toggle: () => { picked = picked === thing.id ? null : thing.id; later.delete(thing.id); context.render(); },
    drop: (by, middle) => {
      const area = box.getBoundingClientRect();
      if (middle.x < area.left || middle.x > area.right || middle.y < area.top || middle.y > area.bottom) return;       // let go beside the map: it stays where it was
      if (map.getZoom() < NEAR && !thing.spot) { toast("Zoom in first, until you see your house."); return; }
      picked = null;
      put(thing.id, map.containerPointToLatLng([middle.x - area.left, middle.y - area.top]));
    },
    step: (x, y, far) => {
      if (map.getZoom() < NEAR && !thing.spot) { toast("Zoom in first, until you see your house."); return; }
      const by = far ? FAR_STEP : STEP, at = thing.spot ? map.latLngToContainerPoint([thing.spot.lat, thing.spot.lon]) : map.getSize().divideBy(2);
      picked = thing.id;
      if (unsaid && unsaid !== thing.id) settle();
      put(thing.id, map.containerPointToLatLng(thing.spot ? [at.x + x * by, at.y + y * by] : at), SAVE_MS);
      if (thing.kind === "bridges" && context.view.map.ground[thing.id]) {
        clearTimeout(saving.get(thing.id));
        unsaid = thing.id;
      }
      say(`${thing.name} moved ${x ? x > 0 ? "right" : "left" : y > 0 ? "down" : "up"}.`);
    },
  });
}

export function groundBar(render) {
  const one = next(), bridges = things.filter(t => t.kind === "bridges"), first = one?.kind === "bridges" && !one.spot, group = first ? bridges : things.filter(t => t.kind === "lamps");
  const {home: start} = context.view.map.satellite, placed = group.filter(t => t.spot).length, left = things.filter(t => !t.spot).length;
  return h("div", {class: "card placing"}, h("h2", null, first ? things.some(t => t.kind === "lamps" && !t.spot) ? "Place your bridges first" : "Place your bridges" : left ? "Place your lamps" : "Correct the places"),
    h("p", {role: "status"}, one ? `Tap where ${one.name} is.${one.spot ? "" : ` ${placed} of ${group.length} placed.`}` : left ? `${left} left without a place. Tap one below, then its place.` : "Everything has its place. Drag to correct it."),
    !start && left > 0 && h("p", {class: "quiet"}, "Home Assistant doesn't say where your home is. Move the map there and zoom in."),
    start && h("p", {class: "quiet"}, "Where your home is comes from your Home Assistant settings."),
    h("div", {class: "links-row"}, one && !one.spot && h("button", {type: "button", class: "tonal", k: "later", onclick: () => { later.add(one.id); picked = null; render(); }}, "Skip"),
      one?.spot && h("button", {type: "button", class: "tonal", k: "take-off", onclick: () => { picked = null; put(one.id, null); }}, "Take it off the map"),
      h("button", {type: "button", class: "tonal", k: "placing-done", onclick: () => { done(); render(); }}, "Done")));
}

// -- what is above and below the map -----------------------------------------------------------------------------------------------

// Whether to start with placing: nothing has a place yet, and the user did not say that it can wait.
export function startPlacing(some) {
  if (!asked && !editing && !some.some(t => t.spot)) editing = true;
}

const own = {url: "", credit: ""};
export function sourceCard({view, act, render}) {
  const {source: now, choices, placed} = view.map.satellite;
  const turnOn = async (to, name) => {
    if (await act.call("map/source", {source: to, forget: false})) tidy = false;
    render();
  };
  const sees = (name, near, named) => near ? `The map pictures come from ${name}, a server in your own network.`
    : `The map pictures come from ${name}. That service learns your internet address and where your home is, because the map opens there.${named ? " It also learns the address at which you open Home Assistant: its rules ask for that." : ""}`;
  if (now && !tidy) {
    return card({class: "card photo-card"}, h("h2", null, now.drawn ? "Street map" : now.id === "own" ? "Map" : "Satellite map"), h("p", null, sees(now.name, now.near, now.named)),
      h("p", {class: "quiet"}, "The places of your lamps and bridges stay in the add-on. They are not in exports, support bundles or logs, but in Home Assistant's backups of this add-on."),
      h("div", {class: "links-row"}, h("button", {type: "button", class: "tonal", k: "source-other", onclick: () => { tidy = true; render(); }}, "Other map service"),
        h("button", {type: "button", class: "tonal", k: "source-off", onclick: () => off(act, render, placed)}, "Turn off")));
  }
  const pick = ({id, name, about, named}) => h("div", {class: "part"}, h("h3", null, name), h("p", null, about), h("p", {class: "quiet"}, sees(name, false, named)),
    h("button", {type: "button", class: "tonal", k: `source-${id}`, onclick: () => turnOn({preset: id})}, now?.id === id ? "Keep this one" : "Turn on"));
  const theirs = h("p", {class: "quiet"}), name = () => { let host = ""; try { host = new URL(own.url.trim()).hostname; } catch { /* not yet */ } theirs.textContent = sees(host || "that service", false, choices.some(c => c.hosts.includes(host))); };
  name();
  return card({class: "card photo-card"}, h("h2", null, "Satellite or street map"),
    h("p", null, now ? "Choose where the pictures come from." : "Put your lamps and bridges on a satellite picture or a street map that you can move and zoom. It needs a map service on the internet, so it is off until you choose one."),
    choices.map(pick),
    h("div", {class: "part"}, h("h3", null, "Another map service"), h("p", null, "Use one that you may use. Its own pages say so, and tell the address and the words to show."),
      h("label", {class: "field"}, "Address", h("input", {type: "text", maxlength: 600, k: "own-url", value: own.url, spellcheck: "false", autocomplete: "off", autocapitalize: "off",
        oninput: e => { own.url = e.target.value; name(); }})),
      h("p", {class: "quiet"}, "Either a tile address with {z}, {x} and {y}, or a WMS address with layers=. It has to begin with https. An address in your home network is only for a map server of your own."),
      h("label", {class: "field"}, "Whose pictures these are", h("input", {type: "text", maxlength: 200, k: "own-credit", value: own.credit, autocomplete: "off", oninput: e => { own.credit = e.target.value; }})),
      theirs,
      h("button", {type: "button", class: "tonal", k: "source-own", onclick: () => turnOn({url: own.url, credit: own.credit})}, "Turn on")),
    now && h("button", {type: "button", class: "tonal", k: "source-back", onclick: () => { tidy = false; render(); }}, "Cancel"));
}

function off(act, render, placed) {
  const end = async forget => {
    editing = false;
    if (await act.call("map/source", {source: null, forget})) {
      for (const timer of saving.values()) clearTimeout(timer);
      saving.clear();
      close();
      if (forget) moved.clear();
      map?.remove();
      map = box = drawn = null;
      source = "";
      asked = false;
    }
    render();
  };
  if (!placed) { end(true); return; }
  choose("Turn this map off?", [[false, "Keep the places", "They are there when you turn it on again."], [true, "Forget the places, too", `The add-on deletes where ${placed} lamps and bridges are.`]], undefined, end);
}
