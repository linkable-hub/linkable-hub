// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// One saved network: its lamps, renaming, and taking lamps off the list. Nothing here is sent to a lamp.
import {h, confirmFirst, copyText, dialog, icon, iconButton, showText, toast} from "./util.js";
import {age, count} from "./text.js";
import {card, topBar} from "./parts.js";
import {showBlock, troubleCard} from "./networks.js";
import {moved} from "./rekey.js";

const picked = {network: null, numbers: new Set()};

function askName(title, current, done) {
  const input = h("input", {type: "text", maxlength: 64, "aria-label": title, autofocus: true, value: current});
  const save = () => {
    const name = input.value.trim();
    if (!name) { input.focus(); return; }
    node.close();
    if (name !== current) done(name);
  };
  input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); save(); } });
  const node = dialog(title, input, h("div", {class: "dialog-end"}, h("button", {type: "button", class: "plain", onclick: () => node.close()}, "Cancel"),
    h("button", {type: "button", class: "plain", onclick: save}, "Save")));
  input.select();
}

// -- the key. Fetched only when the user wants to see or copy it, and forgotten when the page is left.
let shown = null;                    // {network, key, newKey}
export function forgetKey() { shown = null; }

const fetchKey = async (act, n) => {
  const page = location.hash, answer = await act.call("networks/key", {network: n.id});
  return answer && location.hash === page ? {network: n.id, ...answer} : null;      // the page was left meanwhile: nobody wants to see it any more
};

function typeKey(act, n) {
  const input = h("input", {type: "text", maxlength: 24, "aria-label": "Key", autofocus: true, autocomplete: "off", autocapitalize: "off", spellcheck: "false", placeholder: "1a2b3c4d"}), wrong = h("p", {class: "caution", role: "alert"});
  const save = async () => {
    const key = input.value.replace(/[\s:-]/g, "");
    if (!/^[0-9a-f]{8}$/i.test(key)) { wrong.replaceChildren(icon("warn"), "A key has 8 hex digits: 0-9 and a-f."); input.focus(); return; }
    node.close();
    if (await act.call("networks/key-save", {network: n.id, key})) toast("Key saved.");
  };
  input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); save(); } });
  const node = dialog("Key of this network", input, wrong, h("p", {class: "quiet"}, "You can't correct it here later."), h("div", {class: "dialog-end"},
    h("button", {type: "button", class: "plain", onclick: () => node.close()}, "Cancel"), h("button", {type: "button", class: "plain", onclick: save}, "Save")));
}

function keyCard({act, render}, n) {
  if (!n.key) return card(null, h("div", {class: "head"}, h("div", null, h("h2", null, "Key"), h("p", {class: "quiet"}, "None saved")), iconButton("edit", "Type the key", () => typeKey(act, n), {k: "type-key"})));
  const open = shown?.network === n.id ? shown : null;
  const copy = async what => {
    const keys = open || await fetchKey(act, n);
    if (!keys) return;
    if (await copyText(keys[what])) { toast("Key copied."); return; }
    shown = keys;                    // then it can be copied by hand
    toast("Not copied. Select the key yourself.");
    render();
  };
  const row = (what, title) => h("div", {class: "secret"}, h("div", null, h(what === "key" ? "h2" : "h3", null, title), h("code", {"aria-label": open ? null : "Hidden"}, open ? open[what] : "••••••••")),
    h("button", {type: "button", class: "plain", k: `show-${what}`, "aria-label": `${open ? "Hide" : "Show"} the ${title.toLowerCase()}`, onclick: async () => { shown = open ? null : await fetchKey(act, n); render(); }}, open ? "Hide" : "Show"),
    h("button", {type: "button", class: "plain", k: `copy-${what}`, "aria-label": `Copy the ${title.toLowerCase()}`, onclick: () => copy(what)}, "Copy"));
  return card(null, row("key", "Key"), n.change && row("newKey", "New key"),
    !n.change && !n.flash.length && h("div", {class: "links"}, h("a", {class: "plain", href: `#/rekey/${n.id}`, k: "rekey"}, "Change the key")));
}

const rename = (act, network, lamp) => askName(lamp ? "Name of the lamp" : "Name of the network", (lamp || network).name, async name => {
  if (await act.call("networks/rename", {network: network.id, number: lamp ? lamp.number : null, name})) toast(lamp ? "Renamed here, not in Home Assistant." : "Renamed.");
});

const cleanUp = (one, text) => showText("Delete from the bridge", [
  `Delete ${one ? "this light_id" : "these light_ids"} in ESPHome, then flash the bridge.`], text);

function remove(act, network, lamps, after) {
  const one = lamps.length === 1;
  confirmFirst(one ? `Remove “${lamps[0].name}”?` : `Remove ${lamps.length} lamps?`, [
    !one && lamps.map(l => l.name).join(", "),
    `${one ? "It is" : "They are"} not reset: the BRMesh app and other bridges still reach ${one ? "it" : "them"}.`,
    `${one ? `Number ${lamps[0].number} stays` : "Their numbers stay"} reserved.`].filter(Boolean), one ? "Remove lamp" : "Remove lamps", async () => {
    const answer = await act.call("networks/remove", {network: network.id, numbers: lamps.map(l => l.number)});
    if (!answer) return;
    after?.();
    cleanUp(one, answer.text);
  });
}

const putBack = async (act, network, l) => {
  if (await act.call("networks/put-back", {network: network.id, numbers: [l.number]}))
    toast(l.otherKey ? `${l.name} is back, but still has the old key. Reset and pair it again.` : `${l.name} is back.`);
};

const freed = (network, number, used) => used ? {
  doubt: `Number ${number} is still in doubt.`,
  network: `Number ${number} is free here, but used in ${used.names.join(", ")}.`,
  light: `Number ${number} is freed. A light in Home Assistant still uses it.`,
  list: `Number ${number} is free after the next search.`,
}[used.why] || `Number ${number} is freed.` : `Number ${number} is free.`;

const free = (act, network, l) => confirmFirst(`Free number ${l.number}?`, [
  `Only if ${l.name} was reset or thrown away.`,
  "Else two lamps react together.",
  "You cannot undo this."], "Free the number", async () => {
  const answer = await act.call("networks/free", {network: network.id, numbers: [l.number], doubt: false});
  if (answer) toast(freed(network, l.number, answer.used[l.number]));
});

const freeDoubt = (act, network, number) => confirmFirst(`Free number ${number}?`, [
  "Only if that lamp was reset or thrown away.",
  "Else two lamps react together.",
  "You cannot undo this."], "Free the number", async () => {
  const answer = await act.call("networks/free", {network: network.id, numbers: [number], doubt: true});
  if (answer) toast(freed(network, number, answer.used[number]));
});

const askBlock = async (act, network, l) => {
  const answer = await act.call("networks/block", {network: network.id, number: l.number});
  if (answer) cleanUp(true, answer.text);
};

const removedLinks = (act, network, l) => h("div", {class: "links"},
  h("button", {type: "button", class: "plain", k: `back-${network.id}-${l.number}`, "aria-label": `Put back: ${l.name}`, onclick: () => putBack(act, network, l)}, "Put back"),
  h("button", {type: "button", class: "plain", k: `free-${network.id}-${l.number}`, "aria-label": `Free number ${l.number}: ${l.name}`, onclick: () => free(act, network, l)}, "Free the number"),
  h("button", {type: "button", class: "plain", k: `gone-${network.id}-${l.number}`, "aria-label": `What to delete in ESPHome: ${l.name}`, onclick: () => askBlock(act, network, l)}, "What to delete in ESPHome"));

const about = l => [l.typeText || "Kind not known", l.groups.join(", ")].filter(Boolean).join(" · ");

// On the page of a light in Home Assistant: the saved lamps with the same number, as far as its bridge can reach them. A light of
// this computer's Bluetooth says which network it belongs to.
export function savedCard(view, act, light) {
  if (!light.number || view.networksProblem) return null;
  const here = n => l => l.number === light.number && (light.network ? n.id === light.network : !l.bridges || l.bridges.includes(light.bridge));
  const found = view.networks.flatMap(n => [...n.lamps.filter(here(n)).map(l => [n, l, false]), ...n.removed.filter(here(n)).map(l => [n, l, true])]);
  if (!found.length) return null;
  return card(null, h("h2", null, "Saved in a network"),
    found.length > 1 && h("p", {class: "quiet"}, "Several lamps have this number."),
    found.map(([n, l, gone]) => h("div", {class: "part"}, h("h3", null, l.name), h("p", {class: "quiet"}, `Number ${l.number} in ${n.name}. ${about(l)}`),
      gone ? [h("p", {class: "between"}, light.bluetooth ? "Off the list" : "Off the list. Delete it in ESPHome, too."), removedLinks(act, n, l)]
        : h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `rename-${n.id}`, "aria-label": `Rename ${l.name} in ${n.name}`, onclick: () => rename(act, n, l)}, "Rename"),
          h("button", {type: "button", class: "plain", k: `remove-${n.id}`, "aria-label": `Remove ${l.name} from ${n.name}`, onclick: () => remove(act, n, [l])}, "Remove from the list"),
          h("a", {class: "plain", href: `#/network/${n.id}`, k: `open-${n.id}`}, "Open the network")))));
}

export function networkPage({view, now, act, render, go}, id) {
  if (shown && shown.network !== id) shown = null;
  const n = view.networks.find(x => x.id === id), back = {back: "#/networks"};
  if (view.networksProblem) return {top: topBar("Network", back), body: h("div", {class: "page"}, troubleCard({view, act}))};
  if (!n) return {top: topBar("Network", back), body: h("p", {class: "empty"}, "This network is gone")};
  if (picked.network !== id) Object.assign(picked, {network: id, numbers: new Set()});
  for (const x of [...picked.numbers]) if (!n.lamps.some(l => l.number === x)) picked.numbers.delete(x);      // a lamp that comes back is not ticked
  const some = n.lamps.filter(l => picked.numbers.has(l.number)), all = some.length === n.lamps.length;
  const clear = () => { picked.numbers.clear(); render(); };
  const drop = () => confirmFirst(`Remove the network “${n.name}”?`, [
    n.key && "Its key is deleted for good. Export it first to keep it.",
    n.lamps.length > 0 && "Its lamps are not reset: they keep the key.",
    n.lamps.length + n.removed.length + n.unsure.length > 0 && "The app forgets which numbers are used."].filter(Boolean), n.lamps.length ? `Remove it with ${count(n.lamps.length, "lamp")}` : "Remove network", async () => {
    if (await act.call("networks/delete", {network: id, mark: n.mark})) { toast("Network removed."); go("#/networks"); }
  });

  const lamps = card(null, h("h2", null, "Lamps"),
    n.lamps.length === 0 ? h("p", {class: "quiet"}, "No lamps yet") : [
      n.lamps.length > 1 && h("label", {class: "tick"}, h("input", {type: "checkbox", k: "all", checked: all, onchange: () => {
        for (const l of n.lamps) picked.numbers[all ? "delete" : "add"](l.number);
        render();
      }}), h("span", null, "All")),
      h("ul", {class: "saved"}, n.lamps.map(l => h("li", null,
        h("label", {class: "tick"}, h("input", {type: "checkbox", k: `t-${l.number}`, checked: picked.numbers.has(l.number), "aria-label": `${l.name}, number ${l.number}`,
          onchange: e => { picked.numbers[e.target.checked ? "add" : "delete"](l.number); render(); }}),
        h("b", null, String(l.number)), h("span", null, l.name, h("small", null, about(l)))),
        iconButton("edit", `Rename ${l.name}`, () => rename(act, n, l), {k: `r-${l.number}`}),
        iconButton("close", `Remove ${l.name}`, () => remove(act, n, [l]), {k: `x-${l.number}`})))),
      h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "block", onclick: () => showBlock(act, id)}, "Lines for ESPHome"))]);

  const removed = n.removed.length > 0 && card(null, h("h2", null, "Off the list"),
    n.removed.map(l => h("div", {class: "part"}, h("h3", null, l.name), h("p", {class: "quiet"}, `Number ${l.number}, taken off ${age(l.at, now)}`),
      l.otherKey && h("p", {class: "caution"}, icon("warn"), "Has the old key. Reset and pair it again."), removedLinks(act, n, l))));

  return {top: topBar(n.name, {...back, actions: iconButton("edit", "Rename the network", () => rename(act, n))}),
    foot: some.length > 0 && h("div", {class: "stop pair-of"}, h("button", {type: "button", class: "outlined", k: "clear", onclick: clear}, "Cancel"),
      h("button", {type: "button", class: "primary", k: "remove", onclick: () => remove(act, n, some, () => picked.numbers.clear())}, `Remove ${count(some.length, "lamp")}`)),
    body: h("div", {class: "page"},
      card(null, h("div", {class: "head"}, h("div", null, h("h2", null, count(n.lamps.length, "lamp")))),
        h("div", {class: "links"}, h("a", {class: "plain", href: "#/pair", k: "pair"}, "Add light"))),
      (n.change || n.flash.length > 0) && h("a", {class: "card go", href: `#/rekey/${id}`, k: "rekey"}, h("span", {class: "badge dark"}, icon("key")), h("div", null,
        h("h2", null, n.change ? "Key change not finished" : "New key: one step left"), h("p", {class: "quiet"}, n.change ? moved(n) : "Put it into ESPHome.")), icon("right")),
      lamps, removed,
      n.unsure.length > 0 && card(null, h("h2", null, "Numbers in doubt"), h("p", {class: "quiet"}, "A pairing had no clear end. A lamp may use them."),
        n.unsure.map(x => h("div", {class: "part"}, h("h3", null, `Number ${x}`), h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `doubt-${x}`,
          "aria-label": `Free number ${x}`, onclick: () => freeDoubt(act, n, x)}, "Free the number"))))),
      keyCard({act, render}, n),
      h("div", {class: "links"}, h("button", {type: "button", class: "plain bad", k: "drop", onclick: drop}, "Remove network")))};
}
