// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Lights that stand for several lamps.
import {h, icon} from "./util.js";
import {count} from "./text.js";
import {badge, card, differs, fact, fold, help, rows, stateText, topBar} from "./parts.js";
import {controls, facts, nowCard, senderRow} from "./lamp.js";
import {link, onOff} from "./lamps.js";

const lampOf = (view, member) => view.lamps.find(l => l.id === member.id);
const nameOf = member => member.name || `Lamp ${member.number}`;

// How many of its lamps said that they show what they should. Nothing is said while nobody can know.
function confirmed(view, group) {
  const lamps = group.members?.map(m => lampOf(view, m));
  if (!lamps || group.effect || group.reach !== "ok") return null;
  const good = lamps.filter(l => l?.status === "confirmed").length, all = good === lamps.length;
  return (good || lamps.some(l => l && !["unconfirmed", "unknown", "not_heard"].includes(l.status)))
    && fact(null, all ? "good" : "", all && icon("check"), `${good} of ${lamps.length} confirmed`);
}

// One lamp of a group: its number, name and state, and a warning when it shows something else.
function member(view, group, m) {
  const lamp = lampOf(view, m);
  const about = (name, ...more) => h("span", {class: "about"}, h("span", null, name), h("small", {class: "line"}, more));
  if (!lamp) return h("li", {class: "chip"}, h("span", {class: "badge compact dark"}, m.number ? String(m.number) : icon("bulb")), about(nameOf(m), m.removed ? "removed from this app" : "no light of its own"));
  return h("li", null, h("a", {class: "chip", href: `#/lamp/${encodeURIComponent(lamp.id)}/${encodeURIComponent(group.id)}`, k: `m-${group.id}-${m.number}`},
    badge(lamp, "compact"), about(lamp.name, stateText(lamp), differs(lamp))));
}
// A bridge with older firmware doesn't tell them. One that is offline can't, and one that is up to date has nothing to tell.
const tooOld = (view, group) => view.bridges.some(b => b.id === group.device && b.online && b.firmware && b.firmware.state !== "current");
const members = (view, group) => group.members ? h("ul", {class: "mates"}, group.members.map(m => member(view, group, m)))
  : h("p", {class: "quiet"}, tooOld(view, group) ? "Lamps not known. Update the bridge." : "Lamps not known.");

// In the list: how many lamps, and which, as far as the line goes.
const who = ({members}) => h("span", {class: "who quiet"}, !members ? "Lamps not known yet" : count(members.length, "lamp") + (members.length ? `: ${members.map(nameOf).join(", ")}` : ""));

export function groupsPage({view, act, render}) {
  const groups = view.lamps.filter(l => l.kind === "group");
  const one = g => {
    const about = fold(`g-${g.id}`, `Lamps of ${g.name}`, render), color = g.reach === "ok" && g.shown?.on && (g.shown.color?.rgb || [235, 220, 197]);
    return h("li", null, card({class: "card group"}, h("div", {class: "lamp"},
      h("span", {class: `dot ${color ? "lit" : "none"}`, "aria-hidden": "true", style: color && {color: `rgb(${color})`}}),
      h("span", {class: "about"}, h("span", {class: "name"}, link(g)), h("span", {class: "line"}, h("b", null, stateText(g))), who(g)),
      onOff(g, act), about.button),
    about.shown && h("div", {class: "part", id: about.id}, members(view, g), g.area && g.areaOwn && h("p", {class: "quiet"}, `Area: ${g.area}`))));
  };
  return {top: topBar("Groups", {actions: help("About groups", "One command reaches all lamps of a group.", "Make groups in the bridge's ESPHome configuration (light_ids).")}),
    body: groups.length ? h("ul", {class: "cards"}, groups.map(one)) : h("p", {class: "empty"}, "No groups yet. Make them in ESPHome (light_ids).")};
}

export function groupPage(ctx, group, back = "#/groups") {
  const {view, act, hold} = ctx, fact = facts(group, view, act);
  return {top: topBar(group.name, {back}), body: h("div", {class: "page"},
    nowCard(ctx, group, {chips: [confirmed(view, group)], ask: "Ask its lamps", identify: "Identify (they blink)"}),
    group.reach !== "nokey" && controls([group.id], group.modes, group.shown, {act, hold}),
    card(null, h("h2", null, "Its lamps"), members(view, group)),
    card(null, h("h2", null, "What this light is"), rows([fact.kind, fact.area, senderRow(group, ctx)])))};
}
