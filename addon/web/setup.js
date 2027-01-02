// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The first setup of a bridge that has no key yet. The add-on makes and sends the key: the page never sees it.
import {h, choose, icon, toast} from "./util.js";
import {count} from "./text.js";
import {startWith} from "./pair.js";

const NEW = "new", IMPORT = "import";
let busy = false;        // one tap is enough

async function give(b, {view, act, render}, network) {
  if (busy) return;
  busy = true;
  toast("Setting up…");
  const answer = await act.step("bridges/setup", {bridge: b.id, network}).finally(() => { busy = false; });
  if (!answer) return;
  const s = view.pair?.session;          // an old result would be in the way
  if (s && !["searching", "found", "joining"].includes(s.state)) await act.call("pair/stop", {session: s.id, state: s.state});
  startWith(b.id, answer.network);
  toast(`${b.name} is ready.`);
  location.hash = "#/add-light";
  render();                              // it can be that page already
}

// A try that got no clear answer goes on with the same key, so there is nothing to choose.
function setUp(b, ctx) {
  const {view} = ctx;
  if (view.setups[b.id].again) return give(b, ctx, null);
  const saved = view.networks.filter(n => n.key && !n.change);
  return choose("Set up", [...saved.map(n => [n.id, n.name, count(n.lamps.length, "lamp")]), [NEW, "New network", "For new lamps"], [IMPORT, "I have BRMesh lamps", "Import them"]], undefined,
    what => { if (what === IMPORT) location.hash = "#/import"; else give(b, ctx, what === NEW ? null : what); });
}

// What a bridge without a key shows: one line and one button. name: where more than one bridge can be meant.
export function setupLine(b, ctx, name) {
  if (!ctx.view.setups?.[b.id]) return null;
  const known = ctx.view.bridges.find(x => x.id === b.id), [text, verb] = known?.noKey ? ["No network", "Set up"] : ["Not confirmed", "Check"];
  return h("div", {class: "todo setup", k: `todo-${b.id}-setup`}, icon("key"), h("span", null, name ? `${b.name}: ${text.toLowerCase()}` : text),
    h("button", {type: "button", class: "plain", k: `setup-${b.id}`, "aria-label": `${verb} ${b.name}`, onclick: () => setUp(b, ctx)}, verb));
}
