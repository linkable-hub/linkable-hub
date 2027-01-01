// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Shows, and the order of the lamps.
import {h, icon, iconButton} from "./util.js";
import {badge, card, topBar} from "./parts.js";

const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const long = s => s < 100 ? `${s} s` : `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ""}`;
const lengthText = l => l.untilStopped ? `Until you stop it, ${long(l.s)} at most` : l.by === "bridge" ? `About ${long(l.s)}` : `About ${long(l.s)} last time`;
const played = (s, now) => Math.max(0, ((s.pausedAt || now) - s.startedAt) / 1000);
function timeText(s, now) {
  const time = s.startedAt && clock(played(s, now)), of = s.length && !s.length.untilStopped ? ` of about ${clock(s.length.s)}` : "";
  return s.pausedAt ? `Paused at ${time}${of}` : time ? `Playing, ${time}${of}` : "Playing";
}

let running = [];        // what moves on the page between two drawings: [show, its line, its bar]
export function tickShows(now) {
  running = running.filter(([, line]) => line.isConnected);
  for (const [s, line, bar] of running) {
    line.textContent = timeText(s, now);
    if (bar) bar.value = Math.min(played(s, now), s.length.s);
  }
}

// Play and Stop share one place, and so do Pause and Resume: the second tap of a double tap must not undo the first. So a button does
// nothing in its first second, unless it was there when the page was opened.
const FRESH_MS = 1000;
let places = new Map(), list = null;      // a show -> its buttons, and since when each is there; the list on the page
function fresh(s, names) {
  const before = list?.isConnected ? places.get(s.id) : null, at = performance.now();
  const since = names.map((name, i) => !before ? -FRESH_MS : before.names.length === names.length && before.names[i] === name ? before.since[i] : at);
  places.set(s.id, {names, since});
  return name => performance.now() - since[names.indexOf(name)] < FRESH_MS;
}

export function showsPage({view, now, act, starting}) {
  const top = topBar("Shows");
  running = [];
  const several = view.shows.filter(s => s.playing || starting.has(s.id)).length > 1;
  const one = s => {
    const runs = s.playing || starting.has(s.id), line = h("p", {class: "quiet"}, s.playing ? timeText(s, now) : starting.has(s.id) ? "Starting…" : s.length && lengthText(s.length));
    const bar = s.playing && s.startedAt && s.length && !s.length.untilStopped && h("progress", {max: s.length.s, value: Math.min(played(s, now), s.length.s), "aria-label": `How far ${s.name} is`});
    if (s.playing) running.push([s, line, bar]);
    const names = !runs ? ["play"] : s.canPause ? [s.pausedAt ? "resume" : "pause", "stop"] : ["stop"], early = fresh(s, names);
    const button = (kind, name, text, does, props) => h("button", {type: "button", class: kind, k: `${name}-${s.id}`, "aria-label": props?.label || `${text} ${s.name}`,
      onclick: () => early(name) || does(), disabled: props?.disabled}, icon(name === "resume" ? "play" : name), text);
    return h("li", null, card({class: `card show ${runs ? "playing" : ""}`}, h("div", null, h("h2", null, s.name),
      s.text && h("p", null, s.text),
      !s.usable && !runs && h("p", {class: "quiet"}, "Home Assistant says this script is not available."),
      line.textContent && line, bar),
    runs ? h("span", {class: "run"},
      s.canPause && (s.pausedAt ? button("tonal", "resume", "Resume", () => act.resume(s.id)) : button("tonal", "pause", "Pause", () => act.pause(s.id))),
      several ? button("tonal end", "stop", "Stop all", act.stop, {label: `Stop ${s.name} and all other shows`}) : button("tonal end", "stop", "Stop", act.stop))
      : button("tonal", "play", "Play", () => act.play(s.id), {disabled: !s.usable})));
  };
  const calls = view.shows.filter(s => s.key === "roll_call"), shows = view.shows.filter(s => s.key !== "roll_call");
  // A bridge that does not tell what it plays: then this is the only way to end a show that was started somewhere else.
  const unseen = view.canStop && view.showsMissed && !view.shows.some(s => s.playing || starting.has(s.id));
  const rows = view.shows.length > 0 && h("ul", {class: "shows"}, shows.map(one)), last = calls.map(one);
  list = rows;
  const body = h("div", {class: "page wide"},
    view.showsBy === "scripts" && h("p", {class: "quiet"}, "These are Home Assistant scripts. What happens to the lamps afterwards is up to the script."),
    view.showsBy === "bridge" && h("p", {class: "quiet"}, "The bridge plays these itself. Afterwards the lamps keep the last picture, unless a show says otherwise."),
    rows ||  h("p", {class: "empty"}, "No shows found. The bridge has none, or the add-on's option show_script_prefix does not match your scripts."),
    unseen && h("div", {class: "unseen"}, h("p", {class: "quiet"}, "A show that was started somewhere else, for example with a wall switch, may not appear here."),
      h("button", {type: "button", class: "outlined", k: "stop", onclick: act.stop}, icon("stop"), "Stop")),
    h("h2", {class: "between"}, "Order of the lamps"),
    h("ul", {class: "shows"}, last, h("li", null, h("a", {class: "card go", href: "#/order", k: "order"}, h("div", null, h("h2", null, "Lamp order"),
      h("p", null, view.orderSaved ? "Your own order" : "By name")), icon("right")))));
  return {top, body};
}

let dropDrag = null;     // ends a drag when the page is left in the middle of it
export const leaveOrder = () => dropDrag?.();

export function orderPage({view, act, hold, render}) {
  const lamps = view.order.map(id => view.lamps.find(l => l.id === id)).filter(Boolean);
  const save = order => { view.order = order; view.orderSaved = order.length > 0; render(); act.order(order); };
  const move = (from, to) => { const order = lamps.map(l => l.id); order.splice(to, 0, ...order.splice(from, 1)); save(order); };

  function drag(event, row) {
    if (event.button) return;
    event.preventDefault();
    hold(true);
    const box = row.parentElement, handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId);
    row.classList.add("dragged");
    let last = event.clientY;
    const place = () => {
      const others = [...box.children].filter(r => r !== row);
      const next = others.find(r => { const b = r.getBoundingClientRect(); return last < b.top + b.height / 2; });
      if ((next || null) !== row.nextElementSibling) {
        box.insertBefore(row, next || null);
        if (!handle.hasPointerCapture(event.pointerId)) handle.setPointerCapture(event.pointerId);
      }
    };
    // Near the edge of the window the list scrolls along.
    const roll = setInterval(() => {
      const step = last < 120 ? -12 : last > innerHeight - 120 ? 12 : 0;
      if (step) { scrollBy(0, step); place(); }
    }, 30);
    const moved = e => { last = e.clientY; place(); };
    const stop = () => {
      dropDrag = null;
      clearInterval(roll);
      handle.removeEventListener("pointermove", moved);
      handle.removeEventListener("pointerup", end);
      handle.removeEventListener("pointercancel", end);
    };
    const end = e => {
      stop();
      hold(false);
      const order = [...box.children].map(r => r.dataset.id);
      if (e.type === "pointerup" && order.join() !== view.order.join()) save(order); else render();
    };
    dropDrag = stop;
    handle.addEventListener("pointermove", moved);
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
  }

  return {top: topBar("Lamp order", {back: "#/shows"}), body: h("div", {class: "page"},
    card({class: "card note"}, icon("warn"), h("p", null, h("b", null, "The bridge does not use this order yet."),
      " It is saved in the add-on only. Shows and the roll call run in the order that is built into the bridge.")),
    h("p", {class: "quiet"}, "Drag a lamp by its handle, or use the arrows."),
    h("ol", {class: "order"}, lamps.map((l, i) => {
      const row = h("li", {class: "card", "data-id": l.id},
        h("span", {class: "handle", onpointerdown: e => drag(e, row), title: "Drag"}, icon("drag")),
        h("span", {class: "place"}, String(i + 1)), badge(l, "normal"), h("span", {class: "name"}, l.name),
        iconButton("up", `Move ${l.name} up`, () => move(i, i - 1), {"aria-disabled": i ? null : "true", k: `up-${l.id}`, ...(i ? {} : {onclick: null})}),
        iconButton("down", `Move ${l.name} down`, () => move(i, i + 1), {k: `down-${l.id}`, ...(i < lamps.length - 1 ? {} : {onclick: null, "aria-disabled": "true"})}));
      return row;
    })),
    view.orderSaved && h("button", {type: "button", class: "outlined", k: "reset", onclick: () => act.order([])}, "Back to the order by name"))};
}
