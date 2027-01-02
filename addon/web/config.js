// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The app's config in a file: export it, import it again, and an empty app to start with. An import also takes what other apps export.
// The file holds the keys: it goes from the answer straight into the download, never into an address, and the page does not keep it.
import {h, confirmFirst, icon, toast} from "./util.js";
import {count} from "./text.js";
import {card, topBar} from "./parts.js";
import {leftOut} from "./add.js";
import {forgetFound, foundNetworks, networksFound, troubleCard} from "./networks.js";

const MIN = 10, MAX = 200;
const MAX_CONFIG = 16 * 1024 * 1024, MAX_OTHER = 1024 * 1024;
const fresh = () => ({keys: true, protect: false, password: "", again: "", busy: false});
const unread = () => ({text: "", password: "", locked: false, busy: false, found: null});
let form = fresh(), file = unread();
let mark = null;            // of the config exported last, until the page is loaded again: only then the app can be emptied
export function forgetConfig() { form = fresh(); file = unread(); forgetFound(); }

const today = () => {
  const day = new Date(), two = v => String(v).padStart(2, "0");
  return `${day.getFullYear()}-${two(day.getMonth() + 1)}-${two(day.getDate())}`;
};

export function saveFile(text, type, name) {
  const url = URL.createObjectURL(new Blob([text], {type}));
  const link = h("a", {href: url, download: name});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

export function download(data) {
  saveFile(JSON.stringify(data, null, 1), "application/json", `linkable-hub-networks-${today()}${data.keys === false ? "-no-keys" : ""}.json`);
}

export const configLinks = ctx => h("nav", {class: "config", "aria-labelledby": "config"}, h("h2", {id: "config"}, "Config"),
  h("a", {class: "plain", href: "#/import", k: "import"}, "Import"), h("a", {class: "plain", href: "#/export", k: "export"}, "Export"),
  h("button", {type: "button", class: "plain quiet", k: "reset", onclick: () => reset(ctx)}, "Reset app"));

const passwordField = (label, more) => h("label", {class: "field"}, label, h("input", {type: "password", maxlength: MAX, ...more}));

// -- export ------------------------------------------------------------------------------------------------------------------
export function exportPage(ctx) {
  const {view, act, render} = ctx, top = topBar("Export config", {back: "#/bridges"});
  if (view.networksProblem) return {top, body: h("div", {class: "page"}, troubleCard(ctx))};
  // While a key is changed or a lamp is paired there is no whole config. The networks with both keys still go into a file: the key change needs that.
  const problem = view.startOver.problem, all = view.networks.map(n => n.id);
  if (problem && !all.length) return {top, body: h("div", {class: "page"}, trouble(problem))};
  const keys = form.keys || !all.length, locked = keys && form.protect;
  const wrong = () => !locked ? null : form.password.length < MIN ? `The password needs at least ${MIN} characters.` : form.password !== form.again ? "The two passwords are not the same." : null;
  const send = async () => {
    const mine = form, whole = keys && !problem, password = locked ? form.password : null;
    form.busy = true;
    render();
    const answer = whole ? await act.call("backup/make", {password}) : await act.call("networks/export", {networks: all, keys, password});
    mine.busy = false;
    if (answer) {
      Object.assign(mine, {password: "", again: ""});
      if (whole) {
        mark = answer.mark;
        saveFile(answer.text, "application/json", `linkable-hub-config-${view.version}-${today()}.json`);
      } else download(answer);
      toast("Saving the file…");
    }
    render();
  };
  const ask = () => {
    if (wrong()) { toast(wrong()); return; }                              // typing does not draw the page again: look now
    send();
  };
  const choice = (value, title, text) => h("label", {class: "tick"}, h("input", {type: "radio", name: "keys", k: `keys-${value}`, checked: keys === value, disabled: !all.length,
    onchange: () => { form.keys = value; render(); }}), h("span", null, title, text && h("small", null, text)));
  const field = (label, name) => passwordField(label, {autocomplete: "new-password", k: name, value: form[name], oninput: e => { form[name] = e.target.value; }});
  return {top, body: h("div", {class: "page"},
    problem && card({class: "card note"}, icon("warn"), h("div", null, h("h2", null, "Only networks right now"), h("p", null, problem))),
    card(null, problem ? choice(true, "Networks with keys") : choice(true, "Everything", "Networks, keys, numbers, places, picture"),
      choice(false, "Without keys", "Includes the names of your lamps.")),
    keys && card(null, h("label", {class: "tick"}, h("input", {type: "checkbox", k: "protect", checked: form.protect, onchange: e => { form.protect = e.target.checked; render(); }}),
      h("span", null, "Protect with a password", h("small", null, "Contains your lamp keys."))),
    form.protect && [field(`Password, at least ${MIN} characters`, "password"), field("The same password again", "again")]),
    h("button", {type: "button", class: "primary short", k: "go", disabled: form.busy, onclick: ask}, icon("save"), form.busy ? "Exporting…" : "Export"))};
}

// -- import ------------------------------------------------------------------------------------------------------------------
const trouble = text => card({class: "card note", role: "alert"}, icon("warn"), h("div", null, h("h2", null, "Not right now"), h("p", null, text)));

// Whether this is a config of this app. Everything else goes to the readers of networks, which tell for themselves.
function isConfig(text) {
  try { return JSON.parse(text.replace(/^\uFEFF/, ""))?.format === "linkable-hub-backup"; } catch { return text.slice(0, 200).includes('"linkable-hub-backup"'); }      // cut off
}

async function read(text, {act, render}) {
  const mine = file;
  if (mine.busy) return;
  if (!text.trim()) { toast("This file is empty."); return; }
  const whole = isConfig(text);
  if (text.length > (whole ? MAX_CONFIG : MAX_OTHER)) { toast("This file is too large."); return; }
  mine.busy = true;
  render();
  const answer = await act.call(whole ? "backup/read" : "import/read", {text, password: mine.locked ? mine.password : null});
  mine.busy = false;
  if (mine !== file) return;                                              // the user has left meanwhile
  if (answer?.needsPassword) Object.assign(mine, {locked: true, text});
  else if (answer) {
    Object.assign(mine, {text: "", password: "", locked: false});
    if (whole) mine.found = answer;
    else foundNetworks(answer);
  }
  render();
}

function configCard(f, ctx) {
  const {view, act, render, go} = ctx;
  const absent = f.networks.filter(n => !n.here), other = f.networks.filter(n => n.differs), same = f.networks.length - absent.length - other.length;
  const has = [f.order && `Order of ${count(f.order, "light")}`, f.numbers && count(f.numbers, "typed lamp number"), f.kinds && `${count(f.kinds, "light")} marked as lamp or group`,
    f.same && count(f.same, "answer about the same lamp", "answers about the same lamp"), f.pins && count(f.pins, "light chosen for a lamp", "lights chosen for a lamp"),
    f.picture && "The picture of the property", f.places && `${count(f.places, "place")} on the picture`, f.ground && `${count(f.ground, "place")} on the map`,
    f.removed && (f.removed === 1 ? "1 removed light stays hidden" : `${f.removed} removed lights stay hidden`),
    f.source.length > 0 && `Turns on map pictures from ${f.source.join(", ")}`, ...absent.map(n => `Network ${n.name} with its key, ${count(n.lamps, "lamp")}`)].filter(Boolean);
  const {here = [], missing = []} = f.bridges || {}, some = has.length > 0 || here.length > 0 || missing.length > 0;
  const save = async () => {
    const mine = file;
    mine.busy = true;
    render();
    const done = await act.call("backup/restore", {ticket: f.ticket});
    mine.busy = false;
    if (!done) { render(); return; }
    toast(done.leftOut ? `Imported. ${leftOut(done.leftOut)}` : "Imported.");
    go("#/bridges");
  };
  return card(null, h("h2", null, `Config${f.app ? ` ${f.app}` : ""}${f.created ? ` of ${f.created}` : ""}`),
    some ? h("ul", {class: "points between"}, [here.length > 0 && `Bridges: ${here.join(", ")}`, ...has].filter(Boolean).map(t => h("li", null, t))) : h("p", null, "Nothing to import"),
    missing.length > 0 && h("p", {class: "caution between"}, icon("warn"), `Not in Home Assistant yet: ${missing.join(", ")}. Settings are kept for later.`),
    same > 0 && h("p", {class: "quiet between"}, `${count(same, "network")} here already, not changed`),
    other.length > 0 && [h("p", {class: "caution between"}, icon("warn"), `Not imported, different here: ${other.map(n => n.name).join(", ")}.`),
      !view.startOver.ownLights && [h("p", {class: "quiet between"}, "To use the file's: Reset app, untick “Keep networks and keys”, then import."),
        h("button", {type: "button", class: "outlined between", k: "reset", disabled: file.busy, onclick: () => reset(ctx)}, "Reset app")]],
    f.bad > 0 && h("p", {class: "caution between"}, icon("warn"), `${count(f.bad, "broken entry", "broken entries")} left out`),
    some && [h("p", {class: "quiet between"}, "Replaces your settings for these lights."),
      view.startOver.problem && h("p", {class: "caution between"}, icon("warn"), view.startOver.problem),
      h("button", {type: "button", class: "primary short", k: "go", disabled: file.busy || Boolean(view.startOver.problem), onclick: save}, file.busy ? "Importing…" : "Import")]);
}

export function importPage(ctx) {
  const {view, render} = ctx, top = topBar("Import config", {back: "#/bridges"}), page = (...parts) => ({top, body: h("div", {class: "page"}, parts)});
  if (view.networksProblem) return page(troubleCard(ctx));
  const another = h("button", {type: "button", class: "plain", k: "another", onclick: () => { forgetConfig(); render(); }}, "Choose another file");
  if (file.found) return page(configCard(file.found, ctx), another);
  if (networksFound()) return page(networksFound(ctx), another);
  if (file.locked) return page(card(null, h("h2", null, "This file has a password"),
    passwordField("Password", {autocomplete: "off", k: "password", value: file.password, oninput: e => { file.password = e.target.value; }, onkeydown: e => { if (e.key === "Enter") read(file.text, ctx); }}),
    h("button", {type: "button", class: "primary short", k: "open", disabled: file.busy, onclick: () => read(file.text, ctx)}, file.busy ? "Reading…" : "Open")), another);
  return page(
    card({k: "upload"}, h("label", {class: "primary short file"}, file.busy ? "Reading…" : "Choose file", h("input", {type: "file", k: "file", disabled: file.busy, "aria-label": "Choose file",
      onchange: async e => {
        const chosen = e.target.files[0];
        if (!chosen) return;
        if (chosen.size > MAX_CONFIG) toast("This file is too large.");
        else read(await chosen.text().catch(() => ""), ctx);
      }})),
    h("p", {class: "quiet between"}, "LinkaBLE config or BRMesh backup")),
    card({k: "qr"}, h("label", {class: "field"}, "Or paste BRMesh QR text", h("textarea", {rows: 3, k: "paste", spellcheck: "false", autocomplete: "off", autocapitalize: "off", value: file.text,
      oninput: e => { file.text = e.target.value; render(); }})),
    h("button", {type: "button", class: "outlined between", k: "read", disabled: file.busy || !file.text.trim(), onclick: () => read(file.text, ctx)}, "Read")));
}

// -- reset -------------------------------------------------------------------------------------------------------------------
function reset({view, act, go}) {
  if (view.networksProblem || view.startOver.problem) { toast(view.networksProblem?.text || view.startOver.problem); return; }
  const own = view.startOver.ownLights, lost = "All bridges, lights, numbers and places are forgotten.";
  const tick = (k, text, more, props) => h("label", {class: "tick"}, h("input", {type: "checkbox", k, ...props}), h("span", null, text, more && h("small", null, more)));
  if (!mark) { confirmFirst("Reset app?", [lost, "Export your config first. Without it there is no way back."], "Export config", () => go("#/export")); return; }
  const keep = tick("keep", "Keep networks and keys", own ? "Bluetooth lights here need them." : "If not, only your file has them.", {checked: true, disabled: own});
  const have = tick("have", "I have the exported file", null, {onchange: e => { yes.disabled = !e.target.checked; }});
  const yes = confirmFirst("Reset app?", [lost, "To go back, import your config."], "Reset app", async () => {
    const done = await act.call("start-over", {mark, keepNetworks: own || keep.querySelector("input").checked});
    mark = null;
    if (!done) return;
    toast("The app is empty now.");
    go("#/bridges");
  }, false, [keep, have]);
  yes.disabled = true;
}
