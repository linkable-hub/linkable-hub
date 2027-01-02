// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// One bridge: its settings, lights and firmware. Name and area are Home Assistant's, and the restart is the bridge's own button there.
import {askText, choose, confirmFirst, h, icon, iconButton, toast} from "./util.js";
import {age, count} from "./text.js";
import {card, fold, rows, topBar} from "./parts.js";
import {removeBridge} from "./add.js";
import {chooseArea} from "./areas.js";
import {CHOOSE, bridgeHref, summary, todo} from "./bridges.js";
import {modeRow} from "./offers.js";
import {networkRow} from "./setup.js";
import {updateHref} from "./update.js";

const FEW = 6;               // so many lights are shown at once, more behind the arrow
const dbm = value => Number.isFinite(value) ? `${Math.round(value)} dBm` : null;
const day = at => at ? new Date(at).toLocaleString("en-US", {dateStyle: "medium", timeStyle: "short"}) : null;
const folded = (about, title, body) => card({class: "card folded"}, h("div", {class: "head"}, h("h2", null, title), about.button), about.shown && h("div", {class: "part", id: about.id}, body));

function settings(b, ctx) {
  const {view, act} = ctx;
  const offers = view.offers?.find(o => o.bridge === b.id), problem = view.installs?.[b.id]?.problem;
  const saved = (path, data) => act.call(path, {bridge: b.id, ...data}).then(done => done && toast("Saved in Home Assistant."));
  return card({class: "card settings"}, h("p", {class: "line quiet"}, summary(b, true)),
    b.bluetooth && h("p", {class: "quiet"}, "Bluetooth of the Home Assistant computer"),
    rows([!b.bluetooth && ["Name", b.name, iconButton("edit", "Set name", () => askText("Name", b.name, b.original, name => saved("bridges/name", {name: name || null})))],
      ["Area", b.area || "No area", iconButton("edit", "Set area", () => chooseArea(view, [null, "No area"], b.areaId, area => saved("bridges/area", {area})))],
      networkRow(b, ctx), offers && modeRow(offers, act)]),
    b.restart && [h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "restart", disabled: Boolean(problem) || !b.online, onclick: () => confirmFirst(`Restart ${b.name}?`,
      ["Its lamps don't react for about a minute."], "Restart", () => act.call("bridges/restart", {bridge: b.id}).then(done => done && toast(`${b.name} restarts.`)))}, icon("refresh"), "Restart")),
    problem && b.online && h("p", {class: "quiet"}, problem)]);
}

// The bridge's own action names, if its name does not tell them.
const actions = (b, {act}) => !b.actions && b.freeActions.length > 0 && h("div", {class: "todo"}, icon("warn"), h("span", null, CHOOSE),
  h("button", {type: "button", class: "plain", k: "actions", onclick: () => choose(`Actions of ${b.name}`, b.freeActions.map(a => [a, `esphome.${a}_…`]), null,
    chosen => act.bridge({bridge: b.id, actions: chosen}))}, "Choose"));

function lights(b, {view, render}) {
  const these = view.lamps.filter(l => l.device === b.id || l.ways.some(w => w.device === b.id));
  if (!these.length) return null;
  return folded(fold(`lights-${b.id}`, "Show the lights", render, these.length <= FEW), count(these.length, "light"), h("ul", {class: "to-lights"}, these.map(l =>
    h("li", null, h("a", {href: `#/lamp/${encodeURIComponent(l.id)}/${encodeURIComponent(b.id)}`, k: `l-${l.id}`}, h("span", null, l.name), icon("right"))))));
}

function link({link: l}) {
  if (!l) return null;
  const names = l.apart?.names, state = l.up === null ? null : l.up ? "Connected" : "Not connected";
  return card(null, h("h2", null, "Bridge link"), rows([l.toId && ["Linked to", h("a", {class: "to", href: bridgeHref({id: l.toId}), k: "other"}, l.to)], ["State", l.up === false ? h("span", {class: "bad"}, state) : state]]),
    !l.to && h("p", {class: "quiet"}, !names ? "Linked bridge not known" : l.apart.sure ? `Linked to ${names[0]}, which is not added here.`
      : `Perhaps linked to ${names.join(" or ")}. Add ${names.length === 1 ? "it" : "them"} before pairing.`));
}

function firmware(b) {
  const f = b.firmware;
  if (!f) return null;
  return card({class: "card firmware"}, h("h2", null, "Firmware"),
    rows([["Version", f.version && [f.version, f.state === "current" && h("small", {class: "good"}, "Up to date")]], f.state === "update" && f.newest && ["Available", f.newest]]),
    f.state === "update" ? h("a", {class: "primary short", href: updateHref(b), k: "update"}, "Update")
      : h("div", {class: "links"}, h("a", {class: "plain quiet", href: updateHref(b), k: "from-file"}, "Install from file")));
}

function details(b, {now, render}) {
  const l = b.link, number = value => value?.toLocaleString("en-US") ?? "?";
  return folded(fold(`details-${b.id}`, "Show the details", render), "Details", rows([["Last report", age(b.reportAt, now)], Number.isFinite(b.wifi) && ["Wi-Fi signal", dbm(b.wifi)],
    ["Board", b.model], ["ESPHome version", b.esphome], ["Built on", day(b.built)],
    ...l ? [["Link signal", dbm(l.rssi)], ["Other bridge heard", age(l.heardAt, now)],
      ["Link messages", l.sent === null && l.received === null ? null : `${number(l.sent)} sent, ${number(l.received)} received`]] : []]));
}

export function bridgePage(ctx, id) {
  const {view, go} = ctx, b = view.bridges.find(x => x.id === id), top = topBar(b ? b.name : "Bridge", {back: "#/bridges", name: true});
  if (!b) return {top, body: h("p", {class: "empty"}, "This bridge is gone")};
  const now = [...todo(b, ctx, true), actions(b, ctx)].filter(Boolean);
  return {top, body: h("div", {class: "page one-bridge"},
    now.length > 0 && h("div", {class: "todos"}, now), settings(b, ctx), lights(b, ctx), link(b), firmware(b), !b.bluetooth && details(b, ctx),
    h("div", {class: "links"}, removeBridge(b, ctx, () => go("#/bridges"))))};
}
