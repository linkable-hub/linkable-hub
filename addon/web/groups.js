// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Lights that stand for several lamps.
import {h, icon} from "./util.js";
import {ASK_PROBLEM, REACH, count} from "./text.js";
import {badge, card, rows, stateText, topBar} from "./parts.js";
import {controls, effectNote, facts} from "./lamp.js";
import {link, onOff} from "./lamps.js";

const lampOf = (view, member) => view.lamps.find(l => l.id === member.id);
const nameOf = member => member.name || `Lamp ${member.number}`;

// How many of its lamps said that they show what was asked for. Nothing is said while nobody can know.
function confirmed(view, group) {
  const lamps = group.members?.map(m => lampOf(view, m));
  if (!lamps || group.effect) return null;
  const good = lamps.filter(l => l?.status === "confirmed").length;
  if (good === lamps.length) return h("span", {class: "status good"}, icon("check"), good === 1 ? "Its lamp confirmed" : `All ${good} lamps confirmed`);
  return lamps.some(l => l && !["unconfirmed", "unknown", "not_heard"].includes(l.status)) ? h("span", {class: "status"}, `${good} of ${count(lamps.length, "lamp")} confirmed`) : null;
}

export function groupsPage({view, act}) {
  const groups = view.lamps.filter(l => l.kind === "group");
  const one = g => h("li", null, card({class: "card lamp group"}, badge(g, "normal"),
    h("span", {class: "about"}, h("span", {class: "name"}, link(g)),
      h("span", {class: "line"}, h("b", null, stateText(g)), g.reach === "ok" && confirmed(view, g)),
      h("span", {class: "quiet"}, g.members ? `${count(g.members.length, "lamp")}: ${g.members.map(nameOf).join(", ")}` : "Members not known yet"),
      g.area && h("span", {class: "quiet cut"}, g.area)),
    onOff(g, act)));
  return {top: topBar("Groups"), body: h("div", {class: "page wide"},
    h("p", {class: "quiet"}, "A group is one light for several lamps: one command reaches them all. Open it for brightness and color."),
    groups.length ? h("ul", {class: "cards roomy"}, groups.map(one)) : h("p", {class: "empty"}, "No groups yet. You make them in the bridge's configuration (light_ids)."),
    groups.some(g => !g.members) && h("p", {class: "quiet"}, "Which lamps belong to a group is told by newer bridge firmware."))};
}

export function groupPage({view, act, hold}, group) {
  const {members} = group, fact = facts(group, view, act);
  const status = card(null, h("div", {class: "sum"}, badge(group, "roomy"), h("p", null, group.reach === "ok" ? stateText(group) : REACH[group.reach][1])),
    h("p", {class: "line"}, group.reach === "ok" && confirmed(view, group)),
    group.reach === "ok" && effectNote(group, act),
    group.askProblem ? h("p", {class: "quiet"}, ASK_PROBLEM[group.askProblem])
      : h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "ask", onclick: () => act.ask([group.id])}, "Ask its lamps"),
        h("button", {type: "button", class: "plain", k: "identify", onclick: () => act.identify([group.id])}, "Identify (they blink)")));
  const who = card(null, h("h2", null, "Its lamps"), members
    ? h("ul", {class: "members"}, members.map(m => {
      const lamp = lampOf(view, m);
      return h("li", null, lamp ? [badge(lamp, "compact"), h("a", {href: `#/lamp/${encodeURIComponent(lamp.id)}/${encodeURIComponent(group.id)}`, k: `m-${m.number}`}, lamp.name), h("span", {class: "quiet"}, stateText(lamp))]
        : [h("span", {class: "badge compact dark"}, String(m.number)), h("span", null, nameOf(m)), h("span", {class: "quiet"}, "has no light of its own")]);
    }))
    : h("p", {class: "quiet"}, "Members not known yet. Newer bridge firmware tells them; until then they are in the bridge's configuration (light_ids)."));
  const what = card(null, h("h2", null, "What this light is"), rows([fact.kind, fact.area, ["Bridge", group.bridge]]));
  return {top: topBar(group.name, {back: "#/groups"}), body: h("div", {class: "page"}, status, controls([group.id], group.modes, group.shown, {act, hold, group: true}), who, what)};
}
