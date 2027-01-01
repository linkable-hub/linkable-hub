// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Gives a network another key, one lamp after the other. The page never sees a key: the two files with one go straight into the download.
import {h, choose, confirmFirst, dialog, icon, showText, toast} from "./util.js";
import {count} from "./text.js";
import {card, topBar} from "./parts.js";
import {download, saveFile} from "./export.js";
import {ending} from "./pair.js";
import {troubleCard} from "./networks.js";

const fresh = () => ({network: null, busy: null, ticks: new Map(), more: false, history: false});
let form = fresh();
export function forgetRekey() { form = fresh(); }

const DONE = ["arrived", "said"];
const LAMP = {arrived: "good", said: "good", tried: "fair", unclear: "fair", noted: "fair", waiting: "quiet"};
const BRIDGE = {ready: ["Up to date", "good"], done: ["Finished", "good"], out: ["Left out", "quiet"], behind: ["Not up to date", "fair"], lost: ["Does not have the keys it needs", "bad"],
  found: ["Not added", "bad"], gone: ["Not in Home Assistant any more", "bad"], actions: ["Actions not known yet", "fair"], cannot: ["Firmware cannot change keys. Update it.", "bad"], offline: ["Offline", "bad"],
  silent: ["Does not say which keys it has", "fair"], full: ["Has four keys already, more do not fit", "bad"], number: ["Has used up its key numbers", "bad"]};
const WHY = {removed: "off the list", unsure: "a number in doubt", light: "a light in Home Assistant that is not in this network"};

const SLOW = {works: "The add-on is still talking to your bridges. It goes on if you close this page.",
  waits: "An earlier step ended without a clear answer from a bridge, or the add-on was restarted. Old messages may still arrive there and look like a new answer. "
    + "So the add-on waits up to three minutes, then it goes on by itself, also if you close this page."};

const there = n => n.lamps.filter(l => DONE.includes(n.change.lamps[l.number])).length;
export const moved = n => `${there(n)} of ${count(n.lamps.length, "lamp")} ${n.change.back ? "on the old key" : "on the new key"}`;

export function rekeyPage(ctx, id) {
  const {view, act, render} = ctx, n = view.networks.find(x => x.id === id), top = topBar("Change the key", {back: n ? `#/network/${id}` : "#/networks"});
  const slow = SLOW[n?.change?.slow];
  const page = (...cards) => ({top, body: h("div", {class: "page"}, slow && card(null, h("h2", null, "Still working"), h("p", {role: "status"}, slow)), cards)});
  if (view.networksProblem) return page(troubleCard(ctx));
  if (!n) return {top, body: h("p", {class: "empty"}, "This network is not there any more.")};
  if (form.network !== id) form = {...fresh(), network: id};
  // what: the name of the step, for the button that shows it. One step at a time.
  const send = async (what, path, data = {}) => {
    if (form.busy) return null;
    const mine = form;
    form.busy = what;
    render();
    const answer = await act.step(path, {network: id, ...data});
    mine.busy = null;
    render();
    return answer;
  };
  const c = {...ctx, n, id, send, off: form.busy !== null || n.change?.working};
  if (!n.change) return page(h("p", {class: "quiet"}, n.name), n.flash.length ? lastStep(c) : start(c));
  const change = n.change, given = change.bridges.length > 0, s = view.pair.session;
  if (change.ending) return page(ends(c));
  if (!change.backup) return page(copy(c), given ? null : cancel(c));
  if (!given) return page(!change.own && imported(), give(c), change.own && cancel(c));
  const mine = s?.move && s.network === id;
  const head = card(null, h("div", {class: "head"}, icon("key"), h("div", null, h("h2", null, moved(n)), h("p", null, n.name))),
    h("p", null, change.back ? "The lamps are going back to the old key. The others keep working with the new one until you move them."
      : there(n) === n.lamps.length ? "All lamps of the list have moved." : "The other lamps keep working with the old key. You can stop here at any time and go on another day."));
  if (mine) {
    const step = session(c, s);
    return {...page(head, step.cards), foot: step.foot};
  }
  return page(head, !change.fresh && newer(c), lamps(c, s), bridges(c), finish(c), turn(c));
}

const button = (c, k, text, onclick, more) => h("button", {type: "button", class: "primary", k, disabled: c.off, onclick, ...more}, text);

// -- before it begins ------------------------------------------------------------------------------------------------------

function start(c) {
  const {n, view, send} = c, able = view.keyBridges.some(b => !b.problem);
  if (!n.key) return card(null, h("p", null, "The add-on does not know the key of this network, so it cannot change it. Import the network with its key first."),
    h("a", {class: "tonal between", href: "#/import", k: "import"}, "Import"));
  return [
    card(null, h("h2", null, "When you need this"), h("p", null, "If somebody has seen your key, for example because an export or a configuration was posted. "
      + "Whoever has the key and is near your home can control your lamps, until every lamp has a new one.")),
    card(null, h("h2", null, "What happens"), h("ul", {class: "points between"},
      h("li", null, `Every lamp has to be reset and paired again, one at a time. You have ${count(n.lamps.length, "lamp")}. Allow about five minutes for each.`),
      h("li", null, "The lamps that wait keep working with the old key. You can stop at any time and go on another day."),
      h("li", null, "Each lamp keeps its number, its name and its light in Home Assistant."),
      h("li", null, "The BRMesh app loses every lamp that you move. There is no tested way to get one back into the app."),
      h("li", null, "Groups that are stored in the lamps are lost. Group lights of a bridge work again after a change in its configuration. The documentation says which."),
      h("li", null, "At the end you put the new key into the configuration of your ESP32 bridge and flash it. You get a file for that."))),
    card(null, h("h2", null, "Begin"), h("p", null, "The add-on makes a random key and keeps it to itself. Nothing is sent yet."),
      !able && h("p", {class: "caution between"}, icon("warn"), view.keyBridges.length ? "None of your bridges can change keys right now." : "This needs an ESP32 bridge."),
      !able && view.keyBridges.map(b => h("p", {class: "quiet"}, `${b.name}: ${BRIDGE[b.problem][0]}`)),
      button(c, "start", "Make a new key", () => send("start", "rekey/start"), {disabled: c.off || !able}))];
}

const cancel = c => card(null, h("h2", null, "Not now?"), h("p", {class: "quiet"}, "No lamp and no bridge has the new key yet. You can throw it away."),
  h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "cancel", disabled: c.off, onclick: async () => {
    if (await c.send("turn", "rekey/turn", {back: true})) toast("The new key is gone. Nothing has changed.");
  }}, "Throw the new key away")));

const imported = () => card(null, h("h2", null, "From a file"), h("p", null, "This change was begun before, and the file may be older than your lamps. So the add-on finds out again: "
  + "give the key to your bridges below. One that has it already keeps it. Then check each lamp."),
  h("p", {class: "quiet between"}, "The new key cannot be thrown away here, because lamps may have it. If you do not want this any more, remove the network. The file still has it."));

const saveBoth = c => confirmFirst("Save the file with both keys?", ["Whoever has this file can control your lamps. Treat it like a password.",
  "This file has no password. Do not send it to anyone or post it."], "Save the file", async () => {
  const answer = await c.send("copy", "networks/export", {network: undefined, networks: [c.id], keys: true, password: null});
  if (answer) { download(answer); toast("The file is ready. Your browser saves it."); }
});
const haveIt = c => c.send("filed", "rekey/filed");

const copy = c => card(null, h("h2", null, "Save a copy first"),
  h("p", null, "The file holds the old key and the new one. If something goes wrong with this Home Assistant, only this file can bring your lamps back."),
  c.n.change.made ? [h("p", {class: "between"}, "Do you have the file? Look in your downloads."), button(c, "filed", "Yes, I have the file", () => haveIt(c)),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "copy", disabled: c.off, onclick: () => saveBoth(c)}, "Save it again"))]
    : [button(c, "copy", "Save the file", () => saveBoth(c)), h("div", {class: "links"}, h("a", {class: "plain", href: "#/export", k: "export"}, "With a password"))]);

// Not in the way: the older file still has both keys, only not what has happened since.
const newer = c => card(null, h("p", {class: "quiet"}, c.n.change.made ? "Do you have the new file? Then you can delete the older one." : "Your file is older than the last step. It still has both keys. Save a new one when you stop for today."),
  h("div", {class: "links"}, c.n.change.made && h("button", {type: "button", class: "plain", k: "filed", disabled: c.off, onclick: () => haveIt(c)}, "Yes, I have it"),
    h("button", {type: "button", class: "plain", k: "copy", disabled: c.off, onclick: () => saveBoth(c)}, c.n.change.made ? "Save it again" : "Save a new file")));

const RECORDER = "recorder:\n  exclude:\n    event_types:\n      - call_service\n";
const snippet = () => showText("Keep the keys out of the history", ["Add this to Home Assistant's configuration.yaml.", "If you already have a line “recorder:”, do not add a second one: put the rest under it.",
  "Then restart Home Assistant. Leave it in until the key change is over."], RECORDER);

const strange = some => some.length > 0 && h("p", {class: "caution between"}, icon("warn"), `${some.map(b => b.name).join(", ")}: has a key the add-on cannot place: another network, or an older key of this one. `
  + "If lamps of another network have the same numbers as lamps here, this bridge no longer reaches them. If there is one, import it first, then the add-on can check the numbers.");

// Bridges that the user has not added get no key.
const notAdded = n => n.change.apart.map(b => b.sure ? `${b.name} is not added, so it does not get the new key, but lamps of this network were paired there. Add it first.`
  : `${b.name} is not added, so it does not get the new key. Add it first if it has lamps of this network.`);
const toBridges = n => n.change.apart.length > 0 && [warn(notAdded(n)), h("div", {class: "links"}, h("a", {class: "plain", href: "#/bridges", k: "to-bridges"}, "To the bridges"))];

// Which bridges get the new key. known: those that reach lamps of this network are ticked at first.
function give(c, some) {
  const {n, view, send, render} = c, list = view.keyBridges.filter(b => !some || some.includes(b.id));
  const usable = b => !b.problem || b.problem === "full" || b.problem === "number";       // it may have the key already
  const able = list.filter(usable), near = new Set(n.change.missing.map(b => b.id));
  const on = b => form.ticks.get(b.id) ?? (near.has(b.id) || able.length === 1), chosen = able.filter(on);
  const alone = chosen.find(b => b.partner && able.some(p => p.name === b.partner && !chosen.includes(p)));
  const skipped = able.filter(b => near.has(b.id) && !chosen.includes(b));
  return card(null, h("h2", null, "Give the new key to your bridges"),
    h("p", null, "Choose every bridge that controls lamps of this network. Bridges do not tell each other a key, so a linked partner needs it too."),
    list.map(b => !usable(b) ? h("p", {class: "quiet between"}, `${b.name}: ${BRIDGE[b.problem][0]}`) : [
      h("label", {class: "tick"}, h("input", {type: "checkbox", k: `b-${b.id}`, checked: on(b), onchange: e => { form.ticks.set(b.id, e.target.checked); render(); }}),
        h("span", null, b.name, b.partner && h("small", null, `Linked with ${b.partner}`),
        b.problem && h("small", null, `${BRIDGE[b.problem][0]}. This only works if the new key is one of them.`)))]),
    alone && h("p", {class: "caution between"}, icon("warn"), `${alone.name} is linked with ${alone.partner}. Choose both, or the other one cannot reach a lamp that has moved.`),
    !alone && skipped.length > 0 && h("p", {class: "caution between"}, icon("warn"), `${skipped.map(b => b.name).join(", ")}: probably reaches lamps of this network. Without the new key it does not reach a lamp that has moved.`),
    toBridges(n),
    strange(n.change.strange.filter(b => chosen.some(x => x.id === b.id))),
    h("h3", {class: "between"}, "Home Assistant's history"),
    h("p", null, "It keeps the actions that are sent, and the keys are in them. So they would be in its database and in every backup. Leave them out first: change configuration.yaml and restart Home Assistant."),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "snippet", onclick: snippet}, "Show the lines")),
    [["done", "I have done this and restarted Home Assistant"], ["never", "I do not mind that the keys are in the history"]].map(([value, text]) => h("label", {class: "tick"},
      h("input", {type: "radio", name: "history", k: `history-${value}`, checked: form.history === value, onchange: () => { form.history = value; render(); }}), h("span", null, text))),
    button(c, "give", form.busy === "give" ? "Sending… This can take a few minutes." : "Give the new key", () => send("give", "rekey/give",
      {bridges: chosen.map(b => b.id)}).then(answer => { if (answer) form.more = false; }), {disabled: c.off || !chosen.length || !form.history}));
}

// -- one lamp after the other ----------------------------------------------------------------------------------------------

function lamps(c, s) {
  const {n, view} = c, ready = n.change.bridges.filter(b => b.status === "ready"), side = n.change.back ? "old" : "new";
  const text = {arrived: `On the ${side} key`, said: `On the ${side} key. You saw it blink.`, tried: "Tried, not moved yet", unclear: "Not sure which key it has. Check it.", noted: "The file says: on the new key. Check it.", waiting: `Still on the ${n.change.back ? "new" : "old"} key`};
  const begin = (l, bridge) => confirmFirst(`Move ${l.name}`, [
    n.change.back ? "Reset the lamp. The BRMesh app cannot do that for a lamp it has lost. Some lamps reset when you turn their power off and on several times quickly. When it has reset, turn it off and leave it off."
      : "Reset the lamp: delete it in the BRMesh app, then turn its power off and leave it off. Then close the app. If the app does not have this lamp: some reset when you turn their power off and on several times quickly. When it has reset, turn it off and leave it off.",
    `The lamp should be close to ${bridge.name}, or bring it there.`,
    "Until it is paired again, the lamp does not react to anything. If it fails, you can try again as often as you like."], "Search for the lamp",
  () => c.send("move", "rekey/move", {number: l.number, bridge: bridge.id}));
  const move = l => {
    const way = ready.filter(b => l.bridges?.includes(b.name)), some = way.length ? way : ready;
    if (some.length === 1) begin(l, some[0]);
    else choose(`Which bridge is close to ${l.name}?`, some.map(b => [b.id, b.name]), null, b => begin(l, some.find(x => x.id === b)));
  };
  return card(null, h("h2", null, "Lamps"),
    s && !["done", "failed", "stopped", "unknown"].includes(s.state) && h("p", {class: "caution"}, icon("warn"), h("span", null, `${s.name} is being searched or paired. Wait until that is over. `,
      h("a", {href: s.move ? `#/rekey/${s.network}` : "#/pair", k: "other"}, "Show it"))),
    !ready.length && h("p", {class: "caution"}, icon("warn"), "No bridge is up to date. See Bridges below."),
    n.lamps.length ? h("ul", {class: "moves"}, n.lamps.map(l => {
      const state = n.change.lamps[l.number], asking = form.busy === `check-${l.number}`;
      return h("li", {class: "part"}, h("h3", null, l.name), h("p", {class: LAMP[state]}, `Number ${l.number}. ${asking ? "Asking the lamp. Look at it: if it is not heard, it blinks in up to half a minute." : text[state]}`),
        state !== "arrived" && h("div", {class: "links"},
          state !== "said" && h("button", {type: "button", class: "plain", k: `move-${l.number}`, "aria-label": `Move ${l.name}`, disabled: c.off || !ready.length || Boolean(s), onclick: () => move(l)}, state === "waiting" ? "Move it" : "Try again"),
          (state !== "waiting" || !n.change.own) && h("button", {type: "button", class: "plain", k: `check-${l.number}`, "aria-label": `Check ${l.name}`, disabled: c.off, onclick: () => check(c, l)}, "Check it")));
    })) : h("p", {class: "quiet"}, "No lamps in this network."),
    s && ["done", "failed", "stopped", "unknown"].includes(s.state) && h("p", {class: "quiet"}, h("a", {href: "#/pair", k: "other"}, "Close the last pairing first.")));
}

async function check(c, l) {
  const side = c.n.change.back ? "old" : "new", answer = await c.send(`check-${l.number}`, "rekey/check", {number: l.number});
  if (!answer) return;
  if (answer.answer === "heard") toast(`${l.name} answered with the ${side} key.`);
  else if (answer.answer === "other") toast(`${l.name} answered with the ${c.n.change.back ? "new" : "old"} key. It has not moved.`);
  else blinked(c, l, side, answer.blink, false);
}

// One bridge after the other makes it blink: the first may be too far away from the lamp.
function blinked(c, l, side, bridge, again) {
  let told = false;
  const say = yes => async () => {
    told = true;
    node.close();
    const answer = await c.send("said", "rekey/said", {number: l.number, blinked: yes});
    if (answer?.blink) blinked(c, l, side, answer.blink, true);
    else if (answer) toast(yes ? `${l.name} counts as moved, because you saw it blink.` : `${l.name} did not blink, so it has not moved. Reset it and try again.`);
  };
  const node = dialog(again ? `And now? Did ${l.name} blink?` : `Did ${l.name} blink?`, h("p", null, again ? `Now ${bridge} has told it to blink three times with the ${side} key.`
    : `No bridge can say which key it has. Some lamps are too far away to be heard, and older bridge firmware does not tell the key. So ${bridge} has told ${l.name} to blink three times with the ${side} key.`),
    h("p", null, "Only say yes if you saw this lamp blink just now. The other key is forgotten at the end, and then nobody reaches a lamp that still has it."),
    h("div", {class: "options"}, h("button", {type: "button", class: "option", k: "blinked", onclick: say(true)}, "Yes, I saw it blink"),
      h("button", {type: "button", class: "option", k: "dark", onclick: say(false)}, "No, it did not blink")),
    h("div", {class: "dialog-end"}, h("button", {type: "button", class: "plain", autofocus: true, onclick: () => node.close()}, "I am not sure")));
  // Without an answer the lamp counts as before, and the bridges go back to the key it had until now.
  node.addEventListener("close", async () => {
    if (!told) for (const b of c.n.change.bridges.filter(x => x.status === "ready")) await c.send("update", "rekey/update", {bridge: b.id});
  });
}

// The lamp that is being moved now: {cards, foot}.
function session(c, s) {
  const {n, act} = c, l = n.lamps.find(x => x.number === s.number), end = {session: s.id, state: s.state}, side = n.change.back ? "old" : "new";
  const stop = text => h("div", {class: "stop"}, h("button", {type: "button", class: "big", k: "stop", disabled: s.stopping, onclick: () => act.call("pair/stop", end, true)}, icon("stop"), s.stopping ? "Stopping…" : text));
  const head = (sign, title, text) => [h("div", {class: "head"}, icon(sign), h("div", null, h("h2", null, title), h("p", null, `${s.bridgeName}, number ${s.number}`))), h("p", null, text)];
  const close = async () => await c.send("close", "pair/stop", {network: undefined, ...end});
  if (s.state === "joining") return {foot: stop("Stop"), cards: card(null, head("refresh", `Moving ${s.name}`, "This takes up to one minute. Switch the lamp on now and leave it on."))};
  if (s.state === "searching" || s.state === "found") {
    const over = s.state === "found";
    const pair = f => confirmFirst(`Is this ${s.name}?`, [
      `${f.typeText || `Kind not known (${f.type})`}, ID ending in ${f.end}. It gets the ${side} key and number ${s.number}.`,
      f.known.length === 0 && "The add-on did not know the ID of this lamp. It could be a neighbor's lamp.",
      "Not sure? Cancel, turn your lamp off and search again. If the lamp is still in the list, it is not yours.",
      "Turn the lamp off now. Switch it on after you confirm: it may answer only for a short time."].filter(Boolean), "Yes, move it",
    () => c.send("join", "pair/join", {network: undefined, session: s.id, lamp: f.handle, number: s.number, name: s.name, again: true}));
    return {foot: !over && stop("Stop the search"), cards: [
      card(null, head("search", over ? `${count(s.lamps.length, "lamp")} found` : `Searching for ${s.name}`, !over ? "Switch the lamp on now. The search takes up to one minute. Pick the lamp as soon as it is in the list."
        : s.lamps.length ? `Pick ${s.name}.` : "No lamp answered. Reset the lamp, bring it closer to the bridge and search again."),
      over && h("button", {type: "button", class: "outlined between", k: "close", disabled: c.off, onclick: close}, "Back to the list")),
      s.lamps.map(f => {
        const own = f.known.some(k => k.id === n.id && k.number === s.number), other = [...f.known, ...f.removed].find(k => !(k.id === n.id && k.number === s.number));
        return h("button", {type: "button", class: "card found", k: `f-${f.handle}`, disabled: c.off || Boolean(other), onclick: () => pair(f)}, h("span", {class: "badge dark"}, icon("bulb")),
          h("div", null, h("b", null, own ? s.name : f.typeText || `Kind not known (${f.type})`), h("small", null, `ID ending in ${f.end}`),
            other ? h("span", {class: "caution"}, icon("warn"), `This is ${other.name}, not ${s.name}.`) : !own && h("small", null, "The add-on does not know this lamp by its ID")), icon("right"));
      })]};
  }
  if (s.state === "done") return {cards: [card(null, head("check", `${s.name} has moved`, `The bridge heard it with the ${side} key.`),
    h("button", {type: "button", class: "primary", k: "close", disabled: c.off, onclick: close}, "Go on"))]};
  const [title, text] = ending(s), unsure = s.state === "unknown";
  return {cards: [card(null, head(s.state === "stopped" ? "stop" : "warn", title, s.why === "refused" ? "The bridge refused. It may be busy with another scan. Try again in a minute." : text),
    unsure && h("p", {class: "between"}, "Go back to the list and choose “Check it”. If the lamp has not moved, reset it and try again."),
    s.state === "failed" && l && h("p", {class: "between"}, `If you have reset ${s.name}, it does not work until it is paired. Try again with the lamp closer to the bridge.`),
    h("button", {type: "button", class: "primary", k: "close", disabled: c.off, onclick: close}, "Back to the list"))]};
}

// -- the bridges, and the end ----------------------------------------------------------------------------------------------

const line = (b, ...more) => h("div", {class: "part"}, h("h3", null, b.name), h("p", {class: BRIDGE[b.status][1]}, BRIDGE[b.status][0]), more);
// Also while the add-on waits for a bridge: that ends the wait.
const out = (c, b) => h("button", {type: "button", class: "plain", k: `out-${b.id}`, "aria-label": `Leave out ${b.name}`, disabled: c.off && c.n.change.slow !== "waits", onclick: () => confirmFirst(`Leave out ${b.name}?`, [
  "Do this if the bridge is broken or not in use any more. The add-on does not ask it again.",
  b.trial ? "It got the new key for a check and gave no clear answer. It may still have that key and give it to new lamps. To use it again later, flash it with the key of its lamps."
    : "It keeps the old key, and does not reach a lamp that has moved. To use it again later, flash it with the new key."], "Leave it out", () => c.act.call("rekey/leave-out", {network: c.n.id, bridge: b.id}, true))}, "Leave it out");
const update = (c, b, text) => h("button", {type: "button", class: "plain", k: `update-${b.id}`, "aria-label": `${text}: ${b.name}`, disabled: c.off, onclick: async () => {
  if (await c.send("update", "rekey/update", {bridge: b.id})) toast(`${b.name} is up to date.`);
}}, text);

function bridges(c) {
  const {n, view, render} = c, b = n.change.bridges, more = n.change.missing.filter(m => !view.keyBridges.some(x => x.id === m.id && x.problem === "gone"));
  const others = view.keyBridges.filter(x => !b.some(y => y.id === x.id) && !more.some(y => y.id === x.id));       // one that was added after the first ones got the key
  return [card(null, h("h2", null, "Bridges"), h("p", {class: "quiet"}, "Each one has both keys and knows which lamp has which."),
    b.map(x => line(x, h("div", {class: "links"}, ["behind", "lost"].includes(x.status) && update(c, x, "Update it"), x.status === "out" && update(c, x, "Take it back in"),
      !["ready", "out", "done"].includes(x.status) && out(c, x)))),
    strange(n.change.strange.filter(s => b.some(x => x.id === s.id && x.status !== "out"))),
    more.length > 0 && !n.change.back && [h("p", {class: "caution between"}, icon("warn"), `${more.map(m => m.name).join(", ")}: no new key. ${more.length === 1 ? "This bridge does" : "These bridges do"} not reach a lamp that has moved.`),
      h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "more", "aria-expanded": String(form.more), onclick: () => { form.more = !form.more; render(); }}, "Give it the key too"))],
    !more.length && others.length > 0 && !n.change.back && h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "more", "aria-expanded": String(form.more),
      onclick: () => { form.more = !form.more; render(); }}, "Give the key to another bridge"))),
  form.more && more.length + others.length > 0 && !n.change.back && give(c, [...more, ...others].map(m => m.id))];
}

// Bridges that nobody asks any more and that may have the new key although they should not.
const kept = (n, back) => n.change.bridges.filter(b => b.status === "out" && (b.trial || back && b.new)).map(b =>
  `${b.name} was left out. It may still have the new key and give it to new lamps. Flash it with the key of its lamps before you use it.`);
const warn = some => some.map(text => h("p", {class: "caution between"}, icon("warn"), text));

function finish(c) {
  const {n, send} = c, back = n.change.back, goes = back ? "new" : "old", left = n.change.left, name = l => `${l.name || `Number ${l.number}`}${WHY[l.why] ? ` (${WHY[l.why]})` : ""}`;
  const all = there(n) === n.lamps.length, go = async () => {
    const answer = await send("finish", "rekey/finish", {give_up: left.map(l => l.number)});
    if (answer) toast(answer.left.length ? `Not finished: ${answer.left[0].why}` : back ? kept(n, true).length ? "The new key is gone, but maybe not from a bridge that was left out." : "The new key is gone. Everything is as before." : "The old key is gone from your bridges.");
  };
  const lines = [`Your bridges forget the ${goes} key. You cannot undo this here. Only the file you saved still has it.`, !back && "After this one step is left: the configuration of your bridge.", ...(back ? [] : notAdded(n)), ...kept(n, back)].filter(Boolean);
  const ask = again => confirmFirst(`Forget the ${goes} key?`, lines, "Forget it", go, again);
  return card(null, h("h2", null, all && !left.length ? "Last step here" : all ? "Before the end" : "Give up the rest"), warn(kept(n, back)), !back && toBridges(n),
    left.length ? [h("p", {class: "quiet"}, `These may still be on the ${goes} key. If you end now, nobody can control them any more, until you reset and pair them:`),
      h("ul", {class: "points between"}, left.map(l => h("li", null, name(l)))),
      h("button", {type: "button", class: "outlined between", k: "finish", disabled: c.off, onclick: () => confirmFirst(`Give up ${count(left.length, "lamp")}?`, [
        `${left.map(name).join(", ")}: nobody can control ${left.length === 1 ? "it" : "them"} after this, until ${left.length === 1 ? "it is" : "they are"} reset and paired again.`,
        "Lamps of the list go to “Off the list”, with their numbers reserved."], "Give up", () => ask(true))}, all ? `End, and forget the ${goes} key` : `Give up ${count(left.length, "lamp")} and forget the ${goes} key`)]
      : [h("p", null, `Nobody needs the ${goes} key any more. Your bridges can forget it.`), button(c, "finish", form.busy === "finish" ? "Working…" : `Forget the ${goes} key`, () => ask(false))]);
}

function turn(c) {
  const {n, send} = c, back = n.change.back, some = there(n), doubt = n.lamps.filter(l => ["tried", "unclear", "noted"].includes(n.change.lamps[l.number])).length;
  return card(null, h("h2", null, back ? "Go on with the new key" : "Go back to the old key"),
    h("p", {class: "quiet"}, back ? "The lamps that are still on the new key count as moved again." : some ? `${count(some, "lamp")} ${some === 1 ? "has" : "have"} moved. ${some === 1 ? "It needs" : "They need"} to be reset and paired once more. That is hard, because the BRMesh app cannot reset a lamp it has lost. And whoever has seen the old key can use it.${doubt ? ` ${count(doubt, "more lamp")} may have the new key: check ${doubt === 1 ? "it" : "them"}.` : ""}`
      : n.change.touched ? "Some lamps may have the new key already. Each one has to be checked, and reset and paired once more if it has. Whoever has seen the old key can use it."
      : `No lamp has moved, so this is simple: the bridges forget the new key${kept(n, true).length ? ". A bridge that was left out is not asked." : ", and everything is as before."}`),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "turn", disabled: c.off, onclick: () => confirmFirst(back ? "Use the new key after all?" : "Go back to the old key?",
      back || n.change.touched ? ["No key is forgotten. You can change your mind again.", "New pairings use the other key from now on."] : ["The new key is thrown away.", ...kept(n, true)], back ? "Go on with the new key" : "Go back",
      () => send("turn", "rekey/turn", {back: !back}))}, back ? "Go on with the new key" : "Go back")));
}

const ends = c => card(null, h("h2", null, "The bridges forget a key"), h("p", null, `The ${c.n.change.back ? "new" : "old"} key goes. Not every bridge has done it yet.`), warn(kept(c.n, c.n.change.back)),
  c.n.change.bridges.map(b => line(b, !["done", "out"].includes(b.status) && h("div", {class: "links"}, out(c, b)))),
  button(c, "finish", form.busy === "finish" ? "Working…" : "Try again", async () => {
    const answer = await c.send("finish", "rekey/finish", {give_up: []});
    if (answer) toast(answer.left.length ? `${answer.left[0].name}: ${answer.left[0].why}` : "Done.");
  }));

function lastStep(c) {
  const {n, send} = c, late = n.flash.filter(b => !b.got), several = n.flash.some(b => b.several);
  return [card(null, h("div", {class: "head"}, icon("check"), h("div", null, h("h2", null, "Your lamps have the new key"), h("p", null, "One step is left"))),
    h("p", null, "Your bridge keeps it, also after a restart. But the configuration of the bridge in ESPHome still has the old key. A new or erased bridge would start with that one and reach no lamp."),
    late.length > 0 && h("p", {class: "caution between"}, icon("warn"), `${late.map(b => b.name).join(", ")}: left out, or never given the new key. ${late.length === 1 ? "It reaches" : "They reach"} no lamp of this network until you flash ${late.length === 1 ? "it" : "them"}.`)),
  card(null, h("h2", null, "What to do"), h("ol", {class: "points between"},
    h("li", null, "Save the file. It holds one line with the new key. Whoever has it can control your lamps."),
    h("li", null, several ? "Open ESPHome, then Secrets. A bridge of yours has keys of other networks too, so look first: only if a line there holds the old key of this network, put the new key in its place. The file says how to tell."
      : "Open ESPHome, then Secrets. Put that line in place of the one with the old key of this network."),
    several && h("li", null, "Is there no such line? Then the bridge has this key only in its memory. If its configuration changes the key, or it is erased, give it this one again with the action fastcon_set_key."),
    h("li", null, "If a group in the configuration has a line with stored_group, delete that line. The lamps have lost their groups."),
    h("li", null, "Flash the bridge."), h("li", null, "Delete the file. Save a new export of your networks.")),
  button(c, "secret", [icon("save"), "Save the file for ESPHome"], async () => {
    const answer = await send("secret", "rekey/secret");
    if (answer) { saveFile(answer.text, "text/plain", "new-mesh-key.txt"); toast("The file is ready. Your browser saves it."); }
  })),
  card(null, h("h2", null, "Have you flashed them?"), n.flash.map(b => h("div", {class: "part"}, h("h3", null, b.name),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `flash-${b.id}`, "aria-label": `I have flashed ${b.name}, or do not use it any more`, disabled: c.off, onclick: async () => {
      if (await send("flashed", "rekey/flashed", {bridge: b.id}) && n.flash.length === 1) toast("Done. The new key is in Export if you need it again.");
    }}, "I have flashed it, or do not use it any more")))))];
}
