// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Adding and removing: the bridges that wait to be added, and what leaves the app again.
import {h, confirmFirst, icon, toast} from "./util.js";
import {count} from "./text.js";
import {card, topBar} from "./parts.js";

const SETUP = "https://github.com/linkable-hub/linkable-hub#quick-start";
export const leftOut = n => `Left out ${count(n, "number")} now used by another light.`;

// -- bridges ---------------------------------------------------------------------------------------------------------------
export function foundBridges({view, act}) {
  if (!view.found.length) return null;
  const add = some => act.call("bridges/add", {bridges: some.map(b => b.id)}).then(done => done && toast(`${count(some.length, "bridge")} added.${done.leftOut ? ` ${leftOut(done.leftOut)}` : ""}`));
  const one = b => card({class: "card go"}, h("div", null, h("h3", null, b.name),
    h("p", {class: "quiet"}, [count(b.lamps, "light"), b.model, b.online === false && "offline"].filter(Boolean).join(" · "))),
  h("button", {type: "button", class: "tonal", k: `add-${b.id}`, "aria-label": `Add ${b.name}`, onclick: () => add([b])}, icon("add"), "Add"));
  return h("section", {class: "found", "aria-labelledby": "found"},
    h("div", {class: "head"}, h("div", null, h("h2", {id: "found"}, "Bridges found")),
      view.found.length > 1 && h("button", {type: "button", class: "tonal", k: "add-all", onclick: () => add(view.found)}, "Add all")),
    h("div", {class: "bridges"}, view.found.map(one)));
}

export function addBridgePage(ctx) {
  const {view} = ctx;
  return {top: topBar("Add bridge", {back: "#/bridges"}), body: h("div", {class: "page"}, view.found.length ? foundBridges(ctx)
    : card(null, h("h2", null, "No new bridge found"), h("p", {class: "between"}, "Flash an ESP32 and add it to Home Assistant."),
      h("div", {class: "links"}, h("a", {class: "plain", href: SETUP, target: "_blank", rel: "noreferrer", k: "setup"}, "How to set up a bridge"))))};
}

export const removeBridge = (b, {act}, after) => h("button", {type: "button", class: "plain bad", k: "remove", onclick: () => confirmFirst(`Remove ${b.name}?`, [
  "Its lights leave this app, too. Home Assistant keeps them.", "If you change the network's key, this bridge is left out. You can add it again."], "Remove",
() => act.call("bridges/remove", {bridge: b.id}).then(done => {
  if (!done) return;
  toast(`${b.name} removed.`);
  after();
})).classList.add("bad")}, "Remove bridge");

// Lights, Groups, Effects and Shows while no bridge is added.
export const nothingAdded = title => ({top: topBar(title), body: h("div", {class: "page"}, h("p", {class: "empty"}, "No bridges yet"),
  h("a", {class: "primary", href: "#/add-bridge", k: "to-bridges"}, icon("add"), "Add bridge"))});

// -- lights ----------------------------------------------------------------------------------------------------------------
// What removing a light does, by what makes it (removal.py). slot: the bridge added the lamp by itself and can forget it. config: the light is in the
// ESPHome configuration, so it only leaves the app. network: the app made it from a saved network. One lamp can have several of these.
const these = names => names.join(" and ");
export function removalLines({slot, config, network, again}) {
  const gone = slot.length + network.length > 0;
  return [
    slot.length > 0 && (slot.length > 1 ? `${these(slot)} restart. Their lamps don't react for about a minute.` : `${slot[0]} restarts. Its lamps don't react for about a minute.`),
    !gone ? "It leaves this app. Home Assistant keeps it." : config.length ? `Home Assistant keeps only the light of ${these(config)}.` : "Home Assistant loses this light, too.",
    !gone ? "To bring it back: Add light, then Removed lights." : !slot.length ? "The lamp keeps its number and key. To bring it back: Add light, then Removed lights."
      : again ? "The lamp keeps its number and key. To bring it back as a new light: Add light, then Removed lights."
        : "The lamp keeps its number and key. To add it again, reset and pair it."].filter(Boolean);
}

export function removeLight(lamp, {act}, after) {
  const r = lamp.removal;
  if (!r) return null;
  return h("div", {class: "links"}, h("button", {type: "button", class: "plain bad", k: "remove", disabled: Boolean(r.problem), onclick: () =>
    confirmFirst(`Remove ${lamp.name}?`, removalLines(r), "Remove", () => act.call("lights/remove", {id: lamp.id, ways: r.ways}).then(done => {
      if (!done) return;
      toast(done.restarts.length ? `${lamp.name} leaves when ${these(done.restarts)} ${done.restarts.length > 1 ? "have" : "has"} restarted.` : `${lamp.name} removed.`);
      after?.();
    })).classList.add("bad")}, "Remove light"), r.problem && h("p", {class: "quiet"}, r.problem));
}

// The lights that the user has removed, to get them back. One that left a lamp slot keeps its number, until the user gives that free.
export const removedLights = ({view, act}) => view.removedLights?.length > 0 && card(null, h("h2", null, "Removed lights"),
  h("ul", {class: "again"}, view.removedLights.map(l => h("li", null,
    h("span", null, l.name, h("small", null, l.number ? `${l.bridge}, number ${l.number}` : l.bridge)),
    l.number && h("button", {type: "button", class: "plain", k: `free-${l.id}`, "aria-label": `Free number ${l.number} of ${l.name}`, onclick: () => confirmFirst(`Free number ${l.number}?`,
      [`Only if ${l.name} was reset or is gone. Else two lamps react to one number.`], "Free number", () => act.call("lights/free", {id: l.id}).then(done => done && toast(done.kept.length ? `Number ${l.number} is still used at ${these(done.kept)}.` : `Number ${l.number} is free.`)))}, "Free number"),
    l.add && h("button", {type: "button", class: "plain", k: `back-${l.id}`, "aria-label": `Add ${l.name}`, disabled: Boolean(l.problem), onclick: () => act.call("lights/add", {id: l.id})
      .then(done => done && toast(done.restarts.length ? `${l.name} comes back when ${these(done.restarts)} ${done.restarts.length > 1 ? "have" : "has"} restarted.` : `${l.name} added.`))}, "Add"),
    l.problem && h("small", {class: "why"}, l.problem)))));
