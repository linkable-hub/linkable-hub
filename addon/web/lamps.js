// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The list of single lamps: cards in three sizes and a table, search, filters, and choosing several. Groups have a page of their own.
import {h, icon, iconButton, choose, natural, remember, remembered} from "./util.js";
import {count} from "./text.js";
import {addLink, badge, differs, power, stateText, switched, toggle, topBar} from "./parts.js";
import {pickArea} from "./areas.js";
import {sameNote} from "./same.js";

const VIEWS = [["roomy", "Roomy", "roomy"], ["normal", "Normal", "normal"], ["compact", "Compact", "compact"], ["table", "Table", "table"]];
const low = v => v ?? -Infinity;
const SORTS = {
  name: ["Name", (a, b) => natural(a.name, b.name)],
  number: ["Number", (a, b) => (a.number ?? 999) - (b.number ?? 999)],
  area: ["Area", (a, b) => (a.area ? 0 : 1) - (b.area ? 0 : 1) || natural(a.area || "", b.area || "")],
  state: ["State", (a, b) => rank(b) - rank(a) || low(b.shown?.brightness) - low(a.shown?.brightness) || 0],
};
const rank = lamp => !lamp.shown ? 0 : lamp.shown.on ? 2 : 1;
const FILTERS = {
  on: ["On", l => l.shown?.on === true],
  off: ["Off", l => l.shown?.on === false],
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

function chosen(lights, sort) {
  const words = list.query.trim().toLowerCase();
  const lamps = lights.filter(l =>
    (!words || [l.name, l.area, l.number && String(l.number)].some(t => t && t.toLowerCase().includes(words)))
    && (list.area === null || (l.area || "") === list.area)
    && (!list.filter || FILTERS[list.filter][1](l)));
  const sign = list.back ? -1 : 1;
  return lamps.sort((a, b) => sign * SORTS[sort][1](a, b) || natural(a.name, b.name));
}

function stopPicking() {
  list.picking = false;
  list.picked.clear();
}

export function lampsPage({view, render, act, go}) {
  const lights = view.lamps.filter(l => l.kind !== "group");
  for (const id of list.picked) if (!lights.some(l => l.id === id)) list.picked.delete(id);
  const sorts = Object.entries(SORTS).map(([id, s]) => [id, s[0]]);
  const sort = sorts.some(s => s[0] === list.sort) ? list.sort : "name";
  const filters = Object.entries(FILTERS).map(([id, f]) => [id, f[0]]);
  if (list.filter && !filters.some(f => f[0] === list.filter)) list.filter = null;
  if (!(list.area === "" ? view.areas.length : view.areas.includes(list.area))) list.area = null;      // the area is gone, and with it the button
  const lamps = chosen(lights, sort), style = viewNow();
  const show = {style, sort, act, render, areas: view.areas.length > 0};
  const set = change => { Object.assign(list, change); render(); };
  const setView = v => { remember("view", v); render(); };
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
      wide() ? toggle("View", views(), style, setView, {icons: true})
        : iconButton(style, `View: ${VIEWS.find(v => v[0] === style)[1]}`, () => choose("View", views().map(v => v.slice(0, 2)), style, setView), {"aria-haspopup": "dialog", k: "view"}),
      iconButton("search", "Search", () => {
        set({searching: !list.searching, query: ""});
        document.querySelector("[data-k=search]")?.focus();
      }, {"aria-expanded": String(list.searching)}),
      iconButton("select", "Select lamps", () => set({picking: true})),
      addLink("#/add-light", "Add light")]});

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

  const body = !lights.length ? h("p", {class: "empty"}, "No lights yet")
    : [sameNote(view), !lamps.length ? h("p", {class: "empty"}, "No match")
      : style === "table" ? table(lamps, show)
      : h("ul", {class: `cards ${style}`}, lamps.map(l => cardOf(l, show)))];

  const ids = [...list.picked], none = !ids.length;
  const tool = (sign, text, onclick) => h("button", {type: "button", k: `t-${text}`, disabled: none, onclick}, icon(sign), text);
  const bar = list.picking && h("div", {class: "nav tools", role: "toolbar", "aria-label": "Selected lamps"},
    tool("power", "On", () => act.light(ids, {on: true})),
    tool("close", "Off", () => act.light(ids, {on: false})),
    tool("drop", "Color", () => go("#/several")),
    tool("area", "Area", () => pickArea({view, act}, lights.filter(l => list.picked.has(l.id)))),
    tool("eye", "Identify", () => act.identify(ids)));
  return {top: [top, search, chips], body, bar, wide: style === "table"};
}

export const onOff = (lamp, act) => power(switched(lamp), change => act.light([lamp.id], change), {name: lamp.name, k: lamp.id, off: lamp.reach !== "ok"});

const pick = (lamp, render) => h("input", {type: "checkbox", k: `p-${lamp.id}`, "aria-label": `Select ${lamp.name}`,
  checked: list.picked.has(lamp.id), onchange: e => {
    if (e.target.checked) list.picked.add(lamp.id); else list.picked.delete(lamp.id);
    list.picking = list.picked.size > 0 || list.picking;
    render();
  }});

export const link = lamp => h("a", {href: `#/lamp/${encodeURIComponent(lamp.id)}`, k: `l-${lamp.id}`, title: lamp.name}, lamp.name);

// What a list says about a lamp: its state, and a warning only if something is wrong. The rest is on the lamp's own page.
const stateLine = (lamp, more) => h("span", {class: "line"}, lamp.reach === "ok" ? h("b", null, stateText(lamp)) : h("span", {class: "status bad"}, icon("warn"), stateText(lamp)), differs(lamp), more);

function cardOf(lamp, {style, act, render, areas}) {
  const name = h("span", {class: "name"}, list.picking ? lamp.name : link(lamp));
  const where = style !== "compact" && areas && lamp.area && h("span", {class: "quiet cut"}, lamp.area), about = [name, stateLine(lamp, where)];
  return h("li", null, h(list.picking ? "label" : "div", {class: `card lamp ${list.picked.has(lamp.id) ? "picked" : ""}`},
    list.picking && pick(lamp, render), badge(lamp, style, true), h("span", {class: "about"}, about),
    !list.picking && onOff(lamp, act)));
}

function table(lamps, {sort, act, render}) {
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
      head("state"), h("th", null, h("span", {class: "hidden"}, "On and off")), head("area"))),
    h("tbody", null, lamps.map(l => h("tr", {class: list.picked.has(l.id) ? "picked" : ""},
      h("td", {class: "check"}, pick(l, render)), h("td", null, badge(l, "normal")), h("th", {scope: "row", class: "stick"}, link(l)),
      h("td", null, stateLine(l)),
      h("td", null, onOff(l, act)), cell(l.area, "No area"))))),
  h("p", {class: "quiet total"}, count(lamps.length, "light")));
}
