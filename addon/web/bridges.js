// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
import {h, icon} from "./util.js";
import {count} from "./text.js";
import {addLink, card, signalBars, topBar} from "./parts.js";
import {offerCards} from "./offers.js";
import {foundBridges} from "./add.js";
import {configLinks} from "./config.js";
import {setupLine} from "./setup.js";
import {progressText, updateHref} from "./update.js";

export const bridgeHref = b => `#/bridge/${encodeURIComponent(b.id)}`;
export const UNNAMED = "Its name in ESPHome is not known.";
const ONLINE = b => b.online ? ["good", "Online"] : b.online === null ? ["none", "Not known yet"] : ["bad", "Offline"];

// One line: what is known and matters. The numbers are on the bridge's page. own: for that page itself.
export function summary(b, own) {
  const sign = (label, rssi) => h("span", {class: "wave"}, label, " ", signalBars(rssi));
  const [kind, state] = ONLINE(b);
  return [b.online && !own ? h("span", {class: "hidden"}, state) : h("span", {class: `status ${kind}`}, state), !own && b.lamps > 0 && h("span", null, count(b.lamps, "light")),
    b.online !== false && Number.isFinite(b.wifi) && sign("Wi-Fi", b.wifi),
    b.online !== false && b.link && (b.link.up === false ? h("span", {class: "status bad"}, icon("warn"), "Link down") : b.link.up && b.link.rssi !== null && sign("Link", b.link.rssi))].filter(Boolean);
}

// What the user can do something about. Everything else is in the line above it or on the bridge's page.
export function todo(b, ctx, own) {
  const job = ctx.view.install;
  const f = b.firmware, line = (key, text, href, end = icon("right"), sign = "warn") => h(href ? "a" : "p", {class: "todo", href: href || null, k: `todo-${b.id}-${key}`}, icon(sign), h("span", null, text), href && end);
  return [setupLine(b, ctx),
    ...(f?.waiting || []).filter(w => w.text).map((w, i) => line(`${w.kind}-${i}`, w.text, w.href)),
    job?.bridge === b.id ? line("install", job.active ? progressText(job) : "See how the install ended", updateHref(b), icon("right"), "refresh")
      : f?.state === "update" && !own && line("update", f.newest ? `Firmware ${f.newest} is available` : "Newer firmware is available", updateHref(b), h("b", null, "Update")),
    !b.actions && !(b.freeActions.length && (own || ctx.view.setups?.[b.id])) && line("actions", b.sameName ? "Two bridges have this name in ESPHome." : b.freeActions.length ? UNNAMED : "Its actions are not known yet.", b.freeActions.length ? bridgeHref(b) : null)].filter(Boolean);
}

export function bridgesPage(ctx) {
  const {view} = ctx;
  const one = b => card({class: "card bridge"},
    h("div", {class: "head"}, h("span", {class: `dot ${ONLINE(b)[0]}`, "aria-hidden": "true"}),
      h("div", {class: "about"}, h("h2", null, h("a", {href: bridgeHref(b), k: `b-${b.id}`}, b.name)), h("div", {class: "line quiet"}, summary(b))), icon("right")),
    todo(b, ctx));
  const tile = (href, k, sign, text) => h("a", {class: "tile", href, k}, icon(sign), text);
  return {top: topBar("Bridges", {actions: addLink("#/add-bridge", "Add bridge")}), body: h("div", {class: "page wide"},
    offerCards(ctx),
    h("nav", {class: "tiles", "aria-label": "More about the bridges"}, view.map && view.bridges.length > 0 && tile("#/map", "map", "map", "Network map"), tile("#/networks", "networks", "key", "Networks"),
      tile("#/support", "support", "ask", "Get help")),
    foundBridges(ctx),
    view.bridges.length ? h("div", {class: "bridges"}, view.bridges.map(one)) : !view.found.length && h("p", {class: "empty"}, "No bridges in Home Assistant yet"),
    configLinks(ctx),
    h("p", {class: "quiet total"}, `LinkaBLE Hub ${view.version}`))};
}
