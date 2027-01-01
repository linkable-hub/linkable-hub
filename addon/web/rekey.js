// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Gives a network another key, one lamp after the other. The page never sees a key: the two files with one go straight into the download.
import {h, choose, confirmFirst, dialog, icon, showText, toast} from "./util.js";
import {count} from "./text.js";
import {card, topBar} from "./parts.js";
import {download, saveFile} from "./export.js";
import {YOURS, ending} from "./pair.js";
import {troubleCard} from "./networks.js";

const fresh = () => ({network: null, busy: null, ticks: new Map(), more: false, history: false});
let form = fresh();
export function forgetRekey() { form = fresh(); }

const DONE = ["arrived", "said"];
const LAMP = {arrived: "good", said: "good", tried: "fair", unclear: "fair", noted: "fair", waiting: "quiet"};
const BRIDGE = {ready: ["Up to date", "good"], done: ["Finished", "good"], out: ["Left out", "quiet"], behind: ["Not up to date", "fair"], lost: ["Lacks a key", "bad"],
  found: ["Not added", "bad"], gone: ["Gone from Home Assistant", "bad"], actions: ["Actions not known yet", "fair"], cannot: ["Update its firmware", "bad"], offline: ["Offline", "bad"],
  silent: ["Its keys are unknown", "fair"], full: ["Has four keys already", "bad"], number: ["Key numbers used up", "bad"]};
const WHY = {removed: "off the list", unsure: "a number in doubt", light: "not in this network"};

const SLOW = {works: "You can close this page.", waits: "Up to 3 minutes. You can close this page."};

const there = n => n.lamps.filter(l => DONE.includes(n.change.lamps[l.number])).length;
export const moved = n => `${there(n)} of ${count(n.lamps.length, "lamp")} ${n.change.back ? "on the old key" : "on the new key"}`;

export function rekeyPage(ctx, id) {
  const {view, act, render} = ctx, n = view.networks.find(x => x.id === id), top = topBar("Change the key", {back: n ? `#/network/${id}` : "#/networks"});
  const slow = SLOW[n?.change?.slow];
  const page = (...cards) => ({top, body: h("div", {class: "page"}, slow && card(null, h("h2", null, "Still working"), h("p", {role: "status"}, slow)), cards)});
  if (view.networksProblem) return page(troubleCard(ctx));
  if (!n) return {top, body: h("p", {class: "empty"}, "This network is gone")};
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
    there(n) < n.lamps.length && h("p", null, "You can pause any time."));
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
  if (!n.key) return card(null, h("p", null, "No key saved yet"),
    h("a", {class: "tonal between", href: "#/import", k: "import"}, "Import"));
  return [
    card({k: "begin"}, h("ul", {class: "points"},
      h("li", null, `Reset and pair ${count(n.lamps.length, "lamp")} again: 5 minutes each.`),
      h("li", null, "The BRMesh app loses them. No tested way back."),
      h("li", null, "Groups in the lamps are lost."),
      h("li", null, "At the end, flash your bridge in ESPHome.")),
      !able && h("p", {class: "caution between"}, icon("warn"), view.keyBridges.length ? "No bridge is ready." : "Needs an ESP32 bridge"),
      !able && view.keyBridges.map(b => h("p", {class: "quiet"}, `${b.name}: ${BRIDGE[b.problem][0]}`)),
      button(c, "start", "Make a new key", () => send("start", "rekey/start"), {disabled: c.off || !able}))];
}

const cancel = c => h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "cancel", disabled: c.off, onclick: async () => {
  if (await c.send("turn", "rekey/turn", {back: true})) toast("New key thrown away");
}}, "Throw away the new key"));

const imported = () => card(null, h("h2", null, "From a file"), h("p", null, "Give your bridges the key, then check each lamp."));

const saveBoth = c => confirmFirst("Save both keys?", ["Whoever has this file can control your lamps.", "It has no password."], "Save the file", async () => {
  const answer = await c.send("copy", "networks/export", {network: undefined, networks: [c.id], keys: true, password: null});
  if (answer) { download(answer); toast("Saving the file…"); }
});
const haveIt = c => c.send("filed", "rekey/filed");

const copy = c => card(null, h("h2", null, "Save a copy first"),
  h("p", null, "You need it if Home Assistant fails."),
  c.n.change.made ? [h("p", {class: "between"}, "Is the file in your downloads?"), button(c, "filed", "I have the file", () => haveIt(c)),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "copy", disabled: c.off, onclick: () => saveBoth(c)}, "Save it again"))]
    : [button(c, "copy", "Save the file", () => saveBoth(c)), h("div", {class: "links"}, h("a", {class: "plain", href: "#/export", k: "export"}, "With a password"))]);

// Not in the way: the older file still has both keys, only not what has happened since.
const newer = c => card(null, h("p", {class: "quiet"}, c.n.change.made ? "Is the new file there? Then delete the older one." : "Your backup file is outdated."),
  h("div", {class: "links"}, c.n.change.made && h("button", {type: "button", class: "plain", k: "filed", disabled: c.off, onclick: () => haveIt(c)}, "Yes, I have it"),
    h("button", {type: "button", class: "plain", k: "copy", disabled: c.off, onclick: () => saveBoth(c)}, c.n.change.made ? "Save it again" : "Save a new file")));

const RECORDER = "recorder:\n  exclude:\n    event_types:\n      - call_service\n";
const snippet = () => showText("Keep keys out of history", ["Add this to configuration.yaml, then restart. Remove it later.", "“recorder:” exists? Add only the rest."], RECORDER);

const strange = some => some.length > 0 && h("p", {class: "caution between"}, icon("warn"), `${some.map(b => b.name).join(", ")}: unknown key. From another network? Import that first, or this bridge may lose its lamps.`);

// Bridges that the user has not added get no key.
const notAdded = n => n.change.apart.map(b => b.sure ? `${b.name} has lamps here, but is not added. Add it, or it gets no new key.`
  : `${b.name} is not added. Does it control these lamps? Then add it, or it gets no new key.`);
const toBridges = n => n.change.apart.length > 0 && [warn(notAdded(n)), h("div", {class: "links"}, h("a", {class: "plain", href: "#/bridges", k: "to-bridges"}, "Add a bridge"))];

// Which bridges get the new key. known: those that reach lamps of this network are ticked at first.
function give(c, some) {
  const {n, view, send, render} = c, list = view.keyBridges.filter(b => !some || some.includes(b.id));
  const usable = b => !b.problem || b.problem === "full" || b.problem === "number";       // it may have the key already
  const able = list.filter(usable), near = new Set(n.change.missing.map(b => b.id));
  const on = b => form.ticks.get(b.id) ?? (near.has(b.id) || able.length === 1), chosen = able.filter(on);
  const alone = chosen.find(b => b.partner && able.some(p => p.name === b.partner && !chosen.includes(p)));
  const skipped = able.filter(b => near.has(b.id) && !chosen.includes(b));
  return card(null, h("h2", null, "Give bridges the key"),
    h("p", null, "Choose all that control these lamps."),
    list.map(b => !usable(b) ? h("p", {class: "quiet between"}, `${b.name}: ${BRIDGE[b.problem][0]}`) : [
      h("label", {class: "tick"}, h("input", {type: "checkbox", k: `b-${b.id}`, checked: on(b), onchange: e => { form.ticks.set(b.id, e.target.checked); render(); }}),
        h("span", null, b.name, b.partner && h("small", null, `Linked with ${b.partner}`),
        b.problem && h("small", null, `${BRIDGE[b.problem][0]}, maybe this one`)))]),
    alone && h("p", {class: "caution between"}, icon("warn"), `Choose ${alone.partner}, too, or it can't control moved lamps.`),
    !alone && skipped.length > 0 && h("p", {class: "caution between"}, icon("warn"), `${skipped.map(b => b.name).join(", ")} can't control moved lamps.`),
    toBridges(n),
    strange(n.change.strange.filter(b => chosen.some(x => x.id === b.id))),
    h("h3", {class: "between"}, "Home Assistant's history"),
    h("p", null, "It would record the keys. Exclude them first."),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "snippet", onclick: snippet}, "Show how")),
    [["done", "I excluded them and restarted"], ["never", "Keep the keys in the history"]].map(([value, text]) => h("label", {class: "tick"},
      h("input", {type: "radio", name: "history", k: `history-${value}`, checked: form.history === value, onchange: () => { form.history = value; render(); }}), h("span", null, text))),
    button(c, "give", form.busy === "give" ? "Sending… (takes minutes)" : "Give the new key", () => send("give", "rekey/give",
      {bridges: chosen.map(b => b.id)}).then(answer => { if (answer) form.more = false; }), {disabled: c.off || !chosen.length || !form.history}));
}

// -- one lamp after the other ----------------------------------------------------------------------------------------------

function lamps(c, s) {
  const {n, view} = c, ready = n.change.bridges.filter(b => b.status === "ready"), side = n.change.back ? "old" : "new";
  const text = {arrived: `On the ${side} key`, said: `On the ${side} key: blinked`, tried: "Tried, not moved yet", unclear: "Key not sure", noted: "New key, says the file", waiting: `Still on the ${n.change.back ? "new" : "old"} key`};
  const begin = (l, bridge) => confirmFirst(`Move ${l.name}`, [
    !n.change.back && "Delete it in the BRMesh app. Close the app.",
    n.change.back ? "Reset it: switch it off and on fast, several times. Not every lamp resets this way." : "Not in the app? Switch it off and on fast, several times. Not every lamp resets this way.",
    `Leave it off, close to ${bridge.name}.`,
    "After the reset it works only once it is paired."].filter(Boolean), "Search for the lamp",
  () => c.send("move", "rekey/move", {number: l.number, bridge: bridge.id}));
  const move = l => {
    const way = ready.filter(b => l.bridges?.includes(b.name)), some = way.length ? way : ready;
    if (some.length === 1) begin(l, some[0]);
    else choose(`Bridge close to ${l.name}?`, some.map(b => [b.id, b.name]), null, b => begin(l, some.find(x => x.id === b)));
  };
  return card(null, h("h2", null, "Lamps"),
    s && !["done", "failed", "stopped", "unknown"].includes(s.state) && h("p", {class: "caution"}, icon("warn"), h("span", null, `${s.name} is being paired. `,
      h("a", {href: s.move ? `#/rekey/${s.network}` : "#/pair", k: "other"}, "Show it"))),
    !ready.length && h("p", {class: "caution"}, icon("warn"), "No bridge is ready."),
    n.lamps.length ? h("ul", {class: "moves"}, n.lamps.map(l => {
      const state = n.change.lamps[l.number], asking = form.busy === `check-${l.number}`;
      return h("li", {class: "part"}, h("h3", null, l.name), h("p", {class: LAMP[state]}, `Number ${l.number}. ${asking ? "Watch the lamp." : text[state]}`),
        state !== "arrived" && h("div", {class: "links"},
          state !== "said" && h("button", {type: "button", class: "plain", k: `move-${l.number}`, "aria-label": `Move ${l.name}`, disabled: c.off || !ready.length || Boolean(s), onclick: () => move(l)}, state === "waiting" ? "Move it" : "Try again"),
          (state !== "waiting" || !n.change.own) && h("button", {type: "button", class: "plain", k: `check-${l.number}`, "aria-label": `Check ${l.name}`, disabled: c.off, onclick: () => check(c, l)}, "Check it")));
    })) : h("p", {class: "quiet"}, "No lamps yet"),
    s && ["done", "failed", "stopped", "unknown"].includes(s.state) && h("p", {class: "quiet"}, h("a", {href: "#/pair", k: "other"}, "Close the last pairing")));
}

async function check(c, l) {
  const side = c.n.change.back ? "old" : "new", answer = await c.send(`check-${l.number}`, "rekey/check", {number: l.number});
  if (!answer) return;
  if (answer.answer === "heard") toast(`${l.name} answered with the ${side} key.`);
  else if (answer.answer === "other") toast(`${l.name} answered with the ${c.n.change.back ? "new" : "old"} key: not moved.`);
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
    else if (answer) toast(yes ? `${l.name} counts as moved.` : `${l.name} has not moved. Reset it, try again.`);
  };
  const node = dialog(again ? `And now? Did ${l.name} blink?` : `Did ${l.name} blink?`, h("p", null, `${again ? "Now " : ""}${bridge} told it to blink.`),
    h("p", null, "A wrong yes can lose you this lamp."),
    h("div", {class: "options"}, h("button", {type: "button", class: "option", k: "blinked", onclick: say(true)}, "Yes, it blinked"),
      h("button", {type: "button", class: "option", k: "dark", onclick: say(false)}, "No")),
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
  if (s.state === "joining") return {foot: stop("Stop"), cards: card(null, head("refresh", `Moving ${s.name}`, "Turn it on. Leave it on."))};
  if (s.state === "searching" || s.state === "found") {
    const over = s.state === "found";
    const pair = f => confirmFirst(`Is this ${s.name}?`, [
      `${f.typeText || `Kind not known (${f.type})`}, ID ending in ${f.end}.${f.known.length ? "" : " Maybe a neighbor's."}`,
      YOURS,
      "Turn the lamp off, confirm, then turn it on."].filter(Boolean), "Yes, move it",
    () => c.send("join", "pair/join", {network: undefined, session: s.id, lamp: f.handle, number: s.number, name: s.name, again: true}));
    return {foot: !over && stop("Stop the search"), cards: [
      card(null, head("search", over ? `${count(s.lamps.length, "lamp")} found` : `Searching for ${s.name}`, !over ? "Turn the lamp on now."
        : s.lamps.length ? `Pick ${s.name}.` : "No answer. Reset it, bring it closer."),
      over && h("button", {type: "button", class: "outlined between", k: "close", disabled: c.off, onclick: close}, "Back to the list")),
      s.lamps.map(f => {
        const own = f.known.some(k => k.id === n.id && k.number === s.number), other = [...f.known, ...f.removed].find(k => !(k.id === n.id && k.number === s.number));
        return h("button", {type: "button", class: "card found", k: `f-${f.handle}`, disabled: c.off || Boolean(other), onclick: () => pair(f)}, h("span", {class: "badge dark"}, icon("bulb")),
          h("div", null, h("b", null, own ? s.name : f.typeText || `Kind not known (${f.type})`), h("small", null, `ID ending in ${f.end}`),
            other ? h("span", {class: "caution"}, icon("warn"), `This is ${other.name}, not ${s.name}.`) : !own && h("small", null, "New here")), icon("right"));
      })]};
  }
  if (s.state === "done") return {cards: [card(null, head("check", `${s.name} has moved`, `On the ${side} key`),
    h("button", {type: "button", class: "primary", k: "close", disabled: c.off, onclick: close}, "Continue"))]};
  const [title, text] = ending(s), unsure = s.state === "unknown";
  return {cards: [card(null, head(s.state === "stopped" ? "stop" : "warn", title, s.why === "refused" ? "Refused. Try again in a minute." : text),
    unsure && h("p", {class: "between"}, "Check the lamp in the list."),
    s.state === "failed" && l && h("p", {class: "between"}, `If you reset ${s.name}, it works only once it is paired.`),
    h("button", {type: "button", class: "primary", k: "close", disabled: c.off, onclick: close}, "Back to the list"))]};
}

// -- the bridges, and the end ----------------------------------------------------------------------------------------------

const line = (b, ...more) => h("div", {class: "part"}, h("h3", null, b.name), h("p", {class: BRIDGE[b.status][1]}, BRIDGE[b.status][0]), more);
// Also while the add-on waits for a bridge: that ends the wait.
const out = (c, b) => h("button", {type: "button", class: "plain", k: `out-${b.id}`, "aria-label": `Leave out ${b.name}`, disabled: c.off && c.n.change.slow !== "waits", onclick: () => confirmFirst(`Leave out ${b.name}?`, [
  "Only if broken or unused.",
  b.trial ? "It may keep the new key. Flash it before you use it again."
    : "It can't control moved lamps until you flash it."], "Leave it out", () => c.act.call("rekey/leave-out", {network: c.n.id, bridge: b.id}, true))}, "Leave it out");
const update = (c, b, text) => h("button", {type: "button", class: "plain", k: `update-${b.id}`, "aria-label": `${text}: ${b.name}`, disabled: c.off, onclick: async () => {
  if (await c.send("update", "rekey/update", {bridge: b.id})) toast(`${b.name} is up to date.`);
}}, text);

function bridges(c) {
  const {n, view, render} = c, b = n.change.bridges, more = n.change.missing.filter(m => !view.keyBridges.some(x => x.id === m.id && x.problem === "gone"));
  const others = view.keyBridges.filter(x => !b.some(y => y.id === x.id) && !more.some(y => y.id === x.id));       // one that was added after the first ones got the key
  return [card(null, h("h2", null, "Bridges"),
    b.map(x => line(x, h("div", {class: "links"}, ["behind", "lost"].includes(x.status) && update(c, x, "Update it"), x.status === "out" && update(c, x, "Take it back in"),
      !["ready", "out", "done"].includes(x.status) && out(c, x)))),
    strange(n.change.strange.filter(s => b.some(x => x.id === s.id && x.status !== "out"))),
    more.length > 0 && !n.change.back && [h("p", {class: "caution between"}, icon("warn"), `${more.map(m => m.name).join(", ")} can't control moved lamps.`),
      h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "more", "aria-expanded": String(form.more), onclick: () => { form.more = !form.more; render(); }}, "Give it the key"))],
    !more.length && others.length > 0 && !n.change.back && h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "more", "aria-expanded": String(form.more),
      onclick: () => { form.more = !form.more; render(); }}, "Add another bridge"))),
  form.more && more.length + others.length > 0 && !n.change.back && give(c, [...more, ...others].map(m => m.id))];
}

// Bridges that nobody asks any more and that may have the new key although they should not.
const kept = (n, back) => n.change.bridges.filter(b => b.status === "out" && (b.trial || back && b.new)).map(b =>
  `${b.name} may keep the new key. Flash it before you use it again.`);
const warn = some => some.map(text => h("p", {class: "caution between"}, icon("warn"), text));

function finish(c) {
  const {n, send} = c, back = n.change.back, goes = back ? "new" : "old", left = n.change.left, name = l => `${l.name || `Number ${l.number}`}${WHY[l.why] ? ` (${WHY[l.why]})` : ""}`;
  const all = there(n) === n.lamps.length, go = async () => {
    const answer = await send("finish", "rekey/finish", {give_up: left.map(l => l.number)});
    if (answer) toast(answer.left.length ? `Not finished: ${answer.left[0].why}` : back ? kept(n, true).length ? "New key gone, except maybe from bridges left out." : "New key gone" : "Old key gone");
  };
  const lines = [`Can't be undone. Only your file keeps the ${goes} key.`, ...(back ? [] : notAdded(n)), ...kept(n, back)].filter(Boolean);
  const ask = again => confirmFirst(`Forget the ${goes} key?`, lines, "Forget it", go, again);
  return card(null, h("h2", null, all && !left.length ? "Last step" : all ? "Some lamps may be left" : "Give up the rest"), warn(kept(n, back)), !back && toBridges(n),
    left.length ? [h("p", {class: "quiet"}, `Maybe on the ${goes} key. They will need a reset:`),
      h("ul", {class: "points between"}, left.map(l => h("li", null, name(l)))),
      h("button", {type: "button", class: "outlined between", k: "finish", disabled: c.off, onclick: () => confirmFirst(`Give up ${count(left.length, "lamp")}?`, [
        `${left.map(name).join(", ")}: no control until reset and paired.`,
        "Their numbers stay reserved."], "Give up", () => ask(true))}, all ? `Forget the ${goes} key` : `Give up ${count(left.length, "lamp")}`)]
      : [button(c, "finish", form.busy === "finish" ? "Working…" : `Forget the ${goes} key`, () => ask(false))]);
}

function turn(c) {
  const {n, send} = c, back = n.change.back, some = there(n), doubt = n.lamps.filter(l => ["tried", "unclear", "noted"].includes(n.change.lamps[l.number])).length;
  return card(null, h("h2", null, back ? "Use the new key" : "Use the old key"),
    !back && h("p", {class: "quiet"}, some ? `Reset and pair ${count(some, "lamp")} again, without the BRMesh app.${doubt ? ` Check ${count(doubt, "more lamp")}.` : ""}`
      : n.change.touched ? "Check each lamp first." : "No lamp moved yet"),
    !back && n.change.touched && h("p", {class: "quiet"}, "Whoever knows the old key can use it."),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "turn", disabled: c.off, onclick: () => confirmFirst(back ? "Use the new key?" : "Use the old key?",
      back || n.change.touched ? ["New pairings use it from now on."] : ["The new key is deleted.", ...kept(n, true)], back ? "Use it" : "Go back",
      () => send("turn", "rekey/turn", {back: !back}))}, back ? "Go on with the new key" : "Go back")));
}

const ends = c => card(null, h("h2", null, `Forgetting the ${c.n.change.back ? "new" : "old"} key`), h("p", null, "Some bridges aren't done. Try again, or leave them out."), warn(kept(c.n, c.n.change.back)),
  c.n.change.bridges.map(b => line(b, !["done", "out"].includes(b.status) && h("div", {class: "links"}, out(c, b)))),
  button(c, "finish", form.busy === "finish" ? "Working…" : "Try again", async () => {
    const answer = await c.send("finish", "rekey/finish", {give_up: []});
    if (answer) toast(answer.left.length ? `${answer.left[0].name}: ${answer.left[0].why}` : "Done.");
  }));

function lastStep(c) {
  const {n, send} = c, late = n.flash.filter(b => !b.got), several = n.flash.some(b => b.several);
  return [card(null, h("div", {class: "head"}, icon("check"), h("div", null, h("h2", null, "Lamps have the key"), h("p", null, "One step is left"))),
    h("p", null, "The new key is not in ESPHome yet."),
    late.length > 0 && h("p", {class: "caution between"}, icon("warn"), `${late.map(b => b.name).join(", ")}: works only once flashed.`)),
  card({k: "steps"}, h("ol", {class: "points"},
    h("li", null, "Save the file. Keep it safe: it has your key."),
    h("li", null, several ? "In ESPHome, under Secrets, replace only this network's old key. The file says how to find it." : "In ESPHome, replace the old key under Secrets."),
    h("li", null, "Delete stored_group lines, if any."),
    h("li", null, "Flash the bridge."), h("li", null, "Delete the file. Export again.")),
  button(c, "secret", [icon("save"), "Save the file"], async () => {
    const answer = await send("secret", "rekey/secret");
    if (answer) { saveFile(answer.text, "text/plain", "new-mesh-key.txt"); toast("Saving the file…"); }
  })),
  card(null, h("h2", null, "Have you flashed them?"), h("p", {class: "quiet"}, "Not using a bridge any more? Tap Done, too."), n.flash.map(b => h("div", {class: "part"}, h("h3", null, b.name),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `flash-${b.id}`, "aria-label": `${b.name}: done`, disabled: c.off, onclick: async () => {
      if (await send("flashed", "rekey/flashed", {bridge: b.id}) && n.flash.length === 1) toast("Done.");
    }}, "Done")))))];
}
