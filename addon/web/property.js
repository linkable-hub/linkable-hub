// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The user's own picture of the property under the network map. It goes to the add-on and nowhere else: no map service, no request to the internet.
import {h, confirmFirst, icon, remember, remembered, say, toast} from "./util.js";
import {card} from "./parts.js";

const SIDE = 2400, MAX_BYTES = 4_000_000, MAX_FILE = 60_000_000, STEP = .01, FAR_STEP = .05, TAP_PX = 6, SAVE_MS = 500;
const KINDS = [[0, [0xff, 0xd8, 0xff]], [0, [0x89, 0x50, 0x4e, 0x47]], [8, [0x57, 0x45, 0x42, 0x50]]];      // JPEG, PNG, WebP

let kind = remembered("map-photo") || "yes", busy = false, img = null;
let editing = false, picked = null;       // what the next tap on the picture places
const moved = new Map();                  // lamp or bridge -> its new spot (null: taken off), until the add-on shows the same
const saving = new Map();                 // the same -> the timer that saves it

// Which map: "yes" is the user's picture, "satellite" a map service (satellite.js), "no" the diagram. That is remembered on this device.
export const nameOf = source => source?.drawn ? "Street map" : source?.id === "own" ? "Map" : source ? "Satellite" : "Satellite or street map";
export const onSatellite = () => kind === "satellite";
export function show(what) { kind = what; remember("map-photo", what); }
export const onPhoto = view => Boolean(view.map.picture) && (kind === "yes" || editing);
export const placing = view => editing && Boolean(view.map.picture);
const same = (a, b) => a && b ? Math.abs(a.x - b.x) < 1e-3 && Math.abs(a.y - b.y) < 1e-3 : !a && !b;
export function spotOf(id, saved) {
  if (moved.has(id) && same(moved.get(id), saved)) moved.delete(id);
  return moved.has(id) ? moved.get(id) : saved || null;
}
// Without a picture the user picks one first. Then the placing starts by itself (upload).
export function startPhoto({view, render}) {
  if (!view.map.picture) { document.querySelector("[data-k=photo-file]")?.click(); return; }
  editing = true;
  show("yes");
  render();
  scrollTo(0, 0);
}
export function leavePlacing() {          // Escape: first the lamp, then the placing
  const was = editing;
  if (picked) picked = null; else editing = false;
  return was;
}
export function forgetPlacing() { editing = false; picked = null; }

// The same element every time, so that it is loaded once and does not flicker when the page is drawn anew.
export function photo(about) {
  const src = `api/map/picture?v=${about.rev}`;
  if (img?.getAttribute("src") !== src) img = h("img", {src, alt: "The property from above", width: about.width, height: about.height, draggable: "false"});
  return img;
}

// -- the file ----------------------------------------------------------------------------------------------------------------

// A new JPEG of what is to be seen, turned the right way up and not larger than needed. What the file had beside the picture stays behind.
async function read(file) {
  const start = new Uint8Array(await file.slice(0, 16).arrayBuffer());
  if (!KINDS.some(([at, bytes]) => bytes.every((b, i) => start[at + i] === b))) throw new Error("Choose a PNG, JPEG or WebP picture.");
  if (file.size > MAX_FILE) throw new Error("This picture is too large. Choose one with less than 60 MB.");
  let bitmap;
  try { bitmap = await createImageBitmap(file); } catch { throw new Error("Your browser can't read this picture."); }
  try {
    for (const [side, quality] of [[SIDE, .85], [SIDE, .6], [SIDE / 2, .6]]) {
      const scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height)), canvas = document.createElement("canvas");
      [canvas.width, canvas.height] = [bitmap.width, bitmap.height].map(v => Math.max(1, Math.round(v * scale)));
      const paper = canvas.getContext("2d");
      paper.fillStyle = "white";           // a JPEG can't be transparent
      paper.fillRect(0, 0, canvas.width, canvas.height);
      paper.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(done => canvas.toBlob(done, "image/jpeg", quality));
      if (blob && blob.size <= MAX_BYTES) {
        return await new Promise((done, fail) => {
          const reader = new FileReader();
          reader.onload = () => done(reader.result.split(",")[1]);
          reader.onerror = () => fail(new Error("Your browser can't read this picture."));
          reader.readAsDataURL(blob);
        });
      }
    }
  } finally { bitmap.close(); }
  throw new Error("This picture is too large.");
}

async function upload({act, render, view}, file) {
  const first = !view.map.picture;
  busy = true;
  render();
  try {
    if (await act.call("map/picture", {picture: await read(file)})) {
      show("yes");
      editing = editing || first;
    }
  } catch (err) { toast(err.message); }
  busy = false;
  render();
}

// -- where things are ----------------------------------------------------------------------------------------------------------

const within = v => Math.min(1, Math.max(0, v));
function put({act, render}, id, spot, wait = 0) {
  const mine = spot && {x: within(spot.x), y: within(spot.y)};
  moved.set(id, mine);
  clearTimeout(saving.get(id));
  saving.set(id, setTimeout(async () => {
    saving.delete(id);
    if (!await act.call("map/place", {thing: id, place: mine}) && moved.get(id) === mine) moved.delete(id);      // the page said that it did not work: back to the old place
    render();
  }, wait));
  render();
}

// Places the lamp that was tapped before, and goes on with the next one that has no place yet.
function drop(context, things, spot) {
  const at = things.findIndex(t => t.id === picked), one = things[at];
  if (!one) { toast("Tap a lamp or a bridge first, then its place."); return; }
  picked = one.spot ? one.id : [...things.slice(at + 1), ...things.slice(0, at)].find(t => !t.spot)?.id || null;
  put(context, one.id, spot);
}

export function tapPhoto(context, things) {
  return e => {
    const box = e.currentTarget.getBoundingClientRect();
    drop(context, things, {x: (e.clientX - box.left) / box.width, y: (e.clientY - box.top) / box.height});
  };
}

// What makes a lamp or a bridge movable: a drag, a tap followed by a tap on the map, or the arrow keys.
// drop(by, middle): it was dragged so far in the drawing, and is now there in the window. step(x, y): an arrow key, as -1, 0 or 1. far: with Shift.
export function carry(thing, hold, picked, {toggle, drop, step}) {
  const stop = e => e.stopPropagation();             // the map below must not move with it
  return {
    tabindex: 0, role: "button", "aria-pressed": String(picked), onmousedown: stop, ontouchstart: stop,
    ontouchmove: e => e.preventDefault(),            // or the page scrolls instead
    onpointerdown: e => {
      if (e.button) return;
      const node = e.currentTarget, svg = node.ownerSVGElement, from = [e.clientX, e.clientY], scale = (svg.viewBox.baseVal?.width || svg.clientWidth) / svg.getBoundingClientRect().width;
      let by = null;
      const move = f => {
        if (f.pointerId !== e.pointerId) return;
        const d = [f.clientX - from[0], f.clientY - from[1]];
        if (!by && Math.hypot(...d) < TAP_PX) return;
        by = d.map(v => v * scale);
        node.style.translate = `${by[0]}px ${by[1]}px`;
      };
      const end = f => {
        if (f.pointerId !== e.pointerId) return;
        for (const [name, what] of [["pointermove", move], ["pointerup", end], ["pointercancel", end]]) node.removeEventListener(name, what);
        if (f.type === "pointerup" && !by) toggle();
        else if (f.type === "pointerup") {
          const dot = node.querySelector(".dot").getBoundingClientRect();
          drop(by, {x: dot.x + dot.width / 2, y: dot.y + dot.height / 2});
        }
        hold(false, true);
      };
      hold(true);
      try { node.setPointerCapture(e.pointerId); } catch { /* it is gone already */ }
      for (const [name, what] of [["pointermove", move], ["pointerup", end], ["pointercancel", end]]) node.addEventListener(name, what);
    },
    onkeydown: e => {
      const by = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[e.key];
      if (!by && !["Enter", " "].includes(e.key)) return;
      e.preventDefault();
      if (by) step(...by, e.shiftKey); else toggle();
    },
  };
}

// The same on the picture. at: where it is drawn. size: of the picture there.
export function movable(context, thing, at, size) {
  return carry(thing, context.hold, picked === thing.id, {
    toggle: () => { picked = picked === thing.id ? null : thing.id; context.render(); },
    drop: by => {
      const spot = {x: (at.x + by[0]) / size.width, y: (at.y + by[1]) / size.height};
      if (!thing.spot && spot.y > 1) return;                   // it was let go below the picture, and stays there
      picked = null;
      put(context, thing.id, spot);
    },
    step: (x, y, far) => {
      const by = far ? FAR_STEP : STEP, old = thing.spot, spot = old ? {x: within(old.x + x * by), y: within(old.y + y * by)} : {x: .5, y: .5};        // the first key brings it onto the picture
      picked = thing.id;
      put(context, thing.id, spot, SAVE_MS);
      say(`${thing.name}: ${Math.round(spot.x * 100)}% from the left, ${Math.round(spot.y * 100)}% from the top.`);
    },
  });
}

// -- what is above and below the map ---------------------------------------------------------------------------------------------

export function mapPicker({view, render}) {
  if (editing) return null;
  const now = kind === "yes" && !view.map.picture ? "no" : kind;
  const pick = (one, text) => h("button", {type: "button", class: "chip", k: `photo-${one}`, "aria-pressed": String(now === one), onclick: () => { show(one); render(); }}, text);
  return h("div", {class: "chips scroller", k: "map-kind", role: "group", "aria-label": "Kind of map"}, view.map.picture && pick("yes", "On my picture"), pick("no", "Diagram"), pick("satellite", nameOf(view.map.satellite.source)));
}

export function placingBar(context, things) {
  const one = things.find(t => t.id === picked), left = things.filter(t => !t.spot).length;
  return h("div", {class: "card placing"}, h("p", {role: "status"}, one ? `Tap where ${one.name} is.` : left ? `Drag each lamp and bridge to its place, or tap it and then its place. ${left} left.` : "Everything has its place. Drag to correct it."),
    h("div", {class: "links-row"}, one?.spot && h("button", {type: "button", class: "tonal", k: "take-off", onclick: () => { picked = null; put(context, one.id, null); }}, "Take it off the picture"),
      h("button", {type: "button", class: "tonal", k: "placing-done", onclick: () => { forgetPlacing(); context.render(); }}, "Done")));
}

export function photoCard(context) {
  const {view, act, render} = context, there = view.map.picture;
  const file = text => h("label", {class: "tonal file"}, busy ? "Reading…" : text, h("input", {type: "file", k: "photo-file", accept: "image/png,image/jpeg,image/webp", disabled: busy, "aria-label": text,
    onchange: e => { const [one] = e.target.files; e.target.value = ""; if (one) upload(context, one); }}));
  const remove = () => confirmFirst("Remove the picture?", ["The add-on deletes it, and forgets where the lamps and bridges are on it.", "The lamps notice nothing."], "Remove", async () => {
    forgetPlacing();
    for (const timer of saving.values()) clearTimeout(timer);
    saving.clear();
    moved.clear();
    img = null;
    await act.call("map/picture", {picture: null});
    render();
  });
  return card({class: "card photo-card"}, h("h2", null, "Picture of your property"),
    !there && h("p", null, "Use your own picture from above, such as a drone photo or a screenshot of a satellite map, and put your lamps and bridges on it."),
    h("p", {class: "quiet"}, "The picture stays in the add-on. Nothing is sent to the internet, and the place where a photo was taken is removed from it. It is not in exports or support bundles, but in Home Assistant's backups of this add-on."),
    h("div", {class: "links-row"}, file(there ? "Replace picture" : "Choose a picture"), there && h("button", {type: "button", class: "tonal", k: "photo-remove", disabled: busy, onclick: remove}, "Remove picture")));
}
