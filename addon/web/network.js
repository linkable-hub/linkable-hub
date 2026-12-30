// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// One saved network: its lamps, renaming, and taking lamps off the list. Nothing here is sent to a lamp.
import {h, confirmFirst, dialog, icon, iconButton, showText, toast} from "./util.js";
import {age, count} from "./text.js";
import {card, topBar} from "./parts.js";
import {keyPill, showBlock, troubleCard} from "./networks.js";
import {moved} from "./rekey.js";

const picked = {network: null, numbers: new Set()};
const RESET = "To reset a lamp, delete it in the BRMesh app.";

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

const rename = (act, network, lamp) => askName(lamp ? "Name of the lamp" : "Name of the network", (lamp || network).name, async name => {
  if (await act.call("networks/rename", {network: network.id, number: lamp ? lamp.number : null, name})) toast(lamp ? "Renamed in the add-on. Home Assistant keeps its own name." : "Renamed.");
});

const cleanUp = (one, text) => showText("Delete from the bridge", [
  `Do you use an ESP32 bridge? Then its ESPHome configuration still has ${one ? "this lamp" : "these lamps"}, and Home Assistant still shows ${one ? "it" : "them"}.`,
  `Delete the ${one ? "entry with this light_id" : "entries with these light_ids"}, then flash the bridge. The other lines may differ a little.`], text);

function remove(act, network, lamps, after) {
  const one = lamps.length === 1;
  confirmFirst(one ? `Remove “${lamps[0].name}”?` : `Remove ${lamps.length} lamps?`, [
    !one && lamps.map(l => l.name).join(", "),
    `This only takes ${one ? "the lamp" : "them"} off the add-on's list of ${network.name}. Nothing is sent, and ${one ? "the lamp is" : "the lamps are"} not reset.`,
    one ? `The lamp keeps its network and number ${lamps[0].number}. It still reacts to the BRMesh app or another bridge.`
      : "The lamps keep their network and numbers. They still react to the BRMesh app or another bridge.",
    `${one ? "Its number stays" : "Their numbers stay"} reserved, and you can put ${one ? "the lamp" : "them"} back later.`].filter(Boolean), one ? "Remove lamp" : "Remove lamps", async () => {
    const answer = await act.call("networks/remove", {network: network.id, numbers: lamps.map(l => l.number)});
    if (!answer) return;
    after?.();
    cleanUp(one, answer.text);
  });
}

const putBack = async (act, network, l) => {
  if (await act.call("networks/put-back", {network: network.id, numbers: [l.number]}))
    toast(l.otherKey ? `${l.name} is back on the list, but it still has the old key. Remove it, reset it and pair it again.` : `${l.name} is back.`);
};

const freed = (network, number, used) => used ? {
  doubt: `Number ${number} is still in doubt: a pairing with it had no clear end.`,
  network: `Number ${number} is free in ${network.name}. It stays in use in ${used.names.join(", ")}.`,
  light: `Number ${number} is not reserved any more. A light in Home Assistant still uses it.`,
  list: `Number ${number} is free after the next search. The bridge still names it from its last pairing.`,
}[used.why] || `Number ${number} is not reserved any more.` : `Number ${number} is free.`;

const free = (act, network, l) => confirmFirst(`Free number ${l.number}?`, [
  `Only if ${l.name} was reset or thrown away.`,
  "If the lamp still has this number, it reacts together with the next lamp that gets it.",
  "You cannot put it back after this. Nothing is sent to the lamp."], "Free the number", async () => {
  const answer = await act.call("networks/free", {network: network.id, numbers: [l.number], doubt: false});
  if (answer) toast(freed(network, l.number, answer.used[l.number]));
});

const freeDoubt = (act, network, number) => confirmFirst(`Free number ${number}?`, [
  "A pairing with this number had no clear end. Only free it if that lamp was reset or thrown away.",
  "If a lamp has this number, it reacts together with the next lamp that gets it.",
  "You cannot undo this. Nothing is sent to a lamp."], "Free the number", async () => {
  if (await act.call("networks/free", {network: network.id, numbers: [number], doubt: true})) toast(`Number ${number} is not in doubt any more.`);
});

const askBlock = async (act, network, l) => {
  const answer = await act.call("networks/block", {network: network.id, number: l.number});
  if (answer) cleanUp(true, answer.text);
};

const removedLinks = (act, network, l) => h("div", {class: "links"},
  h("button", {type: "button", class: "plain", k: `back-${network.id}-${l.number}`, "aria-label": `Put back: ${l.name}`, onclick: () => putBack(act, network, l)}, "Put back"),
  h("button", {type: "button", class: "plain", k: `free-${network.id}-${l.number}`, "aria-label": `This lamp was reset or thrown away: ${l.name}`, onclick: () => free(act, network, l)}, "This lamp was reset or thrown away"),
  h("button", {type: "button", class: "plain", k: `gone-${network.id}-${l.number}`, "aria-label": `What to delete from the bridge: ${l.name}`, onclick: () => askBlock(act, network, l)}, "What to delete from the bridge"));

const about = l => [l.typeText || "Kind not known", l.groups.join(", ")].filter(Boolean).join(" · ");

// On the page of a light in Home Assistant: the saved lamps with the same number, as far as its bridge can reach them. A light of
// this computer's Bluetooth says which network it belongs to.
export function savedCard(view, act, light) {
  if (!light.number || view.networksProblem) return null;
  const here = n => l => l.number === light.number && (light.network ? n.id === light.network : !l.bridges || l.bridges.includes(light.bridge));
  const found = view.networks.flatMap(n => [...n.lamps.filter(here(n)).map(l => [n, l, false]), ...n.removed.filter(here(n)).map(l => [n, l, true])]);
  if (!found.length) return null;
  return card(null, h("h2", null, "Saved in a network"),
    found.length > 1 && h("p", {class: "quiet"}, `More than one network has a lamp with number ${light.number}. Check the name.`),
    found.map(([n, l, gone]) => h("div", {class: "part"}, h("h3", null, l.name), h("p", {class: "quiet"}, `Number ${l.number} in ${n.name}. ${about(l)}`),
      gone ? [h("p", {class: "between"}, `This lamp is not on the list with this number any more. ${light.bluetooth ? "Its light leaves Home Assistant within a minute." : "Home Assistant shows the light until you delete it from the bridge's configuration."}`), removedLinks(act, n, l)]
        : h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `rename-${n.id}`, "aria-label": `Rename ${l.name} in ${n.name}`, onclick: () => rename(act, n, l)}, "Rename"),
          h("button", {type: "button", class: "plain", k: `remove-${n.id}`, "aria-label": `Remove ${l.name} from ${n.name}`, onclick: () => remove(act, n, [l])}, "Remove from the list"),
          h("a", {class: "plain", href: `#/network/${n.id}`, k: `open-${n.id}`}, "Open the network")))));
}

export function networkPage({view, now, act, render, go}, id) {
  const n = view.networks.find(x => x.id === id), back = {back: "#/networks"};
  if (view.networksProblem) return {top: topBar("Network", back), body: h("div", {class: "page"}, troubleCard({view, act}))};
  if (!n) return {top: topBar("Network", back), body: h("p", {class: "empty"}, "This network is not there any more.")};
  if (picked.network !== id) Object.assign(picked, {network: id, numbers: new Set()});
  for (const x of [...picked.numbers]) if (!n.lamps.some(l => l.number === x)) picked.numbers.delete(x);      // a lamp that comes back is not ticked
  const some = n.lamps.filter(l => picked.numbers.has(l.number)), all = some.length === n.lamps.length;
  const clear = () => { picked.numbers.clear(); render(); };
  const drop = () => confirmFirst(`Remove the network “${n.name}”?`, [
    n.key ? "Its key is deleted here. Without an export or the BRMesh app, nobody can get it back." : "The add-on does not know the key of this network.",
    n.lamps.length > 0 && `${count(n.lamps.length, "lamp")} ${n.lamps.length === 1 ? "goes" : "go"} with it. They are not reset and still react to the BRMesh app or another bridge.`,
    n.lamps.length + n.removed.length + n.unsure.length > 0 && "The add-on then no longer knows which numbers are in use.",
    n.key && "To keep it, cancel and use Export first."].filter(Boolean), n.lamps.length ? `Remove it with ${count(n.lamps.length, "lamp")}` : "Remove network", async () => {
    if (await act.call("networks/delete", {network: id, mark: n.mark})) { toast("The network is removed."); go("#/networks"); }
  });

  const lamps = card(null, h("h2", null, "Lamps"),
    n.lamps.length === 0 ? h("p", {class: "quiet"}, "No lamps in this network.") : [
      h("p", {class: "quiet"}, "Tick lamps to remove several at once."),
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
      h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "block", onclick: () => showBlock(act, id)}, "Block for ESPHome"))]);

  const removed = n.removed.length > 0 && card(null, h("h2", null, "Off the list"),
    h("p", {class: "quiet"}, `These lamps may still use these numbers. ${RESET}`),
    n.removed.map(l => h("div", {class: "part"}, h("h3", null, l.name), h("p", {class: "quiet"}, `Number ${l.number}, taken off ${age(l.at, now)}`),
      l.otherKey && h("p", {class: "caution"}, icon("warn"), "It was left behind when the key changed. No bridge reaches it, also if you put it back. Reset it and pair it again."), removedLinks(act, n, l))));

  return {top: topBar(n.name, {...back, actions: iconButton("edit", "Rename the network", () => rename(act, n))}),
    foot: some.length > 0 && h("div", {class: "stop pair-of"}, h("button", {type: "button", class: "outlined", k: "clear", onclick: clear}, "Cancel"),
      h("button", {type: "button", class: "primary", k: "remove", onclick: () => remove(act, n, some, () => picked.numbers.clear())}, `Remove ${count(some.length, "lamp")}`)),
    body: h("div", {class: "page"},
      card(null, h("div", {class: "head"}, h("div", null, h("h2", null, count(n.lamps.length, "lamp"))), keyPill(n)),
        h("div", {class: "links-row"}, h("a", {class: "tonal", href: "#/export", k: "export"}, icon("save"), "Export"),
          h("a", {class: "tonal", href: "#/pair", k: "pair"}, icon("add"), "Pair a lamp"))),
      (n.change || n.flash.length > 0) && h("a", {class: "card go", href: `#/rekey/${id}`, k: "rekey"}, h("span", {class: "badge dark"}, icon("key")), h("div", null,
        h("h2", null, n.change ? "The key is being changed" : "One step is left for the new key"), h("p", {class: "quiet"}, n.change ? moved(n) : "The configuration of the bridge still has the old one.")), icon("right")),
      lamps, removed,
      n.unsure.length > 0 && card(null, h("h2", null, "Numbers in doubt"), h("p", {class: "quiet"}, `A pairing had no clear end, so a lamp may have the number. The add-on keeps it for that lamp. ${RESET}`),
        n.unsure.map(x => h("div", {class: "part"}, h("h3", null, `Number ${x}`), h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `doubt-${x}`,
          "aria-label": `This lamp was reset or thrown away: number ${x}`, onclick: () => freeDoubt(act, n, x)}, "This lamp was reset or thrown away"))))),
      !n.change && !n.flash.length && n.key && card(null, h("h2", null, "Key"), h("p", {class: "quiet"}, "Did somebody get to see the key? You can give your lamps a new one."),
        h("div", {class: "links"}, h("a", {class: "plain", href: `#/rekey/${id}`, k: "rekey"}, "Change the key"))),
      card(null, h("h2", null, "Remove this network"), h("p", {class: "quiet"}, n.lamps.length ? "The add-on forgets its lamps and its key." : "It has no lamps."),
        h("div", {class: "links"}, h("button", {type: "button", class: "plain bad", k: "drop", onclick: drop}, "Remove network"))))};
}
