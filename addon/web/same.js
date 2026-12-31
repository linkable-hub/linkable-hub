// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// One lamp that several bridges reach: which bridge is used, and the question whether two lights are the same lamp.
import {h, icon, iconButton, choose, confirmFirst, natural} from "./util.js";
import {age, count, look} from "./text.js";
import {badge, card, fold, rows, signalChip, signalFact, topBar} from "./parts.js";
import {facts} from "./lamp.js";

const WHY = {
  link: "The same lamp, because the two bridges are linked and both have it with this number.",
  network: "The same lamp, because both reach it with this number in the same saved network.",
  user: "The same lamp, because you said so.",
};
const JUDGED = {confirmed: "Confirmed", different: "The lamp shows something else", no_answer: "No answer", asking: "Asking"};
const numberOf = light => light.number ? `number ${light.number}` : "number not known";

// One bridge that hears a lamp: a line with the signal, and the rest behind an arrow. mark: beside the name; more: further details.
function heardLine(s, {now, render}, key, {mark, more} = {}) {
  const range = s.rssi ? `${s.rssi[0]} to ${s.rssi[2]} dBm` : s.best !== null && s.best !== undefined && `best ${s.best} dBm`, heard = s.signal !== null && s.signal !== undefined;
  const known = [heard && range && ["Signal range", range], s.queries > 0 && ["Answers", `${s.answered ?? 0} of ${count(s.queries, "question")}`],
    s.heardAt && ["Last heard", age(s.heardAt, now)], s.verdict && ["Last command", JUDGED[s.verdict]]].filter(Boolean);
  const about = (known.length > 0 || more) && fold(`s-${key}`, `Details of ${s.bridge}`, render);
  return h("div", {class: "part hears"}, h("div", {class: "sum"}, h("h3", null, s.bridge, mark), heard ? signalFact(null, s.signal) : signalChip(null), about && about.button),
    about?.shown && h("div", {id: about.id}, more, known.length > 0 && rows(known)));
}
const titled = (act, lamp, props, title) => h("div", {class: lamp.askProblem ? "" : "titled"}, h("h2", props, title), !lamp.askProblem && iconButton("refresh", "Refresh numbers", () => act.stats([lamp.id]), {k: "stats"}));

export const signalCard = (ctx, lamp) => card(null, titled(ctx.act, lamp, null, "Signal at each bridge"),
  (lamp.signals.length ? lamp.signals : [{bridge: lamp.bridge, rssi: null, signal: null}]).map(s => heardLine(s, ctx, `${lamp.id}|${s.bridge}`)));

export const pickWay = (act, lamp) => choose("Send commands through", [[null, "Automatic", "The bridge that reaches the lamp best."],
  ...lamp.ways.map(w => [w.id, w.bridge, w.reach === "ok" ? null : "Offline now"])], lamp.pinned, way => act.way(lamp.id, way));

export function waysCard(ctx, lamp) {
  const {view, act} = ctx, used = lamp.ways.find(w => w.id === lamp.used), pinned = lamp.ways.find(w => w.id === lamp.pinned);
  const apart = w => act.same(lamp.ways.filter(o => o !== w).map(o => [w.id, o.id]), false);
  const details = w => { const fact = facts(w, view, act, w.bridge); return [
    h("p", {class: "quiet"}, `Light in Home Assistant: ${w.name}. ${w.reach === "ok" ? `It shows: ${look(w.shown, true) || "not known yet"}.` : w.reach === "offline" ? "This bridge is offline." : "It is not available."}`),
    rows([fact.number, fact.kind]), w.why && [h("p", {class: "quiet"}, WHY[w.why]), h("div", {class: "links"},
      h("button", {type: "button", class: "plain", k: `apart-${w.id}`, "aria-label": `Not the same lamp: ${w.name}, ${w.bridge}`, onclick: () => apart(w)}, "Not the same lamp"))]]; };
  return card({"aria-labelledby": "ways"}, titled(act, lamp, {id: "ways"}, `${lamp.ways.length} bridges reach this lamp`),
    rows([["Send commands from", pinned ? pinned.bridge : ["Automatic", h("small", null, `now ${used.bridge}`)], iconButton("edit", "Choose the bridge", () => pickWay(act, lamp))]]),
    pinned && pinned !== used && h("p", {class: "caution"}, icon("warn"), `${pinned.bridge} can't reach the lamp now. Until it can, commands go through ${used.bridge}.`),
    lamp.sender?.note && h("p", {class: "caution"}, icon("warn"), lamp.sender.note),
    lamp.ways.map(w => heardLine(w, ctx, w.id, {mark: w === used && h("span", {class: "status good"}, icon("check"), "In use"), more: details(w)})),
    lamp.signals.map(s => heardLine(s, ctx, `${lamp.id}|${s.bridge}`, {more: h("p", {class: "quiet"}, "Hears the lamp, but has no light for it.")})));
}

// Lamps that this one could be too: at another bridge, and not with another number.
function others(view, lamp) {
  const bridges = l => l.ways.length ? l.ways.map(w => w.device) : [l.device], mine = bridges(lamp);
  return view.lamps.filter(l => l !== lamp && l.kind !== "group" && !(l.number && lamp.number && l.number !== lamp.number)
      && !bridges(l).some(b => mine.includes(b)) && !lamp.notSame.some(n => n.lamps.some(o => o.id === l.id)))
    .sort((a, b) => (b.number === lamp.number) - (a.number === lamp.number) || natural(a.name, b.name));
}

// Under "What this lamp is": what the user can say, or take back.
export function sameLinks({view, act}, lamp) {
  if (!view.severalBridges) return null;
  const could = others(view, lamp);
  return [lamp.notSame.map(n => h("div", {class: "part"}, h("p", null, `Not the same lamp as ${n.lamps.map(l => `${l.name}, ${l.bridge}`).join(", or ")}. You said so.`),
    h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: `undo-${n.lamps[0].id}`, "aria-label": `Undo: not the same lamp as ${n.lamps.map(l => l.name).join(", or ")}`,
      onclick: () => act.same(n.pairs, null)}, "Undo")))),
  could.length > 0 && h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "same", onclick: () => choose("The same lamp as",
    could.map(l => [l.id, l.name, `${l.bridge}, ${numberOf(l)}`]), undefined, id => act.same([[lamp.id, id]], true))}, "Another bridge has this lamp too"))];
}

export const sameNote = view => view.questions.length > 0 && h("div", {class: "tell"},
  h("p", null, view.questions.length === 1 ? "One lamp may be listed twice." : `${view.questions.length} lamps may be listed twice.`),
  h("a", {class: "plain", href: "#/same", k: "same"}, "Check"));

export function samePage({view, act}) {
  const top = topBar("Listed twice?", {back: "#/lights"});
  // One card for each two bridges: with many lamps, one answer can do for all of them.
  const pairs = new Map();
  for (const q of view.questions) {
    const key = JSON.stringify(q.lights.map(l => l.bridge).sort());
    pairs.set(key, [...pairs.get(key) || [], q]);
  }
  const answer = async (some, same) => {
    await act.same(some.map(q => q.lights.map(l => l.id)), same);
    if (!document.activeElement || document.activeElement === document.body) (document.querySelector("main [data-k^=yes-]") || document.querySelector("h1"))?.focus();
  };
  const blinks = light => { const l = view.lamps.find(x => x.id === light.lamp); return l && !l.askProblem && !l.bluetooth && l.reach === "ok"; };
  const one = q => {
    const [a, b] = q.lights, id = `${a.id}|${b.id}`, about = `${a.name} and ${b.name}`;
    return h("div", {class: "part", role: "group", "aria-label": about}, h("ul", {class: "twins"}, q.lights.map(l => h("li", null, badge({...l, shown: null}, "normal"),
      h("span", {class: "about"}, h("a", {href: `#/lamp/${encodeURIComponent(l.lamp)}`, k: `q-${id}-${l.id}`}, l.name), h("span", {class: "quiet"}, [l.bridge, l.area].filter(Boolean).join(" · "))),
      blinks(l) && iconButton("eye", `Identify ${l.name}, ${l.bridge} (blinks)`, () => act.identify([l.lamp]))))),
    h("p", {class: "quiet"}, q.why === "number" ? "Both have the same number, but that can also be two lamps in two networks." : "Both have the same name, but a number is missing."),
    h("div", {class: "links-row"}, h("button", {type: "button", class: "tonal", k: `yes-${id}`, "aria-label": `These are the same lamp: ${about}`, onclick: () => answer([q], true)}, "These are the same lamp"),
      h("button", {type: "button", class: "tonal", k: `no-${id}`, "aria-label": `Not the same lamp: ${about}`, onclick: () => answer([q], false)}, "Not the same lamp")));
  };
  const all = (some, names) => confirmFirst(`All ${some.length} are the same?`, [`Say yes only if ${names} control the same lamps.`,
    "Each two lights become one lamp on this page. Nothing changes in Home Assistant.", "You can undo it for each lamp, on its page."], "All are the same", () => answer(some, true));
  const body = !view.questions.length ? h("p", {class: "empty"}, "Nothing to check. No lamp seems to be listed twice.") : h("div", {class: "page"},
    card(null, h("p", null, "Two bridges may control the same lamp. The add-on can't be sure here, so please tell it."),
      h("p", {class: "quiet"}, "To find out, let one blink or switch it, and see which lamp reacts. You can change your answer later on the lamp's page.")),
    [...pairs].map(([key, some]) => {
      const names = JSON.parse(key).join(" and "), numbered = some.filter(q => q.why === "number");
      return card(null, h("h2", null, names), some.map(one), numbered.length > 1 && h("div", {class: "part links"},
        h("button", {type: "button", class: "plain", k: `all-${key}`, onclick: () => all(numbered, names)}, `All ${numbered.length} with the same number are the same`)));
    }));
  return {top, body};
}
