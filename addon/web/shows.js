// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Shows, and the order of the lamps.
import {h, icon, iconButton} from "./util.js";
import {age} from "./text.js";
import {badge, card, topBar} from "./parts.js";

export function showsPage({view, now, act}) {
  const top = topBar("Shows");
  const one = s => h("li", null, card({class: `card show ${s.playing ? "playing" : ""}`}, h("div", null, h("h2", null, s.name),
    s.text && h("p", null, s.text),
    s.flashes && h("p", {class: "caution"}, icon("warn"), "Fast flashing lights. Can trigger seizures in people with photosensitive epilepsy."),
    s.flashes === null && h("p", {class: "quiet"}, "Flashing: not known yet"),
    !s.usable && h("p", {class: "quiet"}, "Home Assistant says this script is not available."),
    h("p", {class: "quiet"}, s.playing ? `Playing, started ${age(s.startedAt, now) || "at an unknown time"}`
      : s.lastRun ? `Length not known yet. Last run took ${s.lastRun} s.` : "Length not known yet")),
  h("button", {type: "button", class: "tonal", k: `play-${s.id}`, "aria-label": `Play ${s.name}`, disabled: !s.usable, onclick: () => act.play(s.id)}, icon("play"), "Play")));
  const calls = view.shows.filter(s => s.key === "roll_call"), shows = view.shows.filter(s => s.key !== "roll_call");
  const body = h("div", {class: "page wide"},
    view.showsBy === "scripts" && h("p", {class: "quiet"}, "These are Home Assistant scripts. What happens to the lamps afterwards is up to the script."),
    view.showsBy === "bridge" && h("p", {class: "quiet"}, "The bridge plays these itself. The lamps keep the last picture; they do not go back to what they showed before."),
    view.shows.length ? h("ul", {class: "shows"}, shows.map(one)) : h("p", {class: "empty"}, "No shows found. The bridge has none, or the add-on's option show_script_prefix does not match your scripts."),
    h("h2", {class: "between"}, "Order of the lamps"),
    h("ul", {class: "shows"}, calls.map(one), h("li", null, h("a", {class: "card go", href: "#/order", k: "order"}, h("div", null, h("h2", null, "Lamp order"),
      h("p", null, view.orderSaved ? "Your own order" : "By name")), icon("right")))));
  const stop = view.canStop && h("div", {class: "stop"}, h("button", {type: "button", class: "big", k: "stop", onclick: act.stop}, icon("stop"), "Stop"));
  return {top, body, foot: stop};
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
