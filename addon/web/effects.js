// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Effects that the lamps run by themselves. What is chosen here stays until the page is closed.
import {h, icon, say} from "./util.js";
import {age, count} from "./text.js";
import {card, topBar} from "./parts.js";
import {slider} from "./lamp.js";

const pick = {lamps: new Set(), effect: null, speed: 50};
const HOW = [["fade", "Fading"], ["jump", "Jumping from color to color"], ["blink", "Blinking on and off"]];
const FLASHES = "Fast flashing lights. Can trigger seizures in people with photosensitive epilepsy.";

export function effectsPage({view, now, act, render, hold}) {
  const able = view.lamps.filter(l => l.effectBy && l.reach === "ok");
  // A lamp that cannot be reached for a moment stays chosen.
  const away = view.lamps.filter(l => l.reach !== "ok" && pick.lamps.has(l.id)), left = view.lamps.length - able.length - away.length;
  for (const id of pick.lamps) if (![...able, ...away].some(l => l.id === id)) pick.lamps.delete(id);
  const lamps = able.filter(l => pick.lamps.has(l.id)), running = view.lamps.filter(l => l.effect);
  const set = change => { Object.assign(pick, change); render(); };

  // Only what one of the chosen lamps can do.
  const byBridge = lamps.some(l => l.effectBy === "bridge");
  const own = new Map(lamps.flatMap(l => l.effectBy === "light" ? l.effects.map(e => [e.name, e]) : []));
  const usable = pick.effect && (pick.effect.preset ? byBridge : own.has(pick.effect.name));
  if (!usable && !away.length) pick.effect = null;
  const preset = view.presets.find(p => p.key === pick.effect?.preset);
  const flashes = preset ? preset.how !== "fade" || pick.speed >= view.fastFrom : own.get(pick.effect?.name)?.fast;

  const chip = (k, text, on, onclick) => h("button", {type: "button", class: "chip", k, "aria-pressed": String(on), onclick}, text);
  const lampChips = (label, some) => some.length > 0 && h("div", {class: "wrap", role: "group", "aria-label": label}, some.map(l => chip(`e-${l.id}`, l.reach === "ok" ? l.name : `${l.name} (not reachable)`, pick.lamps.has(l.id), () => {
    if (!pick.lamps.delete(l.id)) pick.lamps.add(l.id);
    render();
  })));
  const listed = view.lamps.filter(l => able.includes(l) || away.includes(l)), groups = listed.filter(l => l.kind === "group");
  const who = card(null, h("h2", null, "1. Lamps"),
    groups.length > 0 && h("h3", null, "Groups"), lampChips("Groups", groups), groups.length > 0 && h("h3", null, "Lights"), lampChips("Lights", listed.filter(l => l.kind !== "group")),
    left > 0 && h("p", {class: "quiet"}, `${count(left, "light")} not listed: no effects, not reachable, or the lamp number is not known yet.`));

  const effect = card(null, h("h2", null, "2. Effect"),
    !lamps.length && h("p", {class: "quiet"}, "Choose lamps first."),
    byBridge && HOW.map(([how, title]) => [h("h3", null, title), h("div", {class: "wrap", role: "group", "aria-label": title},
      view.presets.filter(p => p.how === how).map(p => chip(`f-${p.key}`, p.name, pick.effect?.preset === p.key, () => set({effect: {preset: p.key}}))))]),
    own.size > 0 && [h("h3", null, byBridge ? "Built into some of these lamps" : "Built into the lamp"), h("div", {class: "wrap", role: "group", "aria-label": "Built in"},
      [...own.values()].map(e => chip(`o-${e.name}`, e.name, pick.effect?.name === e.name, () => set({effect: {name: e.name}}))))]);

  say(usable && flashes ? `Warning. ${FLASHES}` : "");
  const start = usable && card(null, h("h2", null, "3. Start"),
    preset && h("div", {class: "head speed"}, h("div", null, h("h3", null, "Speed")), h("b", {class: "speed-now"}, String(pick.speed))),
    preset && slider({min: 1, max: view.speedMax, step: 1, k: "speed", live: v => {
      const node = document.querySelector(".speed-now");
      if (node) node.textContent = String(v);
    }}, pick.speed, "Speed", v => `${v} of ${view.speedMax}`, v => set({speed: v}), hold),
    preset && h("div", {class: "ends quiet", "aria-hidden": "true"}, h("span", null, "Slow"), h("span", null, "Fast")),
    flashes && h("p", {class: "caution", id: "flashes"}, icon("warn"), FLASHES),
    !preset && !flashes && h("p", {class: "quiet"}, "Flashing: not known yet"),
    preset && !preset.tried && h("p", {class: "quiet"}, "This one was not yet tried with a real lamp."),
    h("button", {type: "button", class: "tonal", k: "start", "aria-describedby": flashes ? "flashes" : null, onclick: () => act.effect(lamps.map(l => l.id), preset ? {preset: preset.key, speed: pick.speed} : pick.effect)},
      icon("play"), "Start"));

  const runs = running.length > 0 && card(null, h("h2", null, "Started"), h("ul", {class: "members"}, running.map(l => h("li", null, h("span", null, l.name),
    h("span", {class: "quiet"}, l.effect.name, l.effect.at && `, ${age(l.effect.at, now)}`, l.effect.changed && ". Home Assistant shows something else since")))),
  running.some(l => l.effect.fast) && h("p", {class: "caution"}, icon("warn"), h("span", null, h("b", null, running.filter(l => l.effect.fast).map(l => l.name).join(", ")), `: ${FLASHES}`)),
  h("p", {class: "quiet"}, "FastCon lamps do not tell whether they run an effect. The add-on lists what it started."));

  // Lamps that were not picked here run one too, for example after the page was loaded again: Stop is for them as well, and says so.
  const picked = new Set(lamps.flatMap(l => [l.id, ...(l.members || []).map(m => m.id)])), others = running.some(l => !picked.has(l.id));
  const ends = [...new Set([...running, ...lamps].map(l => l.id))];
  const stop = ends.length > 0 && h("div", {class: "stop"}, h("button", {type: "button", class: "big", k: "stop", onclick: () => act.effectEnd(ends)}, icon("stop"), others ? `Stop all (${count([...running, ...lamps].filter((l, i, all) => !l.members && all.indexOf(l) === i).length || ends.length, "light")})` : "Stop"));
  return {top: topBar("Effects"), foot: stop, body: h("div", {class: "page effects"},
    h("p", {class: "quiet"}, "An effect runs inside each lamp, which goes on by itself. A show is played by the bridge across the lamps. Stop sends the look from before the effect."),
    listed.length || running.length ? [runs, who, effect, start] : h("p", {class: "empty"}, "No lamp here can run effects as far as the add-on knows."))};
}
