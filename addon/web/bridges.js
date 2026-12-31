// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
import {h, choose, icon} from "./util.js";
import {age, count} from "./text.js";
import {card, rows, signalChip, topBar} from "./parts.js";
import {modeLine, offerCards} from "./offers.js";
import {supportLink} from "./support.js";

export function bridgesPage(ctx) {
  const {view, now, act} = ctx, modes = b => view.offers?.find(o => o.bridge === b.id);
  const day = at => at ? new Date(at).toLocaleString("en-US", {dateStyle: "medium", timeStyle: "short"}) : null;
  const one = b => card({class: "card bridge"},
    h("div", {class: "head"}, h("div", null, h("h2", null, b.name), h("p", null, count(b.lamps, "light"))),
      h("span", {class: `pill ${b.online ? "good" : b.online === null ? "none" : "bad"}`}, b.online ? "Online" : b.online === null ? "Not known yet" : "Offline")),
    !b.bluetooth && rows([["Last report", age(b.reportAt, now)], ["Wi-Fi signal", b.wifi === null ? null : `${b.wifi} dBm`], ["ESPHome version", b.esphome],
      ["Bridge firmware version", null], ["Firmware built on", day(b.built)], ["Board", b.model]]),
    b.link ? h("div", {class: "part"}, h("h3", null, b.link.to ? `Link to ${b.link.to}` : "Link to another bridge"),
      !b.link.to && h("p", {class: "quiet"}, "The bridge does not say which one. The add-on keeps their lamps apart."),
      h("p", {class: "line"}, h("span", {class: `pill ${b.link.up ? "good" : b.link.up === null ? "none" : "bad"}`},
        b.link.up ? "Connected" : b.link.up === null ? "Not known yet" : "Not connected"), signalChip(b.link.rssi), b.link.rssi !== null && `${b.link.rssi} dBm`),
      rows([["Other bridge heard", age(b.link.heardAt, now)], ["Messages sent", b.link.sent?.toLocaleString("en-US")],
        ["Messages received", b.link.received?.toLocaleString("en-US")]]))
      : h("p", {class: "quiet"}, b.bluetooth ? "The Bluetooth adapter of the computer that runs Home Assistant." : "This bridge has no link to another bridge."),
    modes(b) && modeLine(modes(b), ctx),
    !b.actions && h("div", {class: "part"}, h("p", null, "The add-on does not know which of Home Assistant's actions belong to this bridge, so it cannot ask lamps here."),
      b.freeActions.length > 0 && h("button", {type: "button", class: "outlined", k: `a-${b.id}`, onclick: () => choose(`Actions of ${b.name}`,
        b.freeActions.map(a => [a, `esphome.${a}_…`]), null, actions => act.bridge({bridge: b.id, actions}))}, "Choose")));
  return {top: topBar("Bridges"), body: h("div", {class: "page wide"},
    offerCards(ctx),
    view.bridges.length ? h("div", {class: "bridges"}, view.bridges.map(one)) : h("p", {class: "empty"}, "Home Assistant has no LinkaBLE Hub bridge yet."),
    view.map?.lamps.length > 0 && h("a", {class: "card go between", href: "#/map", k: "map"}, icon("map"), h("div", null, h("h2", null, "Network map"),
      h("p", {class: "quiet"}, "Which bridge hears which lamp, and how well.")), icon("right")),
    h("a", {class: "card go between", href: "#/networks", k: "networks"}, icon("key"), h("div", null, h("h2", null, "Networks"),
      h("p", {class: "quiet"}, "Import, export, pair or remove lamps.")), icon("right")),
    supportLink(),
    h("p", {class: "quiet total"}, `LinkaBLE Hub add-on ${view.version}`))};
}
