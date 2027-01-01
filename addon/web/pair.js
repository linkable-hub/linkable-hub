// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Pairs one lamp through a bridge: search, pick one, confirm, see how it went.
import {h, choose, confirmFirst, icon, lampNumber} from "./util.js";
import {count} from "./text.js";
import {card, rows, topBar} from "./parts.js";
import {showBlock, troubleCard} from "./networks.js";

const NEW = "new";
const form = {bridge: null, network: null, chosen: false, newName: "", number: "", pick: null, name: "", session: null, busy: false};

const PROBLEM = {actions: "The add-on does not know this bridge's actions yet", cannot: "This bridge has no pairing for this page", offline: "Offline",
  apart: "It is linked to a bridge that is not added here. Add your other bridges first",
  busy: "Searching or pairing already"};

export function ending(s) {
  const n = s.number;
  if (s.state === "stopped") return s.why === "search" ? ["Search stopped", "No lamp was changed."] : ["Pairing stopped", "The lamp had not joined yet. Nothing has changed."];
  if (s.state === "done") return ["Paired", `The bridge heard the lamp under number ${n}.`];
  if (s.state === "unknown") return ["No clear end", {
    wait: `The lamp was offered number ${n}, but the bridge did not hear from it afterwards. It may be paired or not.`,
    stopped: `The lamp was offered number ${n} before you stopped. It may be paired or not.`,
    resumed: "The add-on was restarted in the middle. Nobody can say if the lamp is paired.",
    connection: "The connection was lost in the middle. Nobody can say if the lamp is paired.",
    lost: "The bridge lost its list in the middle, for example by a restart. Nobody can say if the lamp is paired."}[s.why] || "Nobody can say if the lamp is paired."];
  return [s.lamps.length ? "Not paired" : "The search did not start", {
    silent: "The bridge did not react. Check that it is online, then try again.",
    refused: `The bridge refused. It does that if it already has a lamp with number ${n}, or if it is busy with another scan.`,
    connection: "Home Assistant could not be reached. Nothing has changed.",
    quiet: "The lamp did not answer this time. Nothing has changed."}[s.why] || "Nothing has changed."];
}

export function pairPage(ctx) {
  const {view, act, render} = ctx, {bridges, session: s} = view.pair, top = topBar("Pair a lamp", {back: "#/networks"});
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
    h("div", null, h("h2", null, `${s.name} is getting another key`), h("p", null, `Network ${s.networkName}`))),
    h("p", null, "Only one lamp can be paired at a time. Finish this one first."),
    h("a", {class: "primary", href: `#/rekey/${s.network}`, k: "rekey"}, "Go on with it")))};
  if (view.networksProblem && !s) return {top, body: h("div", {class: "page"}, troubleCard(ctx))};
  if (!s) return {top, body: h("div", {class: "page"}, setup(ctx, bridges, send))};
  const where = `${s.bridgeName}, network ${s.networkName}`;
  if (s.state === "joining") return {top, foot: stop("Stop"), body: h("div", {class: "page"}, card(null, h("div", {class: "head"}, icon("refresh"),
    h("div", null, h("h2", null, `Pairing ${s.name}`), h("p", null, where))), h("p", null, `The lamp gets number ${s.number}. This takes up to one minute. Switch the lamp on now and leave it on.`)))};
  if (s.state === "searching" || s.state === "found") return {top, foot: s.state === "searching" && stop("Stop the search"), body: h("div", {class: "page"}, results(ctx, s, where, send))};

  const [title, text] = ending(s);
  const again = h("button", {type: "button", class: "primary", k: "again", disabled: form.busy, onclick: () => { form.number = s.state === "unknown" ? String(s.number) : ""; send("pair/stop", end); }},
    s.state === "done" ? "Pair another lamp" : "Try again");
  const good = s.state === "done";
  return {top, body: h("div", {class: "page"},
    card(null, h("div", {class: "head"}, icon(good ? "check" : s.state === "stopped" ? "stop" : "warn"), h("div", null, h("h2", null, title), h("p", null, where))), h("p", null, text),
      good && rows([["Name", s.name], ["Lamp number", String(s.number)]]),
      s.why === "unsaved" && h("p", {class: "caution between"}, icon("warn"), `This could not be saved in the add-on. Write down the number: ${s.number}.`),
      s.state === "unknown" && h("p", {class: "between"}, `${s.why === "unsaved" ? "" : `The add-on keeps number ${s.number} for this lamp. `}To be sure, reset the lamp and pair it again with the same number.`),
      !good && again),
    good && card(null, h("h2", null, "One step is left"), h("p", null, "The ESP32 bridge can pair a lamp, but it only shows lamps that are in its configuration. Add this lamp there and flash the bridge. "
      + "After that it appears in Home Assistant."), s.why !== "unsaved" && h("button", {type: "button", class: "primary", k: "block", onclick: () => showBlock(act, s.network, s.number)}, "Block for ESPHome")),
    good && h("button", {type: "button", class: "outlined", k: "again", disabled: form.busy, onclick: () => { form.number = ""; send("pair/stop", end); }}, "Pair another lamp"))};
}

// A number that a lamp in another network has, and nobody knows whether this bridge reaches that lamp. It may be in another house.
function elsewhere(view, bridge, own, number) {
  const names = (bridge?.elsewhere[number] || []).filter(id => !own.includes(id)).map(id => view.networks.find(n => n.id === id)?.name).filter(Boolean);
  return names.length > 0 && h("p", {class: "caution between"}, icon("warn"),
    `Number ${number} is also in use in the network ${names.join(", ")}. If this bridge reaches that lamp too, choose another number.`);
}

function setup({view, render}, bridges, send) {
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
  const line = (label, text, go) => h("button", {type: "button", class: "option", k: `set-${label}`, onclick: go}, h("span", {class: "grow"}, h("small", null, label), text), icon("down"));
  return [
    card(null, h("h2", null, "Before you start"), h("ol", {class: "points between"},
      h("li", null, "Pick a lamp that is close to the bridge."),
      h("li", null, "Reset it: delete the lamp in the BRMesh app, then turn its power off and leave it off. A new lamp needs no reset."),
      h("li", null, "Close the BRMesh app, so that it does not answer the lamp first."))),
    busy.map(b => card({class: "card note"}, icon("warn"), h("div", null, h("p", null, `${b.name} is searching or pairing already. That was not started from this page.`),
      h("button", {type: "button", class: "outlined between", k: `end-${b.id}`, onclick: () => send("pair/end", {bridge: b.id}, true)}, "Stop it")))),
    card(null, h("h2", null, "Search"),
      line("Bridge", bridge ? bridge.name : able.length ? "Choose a bridge" : "No bridge can pair right now", () => choose("Bridge",
        able.map(b => [b.id, b.name]), form.bridge, id => { form.bridge = id; form.number = ""; render(); })),
      bridges.filter(b => b.problem && b.problem !== "busy").map(b => h("p", {class: "quiet"}, `${b.name}: ${PROBLEM[b.problem]}.`)),
      line("Network", network ? network.name : form.network === NEW ? "A new network" : "Choose a network", () => pick("Network",
        [...networks.map(n => [n.id, n.name]), [NEW, "A new network", "The add-on does not learn its key."]], form.network, "network")),
      h("p", {class: "quiet"}, "Choose the network whose key this bridge uses. The add-on cannot check that."),
      form.network === NEW && h("label", {class: "field"}, "Name of the network", h("input", {type: "text", maxlength: 64, k: "new-name", value: form.newName, oninput: e => { form.newName = e.target.value; render(); }})),
      h("label", {class: "field"}, "Lamp number, from 1 to 255", h("input", {type: "text", inputmode: "numeric", maxlength: 3, k: "number", value: form.number,
        oninput: e => { form.number = e.target.value.trim(); render(); }})),
      taken && h("p", {class: "bad"}, "This number is in use. Choose a free one."),
      !taken && elsewhere(view, bridge, [form.network], number),
      bridge?.unnumbered > 0 && h("p", {class: "caution between"}, icon("warn"), `${count(bridge.unnumbered, "light")} of this bridge ${bridge.unnumbered === 1 ? "has" : "have"} no lamp number here. Make sure that this number is free.`),
      h("button", {type: "button", class: "primary", k: "search", disabled: form.busy || !bridge || !form.network || !valid || taken || (form.network === NEW && !form.newName.trim()),
        onclick: () => send("pair/search", {bridge: form.bridge, network: form.network === NEW ? null : form.network, newNetwork: form.network === NEW ? form.newName : "", number})
          .then(answer => { if (answer) form.chosen = true; })}, icon("search"), "Search"),
      h("p", {class: "quiet between"}, "A search pairs nothing. It only lists the lamps that answer."))];
}

function results({view, act, render}, s, where, send) {
  const network = view.networks.find(n => n.id === s.network), bridge = view.pair.bridges.find(b => b.id === s.bridge);
  const picked = s.lamps.find(l => l.handle === form.pick), over = s.state === "found";
  const number = lampNumber(form.number), valid = number !== null;
  const own = [...(picked?.tried || []), ...(picked?.known || []), ...(picked?.removed || [])].some(t => t.id === s.network && t.number === number);     // a lamp may keep its number
  const taken = !own && [...(bridge?.used || []), ...(network ? [...network.lamps.map(l => l.number), ...network.unsure, ...network.removed.map(l => l.number)] : [])].includes(number);
  const kind = l => l.typeText || `Kind not known (${l.type})`;
  const go = again => send("pair/join", {session: s.id, lamp: picked.handle, number, name: form.name, again});
  const second = () => confirmFirst("This lamp is in use", [
    ...picked.known.map(k => `It is saved as ${k.name}, number ${k.number}, in the network ${k.network}.`),
    `If you go on, it leaves that place and gets number ${number}.`], "Pair it anyway", () => go(true), true);
  const pair = () => confirmFirst(`Pair “${form.name.trim()}”?`, [
    `It gets number ${number} from ${s.bridgeName}, in the network ${s.networkName}.`,
    `Is it yours? It is this one: ${kind(picked)}, ID ending in ${picked.end}. It could be a neighbor's lamp, or one already in use.`,
    "Not sure? Cancel, turn your lamp off and search again. If the lamp is still in the list, it is not yours.",
    "Turn the lamp off now. Switch it on after you confirm: it may answer only for a short time.",
    "The BRMesh app loses this lamp.",
    "There is no tested way back yet."], "Pair this lamp", () => picked.known.length ? second() : go(false));
  return [
    card(null, h("div", {class: "head"}, icon("search"), h("div", null, h("h2", null, over ? count(s.lamps.length, "lamp") + " found" : "Searching"), h("p", null, where))),
      h("p", null, !over ? "Switch the lamp on now. The search takes up to one minute, and you can pick a lamp as soon as it is in the list."
        : s.lamps.length ? "Pick the lamp you want to pair." : s.heard
          ? "The bridge heard an answer, but it does not say from which lamp. Its firmware may be too old for this page. Or it is a lamp that the bridge cannot pair."
          : "No lamp answered. Reset the lamp, bring it closer to the bridge and search again."),
      over && h("button", {type: "button", class: "outlined between", k: "new-search", disabled: form.busy, onclick: () => send("pair/stop", {session: s.id, state: s.state})}, "Search again")),
    s.lamps.length > 0 && card({class: "card note"}, icon("warn"), h("p", null, "A lamp in this list can be a neighbor's, or one already in use. "
      + "To check, turn your lamp off and search again: a lamp that is still in the list is not yours.")),
    s.lamps.map(l => h("button", {type: "button", class: "card found", k: `l-${l.handle}`, "aria-pressed": String(l.handle === form.pick), onclick: () => { form.pick = l.handle; render(); }},
      h("span", {class: "badge dark"}, icon("bulb")), h("div", null, h("b", null, kind(l)), h("small", null, `ID ending in ${l.end}`),
        l.known.map(k => h("span", {class: "caution"}, icon("warn"), `In use: ${k.name}, number ${k.number}, ${k.network}`)),
        l.removed.map(t => h("small", null, `Had number ${t.number} in ${t.network}: ${t.name}`)),
        l.tried.map(t => h("small", null, `Tried before with number ${t.number} in ${t.network}`))), icon("right"))),
    picked && card(null, h("h2", null, "The lamp you picked"), h("p", {class: "quiet"}, `${kind(picked)}, ID ending in ${picked.end}`),
      h("label", {class: "field"}, "Name", h("input", {type: "text", maxlength: 64, k: "lamp-name", value: form.name, oninput: e => { form.name = e.target.value; render(); }})),
      h("label", {class: "field"}, "Lamp number, from 1 to 255", h("input", {type: "text", inputmode: "numeric", maxlength: 3, k: "lamp-number", value: form.number,
        oninput: e => { form.number = e.target.value.trim(); render(); }})),
      taken && h("p", {class: "bad"}, "This number is in use. Choose a free one."),
      !taken && elsewhere(view, bridge, [s.network, ...[...picked.known, ...picked.tried, ...picked.removed].filter(t => t.number === number).map(t => t.id)], number),
      h("button", {type: "button", class: "primary", k: "pair", disabled: form.busy || !valid || taken || !form.name.trim(), onclick: pair}, "Pair this lamp"))];
}
