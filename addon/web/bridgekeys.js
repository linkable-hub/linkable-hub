// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Gets the key that a bridge already has. The add-on saves it: the page never sees a key.
import {h, choose, icon, toast} from "./util.js";
import {count} from "./text.js";

const more = n => `${count(n.lamps, "lamp")} added to ${n.name}`;
const WHAT = {saved: n => n.lamps ? more(n) : `Already saved: ${n.name}`, filled: n => `Key saved: ${n.name}${n.lamps ? `. ${more(n)}` : ""}`, new: n => `Added: ${n.name}, ${count(n.lamps, "lamp")}`};

// chosen: key number -> the network that it belongs to, or null for a new one. The add-on asks where it can't know, and before it replaces a typed key.
function ask(bridge, act, chosen, {key, several, networks, new: fresh}) {
  const wrong = !fresh && networks.length === 1 && networks[0].typed && networks[0];
  choose(wrong ? `${wrong.name} has another key` : several ? `Save key ${key} as` : "Save as",
    [...networks.map(n => [n.id, wrong ? (several ? `Use key ${key} of this bridge` : "Use the key of this bridge") : n.name, n.typed && !wrong && "Replaces its key"]), ...fresh ? [[null, "A new network"]] : []], undefined,
    id => get(bridge, act, {...chosen, [key]: id}));
}

async function get(bridge, act, chosen = {}) {
  const answer = await act.step("networks/bridge-key", {bridge, chosen});
  if (answer?.ask) ask(bridge, act, chosen, answer.ask);
  else if (answer) toast([...answer.networks.map(n => WHAT[n.what](n)), ...(answer.other ?? []).map(n => `${n} has another key`),
    answer.unclear > 0 && `${count(answer.unclear, "lamp")} left out: key not clear`, answer.reserved > 0 && `${count(answer.reserved, "lamp")} left out: number reserved`].filter(Boolean).join(". "));
}

export const askKeys = ({view, act}) => view.askKeys?.map(b => h("button", {type: "button", class: "plain ask-key", k: `key-${b.id}`, onclick: () => get(b.id, act)}, icon("key"), `Get the key from ${b.name}`));
