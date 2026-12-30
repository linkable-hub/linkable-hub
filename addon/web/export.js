// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Saves networks to a file. The file goes from the answer straight into the download: never into an address, and the page does not keep it.
import {h, confirmFirst, icon, toast} from "./util.js";
import {count} from "./text.js";
import {card, topBar} from "./parts.js";
import {troubleCard} from "./networks.js";

const MIN = 10, MAX = 200;
const fresh = () => ({off: new Set(), keys: true, protect: false, password: "", again: "", busy: false});
let form = fresh();
export function forgetExport() { form = fresh(); }

export function saveFile(text, type, name) {
  const url = URL.createObjectURL(new Blob([text], {type}));
  const link = h("a", {href: url, download: name});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

export function download(data) {
  const day = new Date(), two = v => String(v).padStart(2, "0");
  saveFile(JSON.stringify(data, null, 1), "application/json",
    `linkable-hub-networks-${day.getFullYear()}-${two(day.getMonth() + 1)}-${two(day.getDate())}${data.keys === false ? "-no-keys" : ""}.json`);
}

export function exportPage(ctx) {
  const {view, act, render} = ctx, top = topBar("Export", {back: "#/networks"});
  if (view.networksProblem) return {top, body: h("div", {class: "page"}, troubleCard(ctx))};
  if (!view.networks.length) return {top, body: h("p", {class: "empty"}, "No network is saved yet.")};
  const some = view.networks.filter(n => !form.off.has(n.id)), locked = form.keys && form.protect;
  const problem = () => !some.length ? "Choose at least one network." : locked && form.password.length < MIN ? `The password needs at least ${MIN} characters.`
    : locked && form.password !== form.again ? "The two passwords are not the same." : null;
  const send = async () => {
    const mine = form;
    form.busy = true;
    render();
    const answer = await act.call("networks/export", {networks: some.map(n => n.id), keys: form.keys, password: locked ? form.password : null});
    mine.busy = false;
    if (answer) {
      Object.assign(mine, {password: "", again: ""});
      download(answer);
      toast("The file is ready. Your browser saves it.");
    }
    render();
  };
  const ask = () => {
    if (problem()) { toast(problem()); return; }                              // typing does not draw the page again: look now
    if (!form.keys) { send(); return; }
    confirmFirst("Export with the keys?", ["Whoever has this file can control your lamps. Treat it like a password.",
      locked ? "The file only opens with your password. Nobody can recover it if you forget it." : "This file has no password. Do not send it to anyone or post it.",
      "It is a copy: your networks stay here."], "Export", send);
  };
  const choice = (keys, title, text) => h("label", {class: "tick"}, h("input", {type: "radio", name: "keys", k: `keys-${keys}`, checked: form.keys === keys,
    onchange: () => { form.keys = keys; render(); }}), h("span", null, title, h("small", null, text)));
  const field = (label, name) => h("label", {class: "field"}, label, h("input", {type: "password", maxlength: MAX, autocomplete: "new-password", k: name, value: form[name],
    oninput: e => { form[name] = e.target.value; }}));
  return {top, body: h("div", {class: "page"},
    card(null, h("p", null, "Save your networks to a file: as a copy, or to move them to another Home Assistant. Import reads it again."),
      h("p", {class: "quiet between"}, "The lamps notice nothing.")),
    card(null, h("h2", null, "Networks"), view.networks.map(n => h("label", {class: "tick"}, h("input", {type: "checkbox", k: `n-${n.id}`, checked: !form.off.has(n.id),
      onchange: e => { form.off[e.target.checked ? "delete" : "add"](n.id); render(); }}), h("span", null, n.name, h("small", null, count(n.lamps.length, "lamp")))))),
    card(null, h("h2", null, "What goes into the file"),
      choice(true, "Everything, with the keys", "For yourself. Whoever has this file can control your lamps."),
      choice(false, "Without the keys", "For a problem report. No keys and no device IDs, but the names of lamps, groups and bridges are in it. Read it before you share it.")),
    form.keys && card(null, h("label", {class: "tick"}, h("input", {type: "checkbox", k: "protect", checked: form.protect, onchange: e => { form.protect = e.target.checked; render(); }}),
      h("span", null, "Protect the file with a password", h("small", null, "You need it to import the file. Other programs cannot read it."))),
    form.protect && [field(`Password, at least ${MIN} characters`, "password"), field("The same password again", "again")]),
    h("button", {type: "button", class: "primary", k: "go", disabled: form.busy || !some.length, onclick: ask}, icon("save"), form.busy ? "Exporting…" : "Export"))};
}
