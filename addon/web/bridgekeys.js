// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Gets the key that a bridge already has. The add-on saves it: the page never sees a key.
import {h, choose, icon, toast} from "./util.js";
import {count} from "./text.js";

const more = n => `${count(n.lamps, "lamp")} added to ${n.name}`;
const WHAT = {saved: n => n.lamps ? more(n) : `Already saved: ${n.name}`, filled: n => `Key saved: ${n.name}${n.lamps ? `. ${more(n)}` : ""}`, new: n => `Added: ${n.name}, ${count(n.lamps, "lamp")}`};

// chosen: key number -> the network that it belongs to, or null for a new one. The add-on asks only where it can't know.
async function get(bridge, act, chosen = {}) {
  const answer = await act.step("networks/bridge-key", {bridge, chosen});
  if (answer?.ask) choose(answer.ask.several ? `Save key ${answer.ask.key} as` : "Save as", [...answer.ask.networks.map(n => [n.id, n.name]), [null, "A new network"]], undefined,
    id => get(bridge, act, {...chosen, [answer.ask.key]: id}));
  else if (answer) toast([...answer.networks.map(n => WHAT[n.what](n)), 
    answer.unclear > 0 && `${count(answer.unclear, "lamp")} left out: key not clear`, answer.reserved > 0 && `${count(answer.reserved, "lamp")} left out: number reserved`].filter(Boolean).join(". "));
}

export const askKeys = ({view, act}) => view.askKeys?.map(b => h("button", {type: "button", class: "plain ask-key", k: `key-${b.id}`, onclick: () => get(b.id, act)}, icon("key"), `Get the key from ${b.name}`));
