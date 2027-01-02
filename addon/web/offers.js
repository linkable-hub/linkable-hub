// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// A bridge's pairing mode, and the card for a new lamp that offers itself for pairing.
import {h, choose, confirmFirst, icon, iconButton, lampNumber} from "./util.js";
import {card} from "./parts.js";
import {LOSES} from "./pair.js";

const MODES = [["never", "Never"], ["ask", "Ask first"], ["auto", "Automatic", "For 5 minutes"]];
const NOW = {never: "Never", ask: "Ask first", auto: "Automatic, no end"};       // no end: only older firmware
const WHY = {weak: "Weak signal: maybe a neighbor's.", many: "Many lamps answered at once.",
  limit: "Automatic pairing: limit reached.", full: "No free lamp number left.",
  no_answer: "Maybe paired: no confirmation.",
  stopped: "It stopped answering.", unknown_type: "Unknown kind of lamp.",
  known: "Paired here before. Probably reset.", refused: "Bridge busy, or number in use."};
const form = {open: null, name: "", number: "", busy: false};

// For the list of the bridge's settings.
export function modeRow(offers, act) {
  const {mode, after, left} = offers, off = !offers.able || !mode, timed = mode === "timed", set = to => act.call("offer/mode", {bridge: offers.bridge, mode: to});
  return ["New lamps", !mode ? "Not known yet" : !timed ? NOW[mode] : ["Automatic", h("small", null, `${left ? `${left} min left` : "5 min at most"}, then “${NOW[after]}”`),
    h("div", {class: "verbs"}, h("button", {type: "button", class: "plain", k: "auto-stop", disabled: off, onclick: () => set(after === "never" ? after : "ask")}, "Stop"),
      h("button", {type: "button", class: "plain", k: "auto-again", disabled: off, onclick: () => set("auto")}, "Start again"))],
  iconButton("edit", "Set new lamps", () => choose("Pair new lamps", MODES, timed ? "auto" : mode === "auto" ? null : mode, set), {disabled: off})];
}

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
      l.state === "pairing" && h("p", null, "Turn the lamp off and on again."),
      l.reason === "needs_light" && h("p", null, "Add it in ESPHome, then flash the bridge."),
      l.reason === "name" && h("p", null, "The bridge did not take the name."),
      l.reason === "no_slot" && h("p", {class: "caution"}, icon("warn"), "No free lamp slot on the bridge, so no light in Home Assistant."));
    const open = form.open === l.handle, number = lampNumber(form.number), taken = number !== null && number !== l.number && o.used.includes(number);
    const go = () => confirmFirst(`Pair “${form.name.trim()}” as number ${number}?`, [
      `Is it yours, not a neighbor's? ${what}, ID ending in ${l.end}.`,
      LOSES, ...o.full && !(l.slot && number === l.number) ? ["No free lamp slot on the bridge. Without a light in ESPHome, you can't use it."] : [], "Confirm, then turn the lamp off and on."],
    "Pair this lamp", () => send("offer/accept", {bridge: o.bridge, lamp: l.handle, number, name: form.name}));
    return card({class: "card offer"}, h("div", {class: "head"}, icon("bulb"), h("div", null, h("h2", null, "New lamp found"), h("p", null, facts))),
      Object.hasOwn(WHY, l.reason) && h("p", {class: "quiet"}, WHY[l.reason]),
      open && [h("label", {class: "field"}, "Name", h("input", {type: "text", maxlength: 40, k: "offer-name", value: form.name, oninput: e => { form.name = e.target.value; render(); }})),
        h("label", {class: "field"}, "Lamp number (1-255)", h("input", {type: "text", inputmode: "numeric", maxlength: 3, k: "offer-number", value: form.number,
          oninput: e => { form.number = e.target.value.trim(); render(); }})),
        taken && h("p", {class: "bad"}, "In use. Try another."),
        h("button", {type: "button", class: "primary", k: "offer-pair", disabled: form.busy || !o.able || number === null || taken || !form.name.trim(), onclick: go}, "Pair this lamp")],
      !open && h("button", {type: "button", class: "primary", k: `add-${l.handle}`, disabled: !o.able, onclick: () => {
        Object.assign(form, {open: l.handle, name: `Lamp ${l.number || ""}`.trim(), number: String(l.number || "")});
        render(); }}, icon("add"), "Add"),
      h("button", {type: "button", class: "outlined", k: `ignore-${l.handle}`, disabled: form.busy || !o.able, onclick: () => confirmFirst("Ignore this lamp?",
        ["It is never offered again. To undo, run the bridge's action fastcon_offer_forget_ignored."], "Ignore",
        () => send("offer/ignore", {bridge: o.bridge, lamp: l.handle}))}, "Ignore"));
  }));
}
