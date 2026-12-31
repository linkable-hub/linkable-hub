// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The networks the add-on knows, and the page that imports one.
import {h, choose, confirmFirst, icon, showText, toast} from "./util.js";
import {count} from "./text.js";
import {card, rows, topBar} from "./parts.js";

const MAX_TEXT = 1024 * 1024;

export async function showBlock(act, network, number = null) {
  const answer = await act.call("networks/block", {network, number});
  if (answer) showText("Block for ESPHome", ["Add this to your bridge's ESPHome configuration, then flash the bridge.",
    "It does not hold the key. The bridge needs the key of this network in its own configuration."], answer.text);
}

// Instead of the networks, when their file cannot be used.
export const troubleCard = ({view, act}) => card({class: "card note"}, icon("warn"), h("div", null,
  h("h2", null, "The saved networks cannot be used"), h("p", null, view.networksProblem.text),
  h("p", null, "Until then you cannot import or pair lamps here. Your lamps are not affected."),
  view.networksProblem.startOver && h("button", {type: "button", class: "outlined between", k: "start-over", onclick: () => confirmFirst("Start over?", [
    "The add-on begins with no networks, keys or lamps. The damaged file is kept, but the add-on does not use it again.",
    "The add-on then no longer knows which numbers your paired lamps have. Give a new lamp a number that no other lamp has."],
  "Start over", () => act.call("networks/start-over", {}))}, "Start over")));

export const keyPill = n => h("span", {class: `pill ${n.key ? "good" : "none"}`}, `Key saved: ${n.key ? "yes" : "no"}`);

const lampLine = (l, more) => h("li", null, h("b", null, String(l.number)), h("span", null, l.name,
  h("small", null, [l.typeText || "Kind not known", more].filter(Boolean).join(" · "))));

export function networksPage({view, act}) {
  const one = n => h("a", {class: "card go", href: `#/network/${n.id}`, k: `n-${n.id}`}, h("div", null, h("h2", null, n.name),
    h("p", {class: "quiet"}, [count(n.lamps.length, "lamp"), n.removed.length > 0 && `${n.removed.length} off the list`, n.change && "key is being changed",
      !n.change && n.flash.length > 0 && "new key not in the bridge's configuration yet"].filter(Boolean).join(", "))),
  keyPill(n), icon("right"));
  const top = topBar("Networks", {back: "#/bridges"});
  if (view.networksProblem) return {top, body: h("div", {class: "page"}, troubleCard({view, act}))};
  return {top, body: h("div", {class: "page"},
    card(null, h("p", null, "A network is a set of lamps that share one key. The add-on keeps every network apart."),
      h("div", {class: "links-row between"}, h("a", {class: "tonal", href: "#/import", k: "import"}, icon("down"), "Import"),
        view.networks.length > 0 && h("a", {class: "tonal", href: "#/export", k: "export"}, icon("save"), "Export"),
        h("a", {class: "tonal", href: "#/pair", k: "pair"}, icon("add"), "Pair a lamp"))),
    view.networks.length ? view.networks.map(one) : h("p", {class: "empty"}, "No network is saved yet, so there is nothing to export."))};
}

// -- import ------------------------------------------------------------------------------------------------------------------
const fresh = () => ({text: "", password: "", locked: false, busy: false, ticket: null, networks: []});
let now = fresh();
export function forgetImport() { now = fresh(); }

async function read(text, {act, render}) {
  if (now.busy) return;
  if (!text.trim()) { toast("There is nothing to read yet."); return; }
  if (text.length > MAX_TEXT) { toast("This is too large for an export."); return; }
  const mine = now;
  now.busy = true;
  render();
  const answer = await act.call("import/read", {text, password: now.locked ? now.password : null});
  mine.busy = false;
  if (answer?.needsPassword) Object.assign(mine, {locked: true, text});
  else if (answer) {
    Object.assign(mine, {text: "", password: "", locked: false});
    mine.ticket = answer.ticket;
    mine.networks = answer.networks.map(n => ({...n, target: n.targets[0], name: n.targets[0].name, off: new Set(n.matches.filter(m => m.joins).map(m => m.light)), take: new Set(), saved: null}));
  }
  render();
}

// confirm: the lights of the question that the user said yes to.
async function save(n, at, {act, render}, confirm) {
  if (now.busy && !confirm) return;
  const mine = now;
  now.busy = true;
  render();
  const lights = n.matches.filter(m => m.by === "name" && !n.off.has(m.light)).map(m => m.light);
  n.saved = await act.call("import/save", {ticket: now.ticket, network: at, target: n.target.id, name: n.name, lights, take: [...n.take], ...confirm && {confirm}},
    false, yes => mine === now && save(n, at, {act, render}, yes));
  mine.busy = false;
  render();
}

function preview(n, at, ctx) {
  if (n.saved) return card(null, h("div", {class: "head"}, icon("check"), h("div", null, h("h2", null, "Saved"),
    h("p", null, [(n.saved.lamps > 0 || !n.saved.changed) && `${count(n.saved.lamps, "new lamp")}.`, n.saved.changed > 0 && `${count(n.saved.changed, "lamp")} changed.`, n.saved.numbers > 0 && `${count(n.saved.numbers, "light")} got a lamp number.`].filter(Boolean).join(" ")))),
  h("p", null, "Do you use an ESP32 bridge? Then its configuration needs these lamps too."),
  h("div", {class: "links"}, n.lamps.length > 0 && h("button", {type: "button", class: "plain", k: `block-${at}`, onclick: () => showBlock(ctx.act, n.saved.network)}, "Block for ESPHome"),
    h("a", {class: "plain", href: "#/networks", k: `to-${at}`}, "Show networks")));

  const byNumber = n.matches.filter(m => m.by === "number"), others = new Set(n.target.stays.filter(s => !["same", "changed"].includes(s.kind) && !n.take.has(s.number)).map(s => s.number)),
    byName = n.matches.filter(m => m.by === "name" && !others.has(m.number)), differ = n.target.stays.filter(s => s.kind !== "same");
  const added = n.lamps.length - n.target.stays.length;
  return card(null, h("h2", null, n.label),
    rows([["Key found", n.key ? "Yes" : n.keyLeftOut ? "No, this file was exported without the keys" : n.badKey ? "Yes, but it cannot be used" : "No"], ["Lamps", String(n.lamps.length)], ["Groups", n.groups.length ? n.groups.join(", ") : "None in this export"],
      n.reserved.length > 0 && ["Reserved", `Number ${n.reserved.join(", ")}. A lamp may still use ${n.reserved.length > 1 ? "them" : "it"}.`]]),
    n.keyChange && h("p", {class: "caution"}, icon("warn"), "The key was being changed when this file was made. After saving you can go on: open the network."),
    !n.key && h("p", {class: "caution"}, icon("warn"), "Without the key, only an ESP32 bridge that has it can reach these lamps."),
    n.targets.length > 1 && h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `target-${at}`, onclick: () => choose("Save as",
      n.targets.map(t => [t.id, t.id ? t.name : "A new network"]), n.target.id, id => { n.target = n.targets.find(t => t.id === id); n.take.clear(); ctx.render(); })},
    n.target.id ? `Add to ${n.target.name}` : "Save as a new network")),
    n.target.id ? h("p", {class: "between"}, `This goes into your network ${n.target.name}. Nothing in it is replaced unless you choose so.`)
      : h("label", {class: "field"}, "Name of the network", h("input", {type: "text", maxlength: 64, k: `name-${at}`, value: n.name, oninput: e => { n.name = e.target.value; }})),
    n.target.stays.length > differ.length && h("p", {class: "between"}, `${count(n.target.stays.length - differ.length, "lamp")} ${n.target.stays.length - differ.length === 1 ? "is" : "are"} saved already, with nothing new.`),
    n.target.id && added > 0 && h("p", {class: "between"}, `${count(added, "lamp")} ${added === 1 ? "is" : "are"} new.`),
    n.target.groups.map(g => h("p", {class: "between"}, `Group ${g.number} is called ${g.saved} here and ${g.name} in the export. Your name stays.`)),
    differ.map(d => decision(n, at, d, ctx)),
    h("div", {class: "part"}, h("h3", null, "Lamps"), n.lamps.length ? h("ul", {class: "numbered"}, n.lamps.map(l => lampLine(l, l.group))) : h("p", {class: "quiet"}, "None in this export.")),
    n.skipped.length > 0 && h("div", {class: "part"}, h("h3", null, "Left out"), h("ul", {class: "points"}, n.skipped.map(s => h("li", null, `${s.name}: ${s.why}`)))),
    byName.length > 0 && h("div", {class: "part"}, h("h3", null, "Same name in Home Assistant"), h("p", {class: "quiet"}, "These lights get their lamp number, so the add-on can ask them. Take away the tick if one is another lamp."),
      byName.map(m => h("label", {class: "tick"}, h("input", {type: "checkbox", k: `m-${at}-${m.light}`, checked: !n.off.has(m.light),
        onchange: e => { n.off[e.target.checked ? "delete" : "add"](m.light); }}), h("span", null, `${m.lightName}: number ${m.number}`,
          m.joins && h("small", null, `Becomes one lamp with ${m.joins}. Tick it only if that is the same lamp.`))))),
    byNumber.length > 0 && h("div", {class: "part"}, h("h3", null, "Same number in Home Assistant"), h("ul", {class: "points"}, byNumber.map(m =>
      h("li", null, `Number ${m.number} is ${m.lightName}`)))),
    h("button", {type: "button", class: "primary", k: `save-${at}`, disabled: now.busy, onclick: () => save(n, at, ctx)}, added || n.take.size || !n.target.id ? "Save" : "Save, no new lamps"));
}

// One lamp of the export that does not simply fit in. What is saved stays unless the user says otherwise.
function decision(n, at, d, ctx) {
  const theirs = n.lamps.find(l => l.number === d.number), FIELDS = {name: "the name", type: "the kind of lamp", groups: "the groups"};
  const [why, keep, take] = {
    doubt: ["A pairing with this number had no clear end, so another lamp may have it.", `Leave out ${theirs.name}`, `Add ${theirs.name}`],
    changed: [`Same lamp. Different: ${d.fields.map(f => FIELDS[f]).join(", ")}.`, `Keep what is saved: ${d.saved}`, `Use the export: ${theirs.name}`],
    other: ["This number belongs to another lamp here.", `Keep ${d.saved}, leave out ${theirs.name}`, `Replace ${d.saved} with ${theirs.name}`],
    moved: [`This lamp has number ${d.savedNumber} here.`, `Keep number ${d.savedNumber}: ${d.saved}`, `Use number ${d.number}: ${theirs.name}`],
    removed: [d.savedNumber === d.number ? `${d.saved} had this number and may still have it.` : `This lamp had number ${d.savedNumber} here and is not on the list any more.`, `Leave out ${theirs.name}`, `Add ${theirs.name}`]}[d.kind];
  const EFFECTS = {replaced: (at, name) => `${name} is replaced and leaves the list.`, unlisted: (at, name) => `Number ${at} is not reserved for ${name} any more: it goes to the new lamp.`,
    reserved: (at, name) => `Number ${at} (${name}) stays reserved.`, doubt: at => `Number ${at} stays in doubt.`};
  const pick = (yes, text) => h("label", {class: "tick"}, h("input", {type: "radio", name: `d-${at}-${d.number}`, k: `d-${at}-${d.number}-${yes}`, checked: n.take.has(d.number) === yes,
    onchange: () => { n.take[yes ? "add" : "delete"](d.number); ctx.render(); }}), h("span", null, text,
      (yes ? d.theirAbout : d.savedAbout) && h("small", null, yes ? d.theirAbout : d.savedAbout), yes && d.effects.map(([what, at, name]) => h("small", null, EFFECTS[what](at, name)))));
  return h("div", {class: "part", role: "group", "aria-label": `Number ${d.number}`}, h("h3", null, `Number ${d.number}`), h("p", {class: "caution"}, icon("warn"), h("span", null, why)),
    pick(false, keep), pick(true, take));
}

export function importPage(ctx) {
  const top = topBar("Import", {back: "#/networks"});
  if (ctx.view.networksProblem) return {top, body: h("div", {class: "page"}, troubleCard(ctx))};
  if (now.networks.length) return {top, body: h("div", {class: "page"},
    now.networks.length > 1 && card(null, h("p", null, `This export holds ${now.networks.length} networks, each with its own key. Save the ones you want.`)),
    now.networks.map((n, at) => preview(n, at, ctx)),
    h("button", {type: "button", class: "outlined", k: "again", onclick: () => { forgetImport(); ctx.render(); }}, "Read another export"))};
  if (now.locked) return {top, body: h("div", {class: "page"}, card(null, h("h2", null, "This file has a password"),
    h("p", {class: "quiet"}, "Type the password that was chosen when the file was exported."),
    h("label", {class: "field"}, "Password", h("input", {type: "password", maxlength: 200, autocomplete: "off", k: "password", value: now.password,
      oninput: e => { now.password = e.target.value; }, onkeydown: e => { if (e.key === "Enter") read(now.text, ctx); }})),
    h("button", {type: "button", class: "primary", k: "open", disabled: now.busy, onclick: () => read(now.text, ctx)}, now.busy ? "Reading…" : "Open")),
  h("button", {type: "button", class: "outlined", k: "again", onclick: () => { forgetImport(); ctx.render(); }}, "Read another export"))};
  return {top, body: h("div", {class: "page"},
    card(null, h("p", null, "Bring your lamps over from the BRMesh app on Android, or read a file that this add-on exported. The lamps keep their numbers. Nothing is sent to them, and the app keeps working."),
      h("p", {class: "quiet between"}, "An export holds the key to your lamps, so treat it like a password. The add-on keeps the key and never shows it.")),
    card(null, h("h2", null, "Upload an export"), h("p", {class: "quiet"}, "In the app, choose Export. The name of the file starts with BRMESH_BACKUP. A file from this add-on starts with linkable-hub-networks."),
      h("label", {class: "primary file"}, icon("down"), now.busy ? "Reading…" : "Choose the file", h("input", {type: "file", k: "file", disabled: now.busy, "aria-label": "Choose the file",
        onchange: async e => {
          const file = e.target.files[0];
          if (!file) return;
          if (file.size > MAX_TEXT) toast("This is too large for an export.");
          else read(await file.text().catch(() => ""), ctx);
        }}))),
    card(null, h("h2", null, "Or paste the Share QR text"), h("p", {class: "quiet"}, "Read the app's Share QR code with a scanner app and copy the text. It has no groups."),
      h("label", {class: "field"}, "Text of the QR code", h("textarea", {rows: 4, k: "paste", spellcheck: "false", autocomplete: "off", autocapitalize: "off", value: now.text,
        oninput: e => { now.text = e.target.value; }})),
      h("button", {type: "button", class: "primary", k: "read", disabled: now.busy, onclick: () => read(now.text, ctx)}, now.busy ? "Reading…" : "Read")))};
}
