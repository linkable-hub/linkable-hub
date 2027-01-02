// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The first setup of a bridge that has no key yet. The add-on makes and sends the key: the page never sees it.
import {h, choose, confirmFirst, icon, iconButton, toast} from "./util.js";
import {count} from "./text.js";
import {startWith} from "./pair.js";

const NEW = "new", IMPORT = "import";
let busy = false;        // one tap is enough

async function give(b, ctx, network, lost = []) {
  const {view, act, render} = ctx;
  if (busy) return;
  busy = true;
  toast("Setting up…");
  const answer = await act.step("bridges/setup", {bridge: b.id, network, lost}).finally(() => { busy = false; });
  if (!answer) return;
  if (answer.lost) { leave(b, answer.from, answer.lost, () => give(b, ctx, network, answer.lost)); return; }
  const s = view.pair?.session;          // an old result would be in the way
  if (s && !["searching", "found", "joining"].includes(s.state)) await act.call("pair/stop", {session: s.id, state: s.state});
  startWith(b.id, answer.network);
  toast(`${b.name} is ready.`);
  location.hash = "#/add-light";
  render();                              // it can be that page already
}

// done gets null for a new network. but: the ID of one to leave out.
const pick = (title, view, but, done) => choose(title, [...view.networks.filter(n => n.key && !n.change && n.id !== but).map(n => [n.id, n.name, count(n.lamps.length, "lamp")]),
  [NEW, "New network", "For new lamps"], [IMPORT, "I have BRMesh lamps", "Import them"]], undefined, what => { if (what === IMPORT) location.hash = "#/import"; else done(what === NEW ? null : what); });

// For a bridge that does not say its own name and is called something else in Home Assistant: that has its actions under the name in ESPHome.
export const chooseName = (b, {act}, then = () => {}) => choose("Name in ESPHome", b.freeActions.map(a => [a, a.replaceAll("_", "-")]), null,
  actions => act.bridge({bridge: b.id, actions}).then(done => done && then()), `Pick what “name:” says in the ESPHome configuration of ${b.name}.`);

// A try that got no clear answer goes on with the same key, so there is nothing to choose.
function setUp(b, ctx, named) {
  const {view} = ctx, now = view.bridges.find(x => x.id === b.id);
  if (!named && !now?.actions && now?.freeActions.length) return chooseName(now, ctx, () => setUp(b, ctx, true));
  if (view.setups[b.id].again) return give(b, ctx, null);
  return pick("Set up", view, null, network => give(b, ctx, network));
}

const leave = (b, from, lost, go) => confirmFirst(`Leave ${from}?`, [`${b.name} loses ${lost.length === 1 ? "lamp" : "lamps"} ${lost.join(", ")}.`], "Leave", go);

// lost: lamp numbers that the bridge still has the old key for, and that the user gives up.
async function change(b, {act}, from, network, lost = []) {
  if (busy) return;
  busy = true;
  toast("Changing…");
  const answer = await act.step("bridges/network", {bridge: b.id, from: from.id, network, lost}).finally(() => { busy = false; });
  if (answer?.lost) leave(b, from.name, answer.lost, () => change(b, {act}, from, network, answer.lost));
  else if (answer) toast("Saved.");
}

// The network of a bridge that was set up here. It can be another one until the first lamp is paired.
export function networkRow(b, ctx) {
  const has = ctx.view.setNetworks?.[b.id];
  return has && ["Network", has.name, has.free && iconButton("edit", "Set network", () => pick("Network", ctx.view, has.id, network => change(b, ctx, has, network)))];
}

// What a bridge without a key shows: one line and one button. name: where more than one bridge can be meant.
export function setupLine(b, ctx, name) {
  if (!ctx.view.setups?.[b.id]) return null;
  const known = ctx.view.bridges.find(x => x.id === b.id), [text, verb] = known?.noKey ? ["No network", "Set up"] : ["Not confirmed", "Check"];
  return h("div", {class: "todo setup", k: `todo-${b.id}-setup`}, icon("key"), h("span", null, name ? `${b.name}: ${text.toLowerCase()}` : text),
    h("button", {type: "button", class: "plain", k: `setup-${b.id}`, "aria-label": `${verb} ${b.name}`, onclick: () => setUp(b, ctx)}, verb));
}
