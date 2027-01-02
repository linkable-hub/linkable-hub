// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Pairs one lamp through a bridge: search, pick one, confirm, see how it went.
import {h, choose, confirmFirst, dialog, icon, lampNumber} from "./util.js";
import {count} from "./text.js";
import {card, rows, topBar} from "./parts.js";
import {removedLights} from "./add.js";
import {setupLine} from "./setup.js";
import {showBlock, troubleCard} from "./networks.js";

const NEW = "new";
const form = {bridge: null, network: null, chosen: false, newName: "", number: "", pick: null, name: "", session: null, busy: false};

const PROBLEM = {actions: "not ready yet", cannot: "can't pair lamps here", offline: "offline", apart: "add the bridge it is linked to first", busy: "already searching or pairing"};

// The bridge and the network that are chosen when the page opens the next time.
export const startWith = (bridge, network) => Object.assign(form, {bridge, network, chosen: true, newName: "", number: ""});

export const YOURS = "Is it yours? Turn your lamp off and search again. If it's still listed, it isn't.";
export const LOSES = "If BRMesh has it, that app loses it.";

export function ending(s) {
  const n = s.number;
  if (s.state === "stopped") return s.why === "search" ? ["Search stopped", "No lamp was changed."] : ["Pairing stopped", "Nothing changed."];
  if (s.state === "done") return ["Paired", `Number ${n}`];
  if (s.state === "unknown") return ["Maybe paired", {
    wait: `The lamp did not confirm number ${n}.`,
    stopped: `Stopped while getting number ${n}.`,
    resumed: "The app restarted.",
    connection: "The connection was lost.",
    lost: "The bridge can't say how it ended."}[s.why] || "No clear answer."];
  return [s.lamps.length ? "Not paired" : "Search did not start", {
    silent: "No answer. Is the bridge online?",
    refused: `The bridge refused: number ${n} is taken, or it is busy.`,
    connection: "No connection to Home Assistant. Nothing changed.",
    name: `The bridge did not take the name “${s.name}”.`,
    quiet: "No answer. Nothing changed."}[s.why] || "Nothing changed."];
}

export function pairPage(ctx, _, back = "#/lights") {
  const {view, act, render} = ctx, {bridges, session: s} = view.pair, top = topBar("Add light", {back});
  if (s?.id !== form.session) Object.assign(form, {session: s?.id ?? null, pick: null, name: "", ...(s && {number: String(s.number)})});
  if (s?.network && form.network === NEW) Object.assign(form, {network: s.network, chosen: true, newName: ""});     // it was made for the lamp
  const send = async (path, data, atOnce) => {
    if (form.busy && !atOnce) return null;
    form.busy = !atOnce || form.busy;
    render();
    const answer = await act.call(path, data, atOnce);
    if (!atOnce) form.busy = false;
    render();
    return answer;
  };
  const end = {session: s?.id, state: s?.state};      // the state too: a page that is behind stops nothing
  const stop = text => h("div", {class: "stop"}, h("button", {type: "button", class: "big", k: "stop", disabled: s.stopping, onclick: () => send("pair/stop", end, true)},
    icon("stop"), s.stopping ? "Stopping…" : text));

  if (s?.move) return {top, body: h("div", {class: "page"}, card(null, h("div", {class: "head"}, icon("key"),
    h("div", null, h("h2", null, `${s.name} is changing keys`), h("p", null, `Network ${s.networkName}`))),
    h("p", null, "Finish this lamp first."),
    h("a", {class: "primary", href: `#/rekey/${s.network}`, k: "rekey"}, "Continue")))};
  if (view.networksProblem && !s) return {top, body: h("div", {class: "page"}, troubleCard(ctx))};
  if (!s) return {top, body: h("div", {class: "page"}, setup(ctx, bridges, send), other(ctx))};
  const where = `${s.bridgeName}, network ${s.networkName}`;
  if (s.state === "joining") return {top, foot: stop("Stop"), body: h("div", {class: "page"}, card(null, h("div", {class: "head"}, icon("refresh"),
    h("div", null, h("h2", null, `Pairing ${s.name}`), h("p", null, where))), h("p", null, "Turn it on. Leave it on.")))};
  if (s.state === "searching" || s.state === "found") return {top, foot: s.state === "searching" && stop("Stop the search"), body: h("div", {class: "page"}, results(ctx, s, where, send))};

  const [title, text] = ending(s);
  const again = h("button", {type: "button", class: "primary", k: "again", disabled: form.busy, onclick: () => { form.number = s.state === "unknown" ? String(s.number) : ""; send("pair/stop", end); }},
    s.state === "done" ? "Pair another lamp" : "Try again");
  const good = s.state === "done", light = s.why !== "unsaved" && s.light;
  return {top, body: h("div", {class: "page"},
    card(null, h("div", {class: "head"}, icon(good ? "check" : s.state === "stopped" ? "stop" : "warn"), h("div", null, h("h2", null, title), h("p", null, where))), !good && h("p", null, text),
      good && rows([["Name", s.name], ["Lamp number", String(s.number)]]),
      s.why === "unsaved" && h("p", {class: "caution between"}, icon("warn"), `The app could not save it. Write down the number: ${s.number}.`),
      s.state === "unknown" && h("p", {class: "between"}, `To be sure, reset the lamp and pair it again with number ${s.number}.`),
      !good && again),
    good && light && card(null, h("p", null, `The bridge restarts. Then “${light}” is under Lights.`), h("a", {class: "primary", href: "#/lights", k: "lights"}, "Lights")),
    good && !light && card(null, h("h2", null, "One step is left"), h("p", null, "Add it in ESPHome, then flash the bridge."), s.why !== "unsaved" && h("button", {type: "button", class: "primary", k: "block", onclick: () => showBlock(act, s.network, s.number)}, "Lines for ESPHome")),
    good && h("button", {type: "button", class: "outlined", k: "again", disabled: form.busy, onclick: () => { form.number = ""; send("pair/stop", end); }}, "Pair another lamp"))};
}

// A number that a lamp in another network has, and nobody knows whether this bridge reaches that lamp. It may be in another house.
function elsewhere(view, bridge, own, number) {
  const names = (bridge?.elsewhere[number] || []).filter(id => !own.includes(id)).map(id => view.networks.find(n => n.id === id)?.name).filter(Boolean);
  return names.length > 0 && h("p", {class: "caution between"}, icon("warn"),
    `Number ${number} is also used in ${names.join(", ")}. If this bridge reaches that lamp, choose another number.`);
}

// How to reset a lamp, for those who need it.
const missing = () => h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "missing", onclick: () => {
  const node = dialog("Lamp doesn't show up?", h("ul", {class: "points"}, ["Delete it in the BRMesh app. Close the app.", "Bring it close to the bridge.", "Turn it on only after the search starts."].map(t => h("li", null, t))),
    h("div", {class: "dialog-end"}, h("button", {type: "button", class: "plain", autofocus: true, onclick: () => node.close()}, "Close")));
}}, "Lamp doesn't show up?"));

// What is no new lamp.
const other = ctx => [removedLights(ctx), h("p", {class: "quiet other"}, "Already in BRMesh?", h("a", {class: "plain", href: "#/import", k: "import"}, "Import"))];

function setup(ctx, bridges, send) {
  const {view, render} = ctx;
  const able = bridges.filter(b => !b.problem), busy = bridges.filter(b => b.problem === "busy");
  if (!able.some(b => b.id === form.bridge)) form.bridge = able.length === 1 ? able[0].id : null;
  const networks = view.networks;
  if (!form.chosen || (form.network !== NEW && !networks.some(n => n.id === form.network))) form.network = networks.length === 1 ? networks[0].id : networks.length ? null : NEW;
  const bridge = bridges.find(b => b.id === form.bridge), network = networks.find(n => n.id === form.network);
  const used = new Set([...(bridge?.used || []), ...(network ? [...network.lamps.map(l => l.number), ...network.unsure, ...network.removed.map(l => l.number)] : [])]);
  let free = 1;
  while (used.has(free) || bridge?.elsewhere[free]) free++;
  if (form.number === "" && bridge && free < 256) form.number = String(free);
  const number = lampNumber(form.number), valid = number !== null;
  // A number whose pairing had no clear end may be tried again; the add-on checks that it is the same lamp.
  const taken = valid && used.has(number) && !network?.unsure.includes(number);
  const pick = (title, options, current, name) => choose(title, options, current, value => { form[name] = value; form.chosen = true; form.number = ""; render(); });
  if (!able.length && !busy.length && bridges.some(b => b.problem === "nokey"))          // nothing to fill in before that
    return [card({k: "setup"}, bridges.filter(b => b.problem === "nokey").map(b => setupLine(b, ctx, true)))];
  const line = (label, text, go) => h("button", {type: "button", class: "option", k: `set-${label}`, onclick: go}, h("span", {class: "grow"}, h("small", null, label), text), icon("down"));
  return [
    busy.map(b => card({class: "card note"}, icon("warn"), h("div", null, h("p", null, `${b.name} is busy pairing.`),
      h("button", {type: "button", class: "outlined between", k: `end-${b.id}`, onclick: () => send("pair/end", {bridge: b.id}, true)}, "Stop it")))),
    card({k: "setup"},
      line("Bridge", bridge ? bridge.name : able.length ? "Choose a bridge" : "No bridge can pair", () => choose("Bridge",
        able.map(b => [b.id, b.name]), form.bridge, id => { form.bridge = id; form.number = ""; render(); })),
      bridges.filter(b => b.problem && b.problem !== "busy").map(b => b.problem === "nokey" ? setupLine(b, ctx, true) : h("p", {class: "quiet"}, `${b.name}: ${PROBLEM[b.problem]}.`)),
      line("The bridge's network", network ? network.name : form.network === NEW ? "A new network" : "Choose a network", () => pick("The bridge's network",
        [...networks.map(n => [n.id, n.name]), [NEW, "A new network", "Its key is not saved here"]], form.network, "network")),
      form.network === NEW && h("label", {class: "field"}, "Name of the network", h("input", {type: "text", maxlength: 64, k: "new-name", value: form.newName, oninput: e => { form.newName = e.target.value; render(); }})),
      h("label", {class: "field"}, "Lamp number (1-255)", h("input", {type: "text", inputmode: "numeric", maxlength: 3, k: "number", value: form.number,
        oninput: e => { form.number = e.target.value.trim(); render(); }})),
      taken && h("p", {class: "bad"}, "In use. Try another."),
      !taken && elsewhere(view, bridge, [form.network], number),
      bridge?.unnumbered > 0 && h("p", {class: "caution between"}, icon("warn"), `${count(bridge.unnumbered, "light")} ${bridge.unnumbered === 1 ? "has" : "have"} no number here. Make sure this one is free.`),
      h("p", {class: "between"}, "Turn the lamp off."),
      h("button", {type: "button", class: "primary", k: "search", disabled: form.busy || !bridge || !form.network || !valid || taken || (form.network === NEW && !form.newName.trim()),
        onclick: () => send("pair/search", {bridge: form.bridge, network: form.network === NEW ? null : form.network, newNetwork: form.network === NEW ? form.newName : "", number})
          .then(answer => { if (answer) form.chosen = true; })}, icon("search"), "Search"),
      missing())];
}

function results({view, act, render}, s, where, send) {
  const network = view.networks.find(n => n.id === s.network), bridge = view.pair.bridges.find(b => b.id === s.bridge);
  const picked = s.lamps.find(l => l.handle === form.pick), over = s.state === "found";
  const number = lampNumber(form.number), valid = number !== null;
  const own = [...(picked?.tried || []), ...(picked?.known || []), ...(picked?.removed || [])].some(t => t.id === s.network && t.number === number);     // a lamp may keep its number
  const taken = !own && [...(bridge?.used || []), ...(network ? [...network.lamps.map(l => l.number), ...network.unsure, ...network.removed.map(l => l.number)] : [])].includes(number);
  const kind = l => l.typeText || `Kind not known (${l.type})`;
  const go = again => send("pair/join", {session: s.id, lamp: picked.handle, number, name: form.name, again});
  const second = () => confirmFirst("Lamp in use", [
    ...picked.known.map(k => `Saved as ${k.name}, number ${k.number}, in ${k.network}.`),
    `It leaves that place and gets number ${number}.`], "Pair it anyway", () => go(true), true);
  const pair = () => confirmFirst(`Pair “${form.name.trim()}” as number ${number}?`, [
    `${kind(picked)}, ID ending in ${picked.end}.`, YOURS,
    LOSES,
    "Turn the lamp off, confirm, then turn it on."], "Pair this lamp", () => picked.known.length ? second() : go(false));
  return [
    card(null, h("div", {class: "head"}, icon("search"), h("div", null, h("h2", null, over ? count(s.lamps.length, "lamp") + " found" : "Searching"), h("p", null, where))),
      h("p", null, !over ? "Turn the lamp on now." : s.lamps.length ? "Pick your lamp." : s.heard ? "Found a lamp this bridge can't pair. Try updating the bridge." : "No lamp answered."),
      over && h("button", {type: "button", class: "outlined between", k: "new-search", disabled: form.busy, onclick: () => send("pair/stop", {session: s.id, state: s.state})}, "Search again"),
      !s.lamps.length && missing()),
    s.lamps.length > 0 && card({class: "card note"}, icon("warn"), h("p", null, YOURS)),
    s.lamps.map(l => h("button", {type: "button", class: "card found", k: `l-${l.handle}`, "aria-pressed": String(l.handle === form.pick), onclick: () => { form.pick = l.handle; render(); }},
      h("span", {class: "badge dark"}, icon("bulb")), h("div", null, h("b", null, kind(l)), h("small", null, `ID ending in ${l.end}`),
        l.known.map(k => h("span", {class: "caution"}, icon("warn"), `In use: ${k.name}, number ${k.number}, ${k.network}`)),
        l.removed.map(t => h("small", null, `Had number ${t.number} in ${t.network}: ${t.name}`)),
        l.tried.map(t => h("small", null, `Tried before with number ${t.number} in ${t.network}`))), icon("right"))),
    picked && card(null, h("h2", null, "Your lamp"), h("p", {class: "quiet"}, `${kind(picked)}, ID ending in ${picked.end}`),
      h("label", {class: "field"}, "Name", h("input", {type: "text", maxlength: 64, k: "lamp-name", value: form.name, oninput: e => { form.name = e.target.value; render(); }})),
      h("label", {class: "field"}, "Lamp number (1-255)", h("input", {type: "text", inputmode: "numeric", maxlength: 3, k: "lamp-number", value: form.number,
        oninput: e => { form.number = e.target.value.trim(); render(); }})),
      taken && h("p", {class: "bad"}, "In use. Try another."),
      !taken && elsewhere(view, bridge, [s.network, ...[...picked.known, ...picked.tried, ...picked.removed].filter(t => t.number === number).map(t => t.id)], number),
      h("button", {type: "button", class: "primary", k: "pair", disabled: form.busy || !valid || taken || !form.name.trim(), onclick: pair}, "Pair this lamp"))];
}
