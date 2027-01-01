// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The networks the add-on knows, and the page that imports one.
import {h, choose, confirmFirst, icon, showText, toast} from "./util.js";
import {count} from "./text.js";
import {card, rows, topBar} from "./parts.js";
import {askKeys} from "./bridgekeys.js";

export async function showBlock(act, network, number = null) {
  const answer = await act.call("networks/block", {network, number});
  if (answer) showText("Lines for ESPHome", [answer.replace ? "Replace the old key line, then flash the bridge." : "Add this in ESPHome, then flash the bridge."], answer.text,
    answer.key && {title: "secrets.yaml", text: answer.key, note: answer.several && "Another network's key there? Leave it. Changing it makes the bridge forget its other keys."});
}

// Instead of the networks, when their file cannot be used.
export const troubleCard = ({view, act}) => card({class: "card note"}, icon("warn"), h("div", null,
  h("h2", null, view.networksProblem.startOver ? "Saved networks are damaged" : "Networks not available"), h("p", null, view.networksProblem.startOver ? "Reset the networks, then import your config. Or restore this app in Home Assistant." : view.networksProblem.text),
  view.networksProblem.startOver && h("button", {type: "button", class: "outlined between", k: "start-over", onclick: () => confirmFirst("Reset networks?", [
    "All networks, keys and lamps are forgotten here. The damaged file is kept.",
    "Give new lamps numbers no other lamp uses."],
  "Reset", () => act.call("networks/start-over", {}))}, "Reset networks")));

export const keyPill = n => h("span", {class: `pill ${n.key ? "good" : "none"}`}, n.key ? "Key saved" : "No key");

const lampLine = (l, more) => h("li", null, h("b", null, String(l.number)), h("span", null, l.name,
  h("small", null, [l.typeText || "Kind not known", more].filter(Boolean).join(" · "))));

export function networksPage({view, act}) {
  const one = n => h("a", {class: "card go", href: `#/network/${n.id}`, k: `n-${n.id}`}, h("div", null, h("h2", null, n.name),
    h("p", {class: "quiet"}, [count(n.lamps.length, "lamp"), n.removed.length > 0 && `${n.removed.length} off the list`, n.change && "key change not finished",
      !n.change && n.flash.length > 0 && "new key missing in ESPHome"].filter(Boolean).join(", "))),
  keyPill(n), icon("right"));
  const top = topBar("Networks", {back: "#/bridges"});
  if (view.networksProblem) return {top, body: h("div", {class: "page"}, troubleCard({view, act}))};
  return {top, body: h("div", {class: "page"}, view.networks.map(one), askKeys({view, act}),
    !view.networks.length && h("p", {class: "empty"}, "No networks yet"))};
}

// -- import ------------------------------------------------------------------------------------------------------------------
// The networks in a file that config.js has read, until each is saved or the page is left.
const fresh = () => ({busy: false, ticket: null, networks: []});
let now = fresh();
export function forgetFound() { now = fresh(); }
export function foundNetworks({ticket, networks}) {
  Object.assign(now, {ticket, networks: networks.map(n => ({...n, target: n.targets[0], name: n.targets[0].name, off: new Set(n.matches.filter(m => m.joins).map(m => m.light)), take: new Set(), saved: null}))});
}
export const networksFound = ctx => now.networks.length > 0 && (ctx ? [
  now.networks.length > 1 && h("p", {class: "quiet"}, `${now.networks.length} networks. Save the ones you want.`), now.networks.map((n, at) => preview(n, at, ctx))] : true);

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
    h("p", null, [(n.saved.lamps > 0 || !n.saved.changed) && `${count(n.saved.lamps, "new lamp")}.`, n.saved.changed > 0 && `${count(n.saved.changed, "lamp")} changed.`, n.saved.numbers > 0 && `${count(n.saved.numbers, "light")} numbered.`].filter(Boolean).join(" ")))),
  h("p", null, "Add them to your ESP32 bridge, too."),
  h("div", {class: "links"}, n.lamps.length > 0 && h("button", {type: "button", class: "plain", k: `block-${at}`, onclick: () => showBlock(ctx.act, n.saved.network)}, "Lines for ESPHome"),
    h("a", {class: "plain", href: "#/networks", k: `to-${at}`}, "Show networks")));

  const byNumber = n.matches.filter(m => m.by === "number"), others = new Set(n.target.stays.filter(s => !["same", "changed"].includes(s.kind) && !n.take.has(s.number)).map(s => s.number)),
    byName = n.matches.filter(m => m.by === "name" && !others.has(m.number)), differ = n.target.stays.filter(s => s.kind !== "same");
  const added = n.lamps.length - n.target.stays.length;
  return card(null, h("h2", null, n.label),
    rows([["Key", n.key ? "Found" : n.keyLeftOut ? "Not in this file" : n.badKey ? "Found, but not usable" : "Not found"], ["Lamps", String(n.lamps.length)], ["Groups", n.groups.length ? n.groups.join(", ") : "None"],
      n.reserved.length > 0 && ["Reserved numbers", n.reserved.join(", ")]]),
    n.keyChange && h("p", {class: "caution"}, icon("warn"), "Key change not finished. Continue it after saving."),
    !n.key && h("p", {class: "caution"}, icon("warn"), "Without the key, only bridges that have it work."),
    n.targets.length > 1 && h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `target-${at}`, onclick: () => choose("Save as",
      n.targets.map(t => [t.id, t.id ? t.name : "A new network"]), n.target.id, id => { n.target = n.targets.find(t => t.id === id); n.take.clear(); ctx.render(); })},
    n.target.id ? `Add to ${n.target.name}` : "Save as a new network")),
    n.target.id ? n.targets.length < 2 && h("p", {class: "between"}, `Goes into ${n.target.name}`)
      : h("label", {class: "field"}, "Name of the network", h("input", {type: "text", maxlength: 64, k: `name-${at}`, value: n.name, oninput: e => { n.name = e.target.value; }})),
    n.target.id && h("p", {class: "between"}, [added > 0 && `${count(added, "new lamp")}`, n.target.stays.length > differ.length && `${n.target.stays.length - differ.length} saved already`].filter(Boolean).join(", ")),
    n.target.groups.map(g => h("p", {class: "between"}, `Group ${g.number} stays ${g.saved}, not ${g.name}.`)),
    differ.map(d => decision(n, at, d, ctx)),
    h("div", {class: "part"}, h("h3", null, "Lamps"), n.lamps.length ? h("ul", {class: "numbered"}, n.lamps.map(l => lampLine(l, l.group))) : h("p", {class: "quiet"}, "None")),
    n.skipped.length > 0 && h("div", {class: "part"}, h("h3", null, "Left out"), h("ul", {class: "points"}, n.skipped.map(s => h("li", null, `${s.name}: ${s.why}`)))),
    byName.length > 0 && h("div", {class: "part"}, h("h3", null, "Same name in Home Assistant"), h("p", {class: "quiet"}, "Untick any that are another lamp."),
      byName.map(m => h("label", {class: "tick"}, h("input", {type: "checkbox", k: `m-${at}-${m.light}`, checked: !n.off.has(m.light),
        onchange: e => { n.off[e.target.checked ? "delete" : "add"](m.light); }}), h("span", null, `${m.lightName}: number ${m.number}`,
          m.joins && h("small", null, `Only if it is the same lamp as ${m.joins}.`))))),
    byNumber.length > 0 && h("div", {class: "part"}, h("h3", null, "Same number in Home Assistant"), h("ul", {class: "points"}, byNumber.map(m =>
      h("li", null, `Number ${m.number} is ${m.lightName}`)))),
    h("button", {type: "button", class: "primary short", k: `save-${at}`, disabled: now.busy, onclick: () => save(n, at, ctx)}, added || n.take.size || !n.target.id ? "Save" : "Save, no new lamps"));
}

// One lamp of the export that does not simply fit in. What is saved stays unless the user says otherwise.
function decision(n, at, d, ctx) {
  const theirs = n.lamps.find(l => l.number === d.number), FIELDS = {name: "the name", type: "the kind of lamp", groups: "the groups"};
  const [why, keep, take] = {
    doubt: ["Maybe another lamp's number.", `Leave out ${theirs.name}`, `Add ${theirs.name}`],
    changed: [`Same lamp. Different: ${d.fields.map(f => FIELDS[f]).join(", ")}.`, `Keep ${d.saved}`, `Use the export: ${theirs.name}`],
    other: ["Another lamp has this number.", `Keep ${d.saved}, leave out ${theirs.name}`, `Replace ${d.saved} with ${theirs.name}`],
    moved: [`This lamp has number ${d.savedNumber} here.`, `Keep number ${d.savedNumber}: ${d.saved}`, `Use number ${d.number}: ${theirs.name}`],
    removed: [d.savedNumber === d.number ? `${d.saved} may still have this number.` : `Off the list, with number ${d.savedNumber}.`, `Leave out ${theirs.name}`, `Add ${theirs.name}`]}[d.kind];
  const EFFECTS = {replaced: (at, name) => `${name} leaves the list.`, unlisted: (at, name) => `Number ${at} is no longer reserved for ${name}.`,
    reserved: (at, name) => `Number ${at} (${name}) stays reserved.`, doubt: at => `Number ${at} stays in doubt.`};
  const pick = (yes, text) => h("label", {class: "tick"}, h("input", {type: "radio", name: `d-${at}-${d.number}`, k: `d-${at}-${d.number}-${yes}`, checked: n.take.has(d.number) === yes,
    onchange: () => { n.take[yes ? "add" : "delete"](d.number); ctx.render(); }}), h("span", null, text,
      (yes ? d.theirAbout : d.savedAbout) && h("small", null, yes ? d.theirAbout : d.savedAbout), yes && d.effects.map(([what, at, name]) => h("small", null, EFFECTS[what](at, name)))));
  return h("div", {class: "part", role: "group", "aria-label": `Number ${d.number}`}, h("h3", null, `Number ${d.number}`), h("p", {class: "caution"}, icon("warn"), h("span", null, why)),
    pick(false, keep), pick(true, take));
}
