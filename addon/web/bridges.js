// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
import {h, choose, icon} from "./util.js";
import {age, signal} from "./text.js";
import {card, rows, topBar} from "./parts.js";
import {modeLine, offerCards} from "./offers.js";
import {backupLinks, foundBridges, removeButton} from "./startover.js";

const open = new Set();          // bridges whose details are shown, until the page is loaded again

const chip = (label, kind, ...value) => h("span", {class: `fact ${kind || ""}`}, h("small", null, label), h("span", null, value));
const bars = rssi => { const [text, lit, kind] = signal(rssi); return [kind, h("span", {class: "bars", "aria-hidden": "true"}, [1, 2, 3].map(i => h("i", {class: i <= lit ? "lit" : ""}))), h("span", {class: "hidden"}, `${text}, `), `${rssi} dBm`]; };
const strength = (label, rssi, more) => { const [kind, ...text] = bars(rssi); return chip(label, kind, more, ...text); };
const ONLINE = b => b.online ? ["good", "Online"] : b.online === null ? ["none", "Not known yet"] : ["bad", "Offline"];

function firmwareChip(b) {
  const f = b.firmware;
  if (!f?.version) return null;
  return chip("Firmware", "", h("span", {class: "cut"}, f.version));
}

// What the user can do something about. Everything else is a chip or a detail.
function todo(b) {
  const f = b.firmware, line = (key, text, href) => h(href ? "a" : "p", {class: "todo", href: href || null, k: `todo-${b.id}-${key}`}, icon("warn"), h("span", null, text), href && icon("right"));
  return [...(f?.waiting || []).filter(w => w.text).map((w, i) => line(`${w.kind}-${i}`, w.text, w.href)),
    f?.state === "update" && line("update", f.newest ? `Firmware ${f.newest} is available` : "Newer firmware is available", null)].filter(Boolean);
}

export function bridgesPage(ctx) {
  const {view, now, act, render} = ctx, modes = b => view.offers?.find(o => o.bridge === b.id);
  const day = at => at ? new Date(at).toLocaleString("en-US", {dateStyle: "medium", timeStyle: "short"}) : null;
  const details = b => h("div", {class: "part", id: `about-${b.id}`},
    !b.bluetooth && rows([["Last report", age(b.reportAt, now)], b.firmware && !b.firmware.version && ["Firmware", null], ["Firmware built on", day(b.built)], ["ESPHome version", b.esphome], ["Board", b.model]]),
    b.bluetooth && h("p", {class: "quiet"}, "The Bluetooth adapter of the computer that runs Home Assistant."),
    b.link && rows([["Linked to", b.link.to], ["Other bridge heard", age(b.link.heardAt, now)],
      ["Messages", b.link.sent === null && b.link.received === null ? null : `${b.link.sent?.toLocaleString("en-US") ?? "?"} sent, ${b.link.received?.toLocaleString("en-US") ?? "?"} received`]]),
    b.link && !b.link.to && h("p", {class: "quiet"}, b.link.apart ? b.link.apart.sure ? `Linked to ${b.link.apart.names[0]}, which is not added here. Add it too, so that a lamp of both is listed once.`
      : `Perhaps linked to ${b.link.apart.names.join(" or ")}, not added here. It cannot pair a lamp until you add ${b.link.apart.names.length === 1 ? "that one" : "them"}.` : "The bridge does not say which one. The add-on keeps their lamps apart."),
    modes(b) && modeLine(modes(b), ctx), removeButton(b, ctx));
  const one = b => {
    const shown = open.has(b.id), [kind, state] = ONLINE(b), last = b.online === false && age(b.reportAt, now);
    return card({class: "card bridge"},
      h("div", {class: "head"}, h("span", {class: `dot ${kind}`, "aria-hidden": "true"}), h("h2", null, b.name),
        h("span", {class: b.online ? "hidden" : `pill ${kind}`}, state),
        h("button", {type: "button", class: "icon-button", k: `more-${b.id}`, "aria-expanded": String(shown), "aria-controls": `about-${b.id}`, "aria-label": `Details of ${b.name}`,
          onclick: () => { if (!open.delete(b.id)) open.add(b.id); render(); }}, icon(shown ? "up" : "down"))),
      h("div", {class: "facts"}, last && chip("Last report", "", last), chip("Lights", "", String(b.lamps)),
        !b.bluetooth && (Number.isFinite(b.wifi) ? strength("Wi-Fi", b.wifi) : chip("Wi-Fi", "none", "Not known yet")),
        b.link && (b.link.up && b.link.rssi !== null ? strength("Link", b.link.rssi, b.link.to && h("span", {class: "cut"}, b.link.to))
          : chip("Link", b.link.up ? "good" : b.link.up === null ? "none" : "bad", b.link.up ? "Connected" : b.link.up === null ? "Not known yet" : "Not connected")),
        firmwareChip(b)),
      todo(b),
      !b.actions && h("div", {class: "todo"}, icon("warn"), h("span", null, "Can't ask lamps here: its actions are not known."),
        b.freeActions.length > 0 && h("button", {type: "button", class: "plain", k: `a-${b.id}`, onclick: () => choose(`Actions of ${b.name}`,
          b.freeActions.map(a => [a, `esphome.${a}_…`]), null, actions => act.bridge({bridge: b.id, actions}))}, "Choose")),
      shown && details(b));
  };
  const tile = (href, k, sign, text) => h("a", {class: "tile", href, k}, icon(sign), text);
  return {top: topBar("Bridges"), body: h("div", {class: "page wide"},
    offerCards(ctx),
    h("nav", {class: "tiles", "aria-label": "More about the bridges"}, view.map?.lamps.length > 0 && tile("#/map", "map", "map", "Network map"), tile("#/networks", "networks", "key", "Networks"),
      tile("#/support", "support", "ask", "Get help")),
    foundBridges(ctx),
    view.bridges.length ? h("div", {class: "bridges"}, view.bridges.map(one)) : !view.found.length && h("p", {class: "empty"}, "Home Assistant has no LinkaBLE Hub bridge yet."),
    backupLinks(),
    h("p", {class: "quiet total"}, `LinkaBLE Hub add-on ${view.version}`))};
}
