// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The list of single lamps: cards in three sizes and a table, search, filters, and choosing several. Groups have a page of their own.
import {h, icon, iconButton, choose, natural, remember, remembered} from "./util.js";
import {age, count} from "./text.js";
import {badge, reach, signalChip, stateText, statusMark, toggle, topBar} from "./parts.js";
import {pickArea} from "./areas.js";
import {sameNote} from "./same.js";

const HOUR = 3600000;
const VIEWS = [["roomy", "Roomy", "roomy"], ["normal", "Normal", "normal"], ["compact", "Compact", "compact"], ["table", "Table", "table"]];
const low = v => v ?? -Infinity;
const SORTS = {
  name: ["Name", (a, b) => natural(a.name, b.name)],
  number: ["Number", (a, b) => (a.number ?? 999) - (b.number ?? 999)],
  area: ["Area", (a, b) => (a.area ? 0 : 1) - (b.area ? 0 : 1) || natural(a.area || "", b.area || "")],
  state: ["State", (a, b) => rank(b) - rank(a) || low(b.shown?.brightness) - low(a.shown?.brightness) || 0],
  signal: ["Signal", (a, b) => (low(b.rssi) > low(a.rssi)) - (low(b.rssi) < low(a.rssi))],
  heard: ["Last heard", (a, b) => (b.heardAt || 0) - (a.heardAt || 0)],
};
const rank = lamp => !lamp.shown ? 0 : lamp.shown.on ? 2 : 1;
const FILTERS = {
  on: ["On", l => l.shown?.on === true],
  off: ["Off", l => l.shown?.on === false],
  unknown: ["State not known", l => !l.shown],
  silent: ["Not heard for an hour", (l, now) => !l.heardAt || now - l.heardAt > HOUR],
};

export const list = {
  query: "", searching: false, area: null, filter: null, picking: false, picked: new Set(),
  sort: remembered("sort") in SORTS ? remembered("sort") : "name", back: false,
};
// On a phone the table would only scroll sideways.
const views = () => VIEWS.filter(v => v[0] !== "table" || innerWidth >= 700);
const viewNow = () => {
  const saved = remembered("view");
  return views().some(v => v[0] === saved) ? saved : wide() ? "table" : "normal";
};
export const wide = () => innerWidth >= 840;

// What nobody told of any lamp is not repeated on every row: its column, filter and sorting are left out, and one line says why.
const known = lights => ({signal: lights.some(l => l.rssi !== null), heard: lights.some(l => l.heardAt)});

function chosen(lights, sort, now) {
  const words = list.query.trim().toLowerCase();
  const lamps = lights.filter(l =>
    (!words || [l.name, l.area, l.number && String(l.number)].some(t => t && t.toLowerCase().includes(words)))
    && (list.area === null || (l.area || "") === list.area)
    && (!list.filter || FILTERS[list.filter][1](l, now)));
  const sign = list.back ? -1 : 1;
  return lamps.sort((a, b) => sign * SORTS[sort][1](a, b) || natural(a.name, b.name));
}

function stopPicking() {
  list.picking = false;
  list.picked.clear();
}

function notes(view, lights, silent, unheard, has, act) {
  const asked = lights.filter(l => silent.includes(l) || l.heardAt).length;
  return [silent.length > 1 && h("div", {class: "tell"}, h("p", null, `${silent.length} of ${count(asked, "lamp")} didn't answer the last question.`),
    h("button", {type: "button", class: "plain", k: "again", onclick: () => act.ask(silent.map(l => l.id))}, "Ask again")),
  unheard.length > 1 && h("p", {class: "tell"}, `${unheard.length} lamps were asked, but no bridge says that it listened for the answer. The documentation says how to turn that on (query_listen).`),
  sameNote(view),
  !has.signal && lights.length > 0 && h("p", {class: "tell quiet"}, view.reports
    ? "No signal is known right now. It shows up when a bridge next hears a lamp."
    : "No signal is known yet. The bridges need newer firmware to report it.")];
}

export function lampsPage({view, now, render, act, go}) {
  const lights = view.lamps.filter(l => l.kind !== "group"), has = known(lights);
  for (const id of list.picked) if (!lights.some(l => l.id === id)) list.picked.delete(id);
  const sorts = Object.entries(SORTS).filter(([id]) => !(id in has) || has[id]).map(([id, s]) => [id, s[0]]);
  const sort = sorts.some(s => s[0] === list.sort) ? list.sort : "name";
  const filters = Object.entries(FILTERS).filter(([id]) => id !== "silent" || has.heard).map(([id, f]) => [id, f[0]]);
  if (list.filter && !filters.some(f => f[0] === list.filter)) list.filter = null;
  if (!(list.area === "" ? view.areas.length : view.areas.includes(list.area))) list.area = null;      // the area is gone, and with it the button
  const lamps = chosen(lights, sort, now), style = viewNow();
  const silent = lights.filter(l => l.reach === "ok" && l.status === "no_answer" && !l.effect);
  const unheard = lights.filter(l => l.reach === "ok" && l.status === "unheard" && !l.effect);
  const show = {style, sort, has, now, act, render, calm: [silent, unheard].filter(some => some.length > 1).map(some => some[0].status), areas: view.areas.length > 0};
  const set = change => { Object.assign(list, change); render(); };
  const sortBy = v => { remember("sort", v); set({sort: v, back: false}); };
  const chip = (text, on, onclick, more) => h("button", {type: "button", class: "chip", k: `c-${more || text}`,
    "aria-pressed": more ? null : String(on), "aria-haspopup": more ? "dialog" : null, onclick},
  text, more && icon("down"));

  const top = list.picking
    ? topBar(`${list.picked.size} selected`, {k: "picked", actions: [
      h("button", {type: "button", class: "plain", k: "all", onclick: () => {
        const all = lamps.every(l => list.picked.has(l.id));
        lamps.forEach(l => all ? list.picked.delete(l.id) : list.picked.add(l.id));
        render();
      }}, lamps.every(l => list.picked.has(l.id)) && lamps.length ? "Select none" : "Select all"),
      iconButton("close", "Stop selecting", () => { stopPicking(); render(); })]})
    : topBar("Lights", {actions: [
      toggle("View", views(), style, v => { remember("view", v); render(); }, {icons: true, words: wide()}),
      iconButton("search", "Search", () => {
        set({searching: !list.searching, query: ""});
        document.querySelector("[data-k=search]")?.focus();
      }, {"aria-expanded": String(list.searching)}),
      iconButton("select", "Select lamps", () => set({picking: true}))]});

  const search = list.searching && h("div", {class: "search"}, icon("search"),
    h("input", {type: "search", k: "search", placeholder: "Name, area or number", "aria-label": "Search lamps", value: list.query,
      oninput: e => { list.query = e.target.value; if (!e.isComposing) render(); }}));

  const areas = [[null, "All"], ...view.areas.map(a => [a, a]), ["", "No area"]];
  const inline = (label, options, current, done) => h("div", {class: "filter"}, h("span", {class: "quiet", "aria-hidden": "true"}, label), toggle(label, options, current, done));
  const chips = wide()
    ? h("div", {class: "filters"}, inline("State", [[null, "All"], ...filters], list.filter, v => set({filter: v})),
      show.areas && inline("Area", areas, list.area, v => set({area: v})),
      style !== "table" && inline("Sort", sorts, sort, sortBy))
    : h("div", {class: "chips scroller", k: "chips", role: "group", "aria-label": "Sort and filter"},
      chip(`Sort: ${SORTS[sort][0]}`, false, () => choose("Sort by", sorts, sort, sortBy), "sort"),
      show.areas && chip(list.area === null ? "Area" : list.area || "No area", list.area !== null, () => choose("Area",
        [[null, "All areas"], ...areas.slice(1)], list.area, v => set({area: v})), "area"),
      filters.map(([id, text]) => chip(text, list.filter === id, () => set({filter: list.filter === id ? null : id}))));

  const body = !lights.length ? h("p", {class: "empty"}, "Home Assistant has no light of a LinkaBLE Hub bridge yet.")
    : [notes(view, lights, silent, unheard, has, act), !lamps.length ? h("p", {class: "empty"}, "No lamp matches.")
      : style === "table" ? table(lamps, show)
      : h("ul", {class: `cards ${style}`}, lamps.map(l => cardOf(l, show)))];

  const ids = [...list.picked], none = !ids.length;
  const tool = (sign, text, onclick) => h("button", {type: "button", k: `t-${text}`, disabled: none, onclick}, icon(sign), text);
  const bar = list.picking && h("div", {class: "nav tools", role: "toolbar", "aria-label": "Selected lamps"},
    tool("power", "On", () => act.light(ids, {on: true})),
    tool("close", "Off", () => act.light(ids, {on: false})),
    tool("drop", "Color", () => go("#/several")),
    tool("area", "Area", () => pickArea({view, act}, lights.filter(l => list.picked.has(l.id)))),
    tool("refresh", "Ask", () => act.ask(ids)),
    tool("eye", "Identify", () => act.identify(ids)));
  return {top: [top, search, chips], body, bar, wide: style === "table"};
}

export const onOff = (lamp, act, small) => h("span", {class: `on-off ${small ? "small" : ""}`},
  h("button", {type: "button", class: "tonal", k: `on-${lamp.id}`, "aria-label": `${lamp.name}: On`, disabled: lamp.reach !== "ok",
    onclick: () => act.light([lamp.id], {on: true})}, "On"),
  h("button", {type: "button", class: "tonal", k: `off-${lamp.id}`, "aria-label": `${lamp.name}: Off`, disabled: lamp.reach !== "ok",
    onclick: () => act.light([lamp.id], {on: false})}, "Off"));

const pick = (lamp, render) => h("input", {type: "checkbox", k: `p-${lamp.id}`, "aria-label": `Select ${lamp.name}`,
  checked: list.picked.has(lamp.id), onchange: e => {
    if (e.target.checked) list.picked.add(lamp.id); else list.picked.delete(lamp.id);
    list.picking = list.picked.size > 0 || list.picking;
    render();
  }});

export const link = lamp => h("a", {href: `#/lamp/${encodeURIComponent(lamp.id)}`, k: `l-${lamp.id}`, title: lamp.name}, lamp.name);

function cardOf(lamp, {style, now, act, render, areas, calm}) {
  const name = h("span", {class: "name"}, list.picking ? lamp.name : link(lamp));
  const state = h("span", {class: "line"}, h("b", null, stateText(lamp)), statusMark(lamp, calm), style === "compact" && lamp.rssi !== null && signalChip(lamp.rssi, {short: true}));
  const heard = reach(lamp, now), sign = heard.length > 0 && h("span", {class: "line quiet"}, heard);
  const area = areas && h("span", {class: "quiet cut"}, lamp.area || "No area");
  const about = style === "compact" ? [name, state] : [name, area, state, sign,
    style === "roomy" && h("span", {class: "quiet cut"}, lamp.about.typeText && `${lamp.about.typeText} · `, lamp.bridge)];
  return h("li", null, h(list.picking ? "label" : "div", {class: `card lamp ${list.picked.has(lamp.id) ? "picked" : ""}`},
    list.picking && pick(lamp, render), badge(lamp, style), h("span", {class: "about"}, about),
    !list.picking && onOff(lamp, act, style === "compact")));
}

function table(lamps, {sort, has, now, act, render, calm}) {
  const head = (id, k) => h("th", {scope: "col", class: k || "", "aria-sort": sort === id ? (list.back ? "descending" : "ascending") : null},
    h("button", {type: "button", k: `s-${id}`, onclick: () => {
      list.back = sort === id ? !list.back : false;
      list.sort = id;
      remember("sort", id);
      render();
    }}, SORTS[id][0], sort === id && icon(list.back ? "down" : "up")));
  const cell = (value, not) => h("td", {class: "quiet"}, value || h("span", {title: not}, h("span", {"aria-hidden": "true"}, "–"), h("span", {class: "hidden"}, not)));
  return h("div", {class: "table-box scroller", k: "table", tabindex: 0, role: "region", "aria-label": "Table of lamps"}, h("table", null,
    h("thead", null, h("tr", null, h("th", {class: "check"}, h("span", {class: "hidden"}, "Select")), head("number", "number"), head("name", "stick"),
      head("state"), h("th", null, h("span", {class: "hidden"}, "On and off")), has.signal && head("signal"), has.heard && head("heard"), head("area"))),
    h("tbody", null, lamps.map(l => h("tr", {class: list.picked.has(l.id) ? "picked" : ""},
      h("td", {class: "check"}, pick(l, render)), h("td", null, badge(l, "normal")), h("th", {scope: "row", class: "stick"}, link(l)),
      h("td", null, h("span", {class: "line"}, h("b", null, stateText(l)), statusMark(l, calm))),
      h("td", null, onOff(l, act, true)), has.signal && cell(l.rssi !== null && signalChip(l.rssi), "Signal not known"),
      has.heard && cell(age(l.heardAt, now), "Not heard yet"), cell(l.area, "No area"))))),
  h("p", {class: "quiet total"}, count(lamps.length, "light")));
}
