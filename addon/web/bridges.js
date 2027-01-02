// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
import {h, choose, icon} from "./util.js";
import {age, count} from "./text.js";
import {addLink, card, fold, rows, signalBars, topBar} from "./parts.js";
import {modeLine, offerCards} from "./offers.js";
import {foundBridges, removeBridge} from "./add.js";
import {configLinks} from "./config.js";
import {progressText, updateHref, updateLink} from "./update.js";

const ONLINE = b => b.online ? ["good", "Online"] : b.online === null ? ["none", "Not known yet"] : ["bad", "Offline"];

// One line: what is known and matters. The numbers are among the details.
function summary(b) {
  const sign = (label, rssi) => h("span", {class: "wave"}, label, " ", signalBars(rssi));
  const [kind, state] = ONLINE(b);
  return [b.online ? h("span", {class: "hidden"}, state) : h("span", {class: `status ${kind}`}, state), b.lamps > 0 && h("span", null, count(b.lamps, "light")),
    b.online !== false && Number.isFinite(b.wifi) && sign("Wi-Fi", b.wifi),
    b.online !== false && b.link && (b.link.up === false ? h("span", {class: "status bad"}, icon("warn"), "Link down") : b.link.up && b.link.rssi !== null && sign("Link", b.link.rssi))].filter(Boolean);
}
const dbm = value => Number.isFinite(value) ? `${Math.round(value)} dBm` : null;

// What the user can do something about. Everything else is in the line above it or a detail.
function todo(b, job) {
  const f = b.firmware, line = (key, text, href, end = icon("right"), sign = "warn") => h(href ? "a" : "p", {class: "todo", href: href || null, k: `todo-${b.id}-${key}`}, icon(sign), h("span", null, text), href && end);
  return [...(f?.waiting || []).filter(w => w.text).map((w, i) => line(`${w.kind}-${i}`, w.text, w.href)),
    job?.bridge === b.id ? line("install", job.active ? progressText(job) : "See how the install ended", updateHref(b), icon("right"), "refresh")
      : f?.state === "update" && line("update", f.newest ? `Firmware ${f.newest} is available` : "Newer firmware is available", updateHref(b), h("b", null, "Update"))].filter(Boolean);
}

export function bridgesPage(ctx) {
  const {view, now, act, render} = ctx, modes = b => view.offers?.find(o => o.bridge === b.id);
  const day = at => at ? new Date(at).toLocaleString("en-US", {dateStyle: "medium", timeStyle: "short"}) : null;
  const details = (b, id) => h("div", {class: "part", id},
    !b.bluetooth && rows([["Last report", age(b.reportAt, now)], b.firmware && ["Firmware", b.firmware.version], Number.isFinite(b.wifi) && ["Wi-Fi signal", dbm(b.wifi)], ["Firmware built on", day(b.built)], ["ESPHome version", b.esphome], ["Board", b.model]]),
    b.bluetooth && h("p", {class: "quiet"}, "Bluetooth of the Home Assistant computer"),
    b.link && rows([["Linked to", b.link.to], ["Link", b.link.up === null ? null : b.link.up ? "Connected" : "Not connected"], ["Link signal", dbm(b.link.rssi)], ["Other bridge heard", age(b.link.heardAt, now)],
      ["Messages", b.link.sent === null && b.link.received === null ? null : `${b.link.sent?.toLocaleString("en-US") ?? "?"} sent, ${b.link.received?.toLocaleString("en-US") ?? "?"} received`]]),
    b.link && !b.link.to && h("p", {class: "quiet"}, b.link.apart ? b.link.apart.sure ? `Linked to ${b.link.apart.names[0]}, which is not added here.`
      : `Perhaps linked to ${b.link.apart.names.join(" or ")}. Add ${b.link.apart.names.length === 1 ? "it" : "them"} before pairing.` : "Linked bridge not known"),
    modes(b) && modeLine(modes(b), ctx), updateLink(b), removeBridge(b, ctx));
  const one = b => {
    const about = fold(b.id, `Details of ${b.name}`, render), [kind] = ONLINE(b);
    return card({class: "card bridge"},
      h("div", {class: "head"}, h("span", {class: `dot ${kind}`, "aria-hidden": "true"}), h("div", {class: "about"}, h("h2", null, b.name), h("div", {class: "line quiet"}, summary(b))),
        about.button),
      todo(b, view.install),
      !b.actions && h("div", {class: "todo"}, icon("warn"), h("span", null, b.freeActions.length ? "Choose which actions are this bridge's." : "Its actions are not known yet."),
        b.freeActions.length > 0 && h("button", {type: "button", class: "plain", k: `a-${b.id}`, onclick: () => choose(`Actions of ${b.name}`,
          b.freeActions.map(a => [a, `esphome.${a}_…`]), null, actions => act.bridge({bridge: b.id, actions}))}, "Choose")),
      about.shown && details(b, about.id));
  };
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
