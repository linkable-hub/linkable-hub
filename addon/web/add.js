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

export const removeBridge = (b, {act}) => h("button", {type: "button", class: "plain bad", k: `remove-${b.id}`, onclick: () => confirmFirst(`Remove ${b.name}?`, [
  "Its lights leave this app, too. Home Assistant keeps them.", "It gets no new key. You can add it again."], "Remove",
() => act.call("bridges/remove", {bridge: b.id}).then(done => done && toast(`${b.name} removed.`)))}, "Remove bridge");

// Lights, Groups, Effects and Shows while no bridge is added.
export const nothingAdded = title => ({top: topBar(title), body: h("div", {class: "page"}, h("p", {class: "empty"}, "No bridges yet"),
  h("a", {class: "primary", href: "#/add-bridge", k: "to-bridges"}, icon("add"), "Add bridge"))});

// -- lights ----------------------------------------------------------------------------------------------------------------
// What removing a light does, by what makes it. removal: "slot": the bridge added it by itself and can take it away. "config": it is in the ESPHome
// configuration, so it only leaves the app. "network": the app made it from a saved network.
const REMOVAL = {
  slot: l => [`${l.bridge} forgets it and restarts.`, "The lamp is not reset: it keeps its number and key.", "BRMesh or another bridge may still control it."],
  config: () => ["It leaves this app. Home Assistant keeps it.", "Add light brings it back."],
  network: () => ["Home Assistant loses this light.", "The lamp is not reset: it keeps its number and key."],
};

export function removeLight(lamp, {act}, after) {
  const kind = lamp.removal || (lamp.bluetooth ? "network" : "config");
  confirmFirst(`Remove ${lamp.name}?`, REMOVAL[kind](lamp), "Remove", () => act.call("lights/remove", {id: lamp.id}).then(done => {
    if (!done) return;
    toast(`${lamp.name} removed.`);
    after?.();
  }));
}

// The lights that the user has removed, to get them back.
export const removedLights = ({view, act}) => view.removedLights?.length > 0 && card(null, h("h2", null, "Removed lights"),
  h("ul", {class: "again"}, view.removedLights.map(l => h("li", null, h("span", null, l.name, h("small", null, l.bridge)),
    h("button", {type: "button", class: "plain", k: `back-${l.id}`, "aria-label": `Add ${l.name}`, onclick: () => act.call("lights/add", {id: l.id})
      .then(done => done && toast(`${l.name} added.`))}, "Add")))));
