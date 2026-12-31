// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// A bridge's pairing mode, and the card for a new lamp that offers itself for pairing.
import {h, choose, confirmFirst, icon, lampNumber} from "./util.js";
import {card} from "./parts.js";

const MODES = [["never", 0, "Never", "New lamps are not looked for."],
  ["ask", 0, "Ask first", "You see each new lamp here and decide."],
  ["auto", 10, "Automatic for 10 minutes", "A new lamp near the bridge is paired by itself. Then it is as before."],
  ["auto", 60, "Automatic for 1 hour", "The same, for longer."],
  ["auto", 0, "Automatic until you change it", "Experimental. A neighbor's new lamp could be paired too."]];
const NOW = {never: "Never", ask: "Ask first", auto: "Automatic (experimental)", timed: "Automatic for a set time"};
const WHY = {weak: "Its signal is weak, so it may be a neighbor's.", many: "Many lamps answered at once. Maybe the power was off.",
  limit: "The bridge has paired as many lamps by itself as it may.", full: "The bridge has no free lamp number left.",
  no_answer: "It was offered this number, but the bridge did not hear from it afterwards. It may be paired or not.",
  stopped: "It stopped answering before it was paired.", unknown_type: "The bridge doesn't know this kind of lamp.",
  known: "This bridge has paired it before. It was probably reset.", refused: "The bridge could not start. It may be busy, or the number is in use."};
const form = {open: null, name: "", number: "", busy: false};

export const modeLine = (offers, {act}) => h("div", {class: "setting"}, h("span", {class: "quiet"}, "New lamps"),
  h("span", null, offers.mode ? NOW[offers.mode] : "Not known yet", offers.mode === "timed" && `, then “${NOW[offers.after]}” again`),
  h("button", {type: "button", class: "plain", k: `mode-${offers.bridge}`, disabled: !offers.able || !offers.mode, onclick: () => choose("When a new lamp offers itself",
    MODES.map((m, i) => [i, m[2], m[3]]), MODES.findIndex(m => m[0] === offers.mode && !m[1]),
    i => act.call("offer/mode", {bridge: offers.bridge, mode: MODES[i][0], minutes: MODES[i][1]}))}, "Change"));

export function offerCards(ctx) {
  const {view, act, render} = ctx;
  const send = async (path, data) => {
    form.busy = true;
    render();
    const answer = await act.call(path, data);
    form.busy = false;
    if (answer) form.open = null;
    render();
  };
  return (view.offers || []).flatMap(o => o.lamps.map(l => {
    const what = l.typeText || `Kind not known (${l.type})`, facts = `${what}, ID ending in ${l.end}. Heard by ${o.name} with ${l.signal} dBm.`;
    if (!l.waits) return card({class: "card offer"}, h("div", {class: "head"}, icon(l.state === "paired" ? "check" : "refresh"), h("div", null,
      h("h2", null, l.state === "paired" ? `${l.number ? `Lamp ${l.number}` : "A lamp"} is paired` : `Pairing ${l.number ? `lamp ${l.number}` : "a lamp"}`), h("p", null, facts))),
      l.state === "pairing" && h("p", null, "Switch the lamp off and on again. This takes up to 3 minutes."),
      l.reason === "needs_light" && h("p", null, "To use it in Home Assistant, add it to the bridge's configuration and flash the bridge."),
      l.reason === "no_slot" && h("p", {class: "caution"}, icon("warn"), "The bridge has no free lamp slot, so the lamp has no light in Home Assistant."));
    const open = form.open === l.handle, number = lampNumber(form.number), taken = number !== null && number !== l.number && o.used.includes(number);
    const go = () => confirmFirst(`Pair “${form.name.trim()}”?`, [`It gets number ${number} from ${o.name}.`,
      `Is it yours? It is this one: ${what}, ID ending in ${l.end}. It could be a neighbor's lamp.`,
      "Switch the lamp off and on after you confirm: it answers only for a short time.", "The BRMesh app loses this lamp."],
    "Pair this lamp", () => send("offer/accept", {bridge: o.bridge, lamp: l.handle, number, name: form.name}));
    return card({class: "card offer"}, h("div", {class: "head"}, icon("bulb"), h("div", null, h("h2", null, "A new lamp is offering itself"), h("p", null, facts))),
      Object.hasOwn(WHY, l.reason) && h("p", {class: "quiet"}, WHY[l.reason]),
      open && [h("label", {class: "field"}, "Name", h("input", {type: "text", maxlength: 40, k: "offer-name", value: form.name, oninput: e => { form.name = e.target.value; render(); }})),
        h("label", {class: "field"}, "Lamp number, from 1 to 255", h("input", {type: "text", inputmode: "numeric", maxlength: 3, k: "offer-number", value: form.number,
          oninput: e => { form.number = e.target.value.trim(); render(); }})),
        taken && h("p", {class: "bad"}, "This number is in use. Choose a free one."),
        h("button", {type: "button", class: "primary", k: "offer-pair", disabled: form.busy || !o.able || number === null || taken || !form.name.trim(), onclick: go}, "Pair this lamp")],
      !open && h("button", {type: "button", class: "primary", k: `add-${l.handle}`, disabled: !o.able, onclick: () => {
        Object.assign(form, {open: l.handle, name: `Lamp ${l.number || ""}`.trim(), number: String(l.number || "")});
        render(); }}, icon("add"), "Add"),
      h("button", {type: "button", class: "outlined", k: `ignore-${l.handle}`, disabled: form.busy || !o.able, onclick: () => confirmFirst("Ignore this lamp?",
        ["The bridge does not show it again.", "To undo this, call the action fastcon_offer_forget_ignored of the bridge in Home Assistant."], "Ignore",
        () => send("offer/ignore", {bridge: o.bridge, lamp: l.handle}))}, "Ignore"));
  }));
}
