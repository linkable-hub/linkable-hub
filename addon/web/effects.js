// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Effects that the lamps run by themselves. What is chosen here stays until the page is closed.
import {h, icon} from "./util.js";
import {age, count} from "./text.js";
import {card, help, topBar} from "./parts.js";
import {slider} from "./lamp.js";

const pick = {lamps: new Set(), effect: null, speed: 50, choosing: false, single: false};
const HOW = [["fade", "Fading"], ["jump", "Jumping from color to color"], ["blink", "Blinking on and off"]];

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

  const chip = (k, text, on, onclick) => h("button", {type: "button", class: "chip", k, "aria-pressed": String(on), onclick}, text);
  const listed = view.lamps.filter(l => able.includes(l) || away.includes(l)), groups = listed.filter(l => l.kind === "group"), single = listed.filter(l => l.kind !== "group");
  const chosen = listed.filter(l => pick.lamps.has(l.id)), nameOf = l => l.reach === "ok" ? l.name : `${l.name} (not reachable)`;
  // The first group is mostly the whole choice: then the effects come up at once.
  const settle = () => {
    Object.assign(pick, {choosing: false, single: false});
    render();
    document.querySelector("[data-k=change]")?.focus({preventScroll: true});
    scrollTo(0, 0);
  };
  const lampChips = (label, some) => h("div", {class: "wrap", role: "group", "aria-label": label}, some.map(l => chip(`e-${l.id}`, nameOf(l), pick.lamps.has(l.id), () => {
    const first = !pick.lamps.size;
    if (!pick.lamps.delete(l.id)) pick.lamps.add(l.id);
    if (first && l.kind === "group") return settle();
    pick.choosing = true;
    render();
  })));
  const few = single.filter(l => pick.lamps.has(l.id)).length, spread = pick.single || !groups.length;
  const names = chosen.length > 3 ? [...chosen.slice(0, 2).map(nameOf), `${chosen.length - 2} more`] : chosen.map(nameOf);
  const who = chosen.length > 0 && !pick.choosing
    ? card({class: "card chosen"}, h("h2", null, h("span", {class: "hidden"}, "Lamps: "), names.join(", ")),
      h("button", {type: "button", class: "plain", k: "change", "aria-label": "Change the lamps", onclick: () => { Object.assign(pick, {choosing: true, single: few > 0}); render(); }}, "Change"))
    : card(null, h("h2", null, "Which lamps?"), groups.length > 0 && lampChips("Groups", groups),
      groups.length > 0 && single.length > 0 && h("button", {type: "button", class: "opener", k: "single", "aria-expanded": String(spread), "aria-controls": "single", onclick: () => set({single: !spread})},
        `${count(single.length, "lamp")}${few ? `, ${few} chosen` : ""}`, icon(spread ? "up" : "down")),
      spread && h("div", {id: "single"}, single.length > 0 && lampChips("Lights", single),
        left > 0 && h("p", {class: "quiet"}, `${count(left, "light")} not listed: no effects, not reachable, or no lamp number yet.`)),
      chosen.length > 0 && h("button", {type: "button", class: "tonal", k: "done", onclick: settle}, `Done, ${chosen.length} chosen`));

  const effect = lamps.length > 0 && card(null, h("h2", null, "Effect"),
    byBridge && HOW.map(([how, title]) => [h("h3", null, title), h("div", {class: "wrap", role: "group", "aria-label": title},
      view.presets.filter(p => p.how === how).map(p => chip(`f-${p.key}`, p.name, pick.effect?.preset === p.key, () => set({effect: {preset: p.key}}))))]),
    own.size > 0 && [h("h3", null, byBridge ? "Built into some of these lamps" : "Built into the lamp"), h("div", {class: "wrap", role: "group", "aria-label": "Built in"},
      [...own.values()].map(e => chip(`o-${e.name}`, e.name, pick.effect?.name === e.name, () => set({effect: {name: e.name}}))))],
    usable && preset && !preset.tried && h("p", {class: "quiet"}, "This one was not yet tried with a real lamp."));

  const runs = running.length > 0 && card(null, h("h2", null, "Started here"), h("ul", {class: "members"}, running.map(l => h("li", null, h("span", null, l.name),
    h("span", {class: "quiet"}, l.effect.name, l.effect.at && `, ${age(l.effect.at, now)}`, l.effect.changed && ". Home Assistant shows something else since")))),
  h("p", {class: "quiet"}, "The lamps do not tell whether an effect still runs."));

  // Lamps that were not picked here run one too, for example after the page was loaded again: Stop is for them as well, and says so.
  const picked = new Set(lamps.flatMap(l => [l.id, ...(l.members || []).map(m => m.id)])), others = running.some(l => !picked.has(l.id));
  const ends = [...new Set([...running, ...lamps].map(l => l.id))];
  const speed = usable && preset && h("div", {class: "line-of"}, h("h2", null, "Speed"), h("small", {"aria-hidden": "true"}, "Slow"), slider({min: 1, max: view.speedMax, step: 1, k: "speed", live: v => {
      const node = document.querySelector(".level");
      if (node) node.textContent = String(v);
    }}, pick.speed, "Speed", v => `${v} of ${view.speedMax}`, v => set({speed: v}), hold), h("small", {"aria-hidden": "true"}, "Fast"), h("b", {class: "level"}, String(pick.speed)));
  const start = usable && h("button", {type: "button", class: "big start", k: "start", onclick: () => act.effect(lamps.map(l => l.id), preset ? {preset: preset.key, speed: pick.speed} : pick.effect)}, icon("play"), "Start");
  const stop = ends.length > 0 && h("button", {type: "button", class: "big", k: "stop", onclick: () => act.effectEnd(ends)}, icon("stop"), others ? `Stop all (${count([...running, ...lamps].filter((l, i, all) => !l.members && all.indexOf(l) === i).length || ends.length, "light")})` : "Stop");
  return {top: topBar("Effects", {actions: help("About effects", "An effect runs inside each lamp, which goes on by itself. A show is played by the bridge across the lamps.", "Stop sends the look from before the effect.")}),
    foot: (start || stop) && h("div", {class: "stop"}, speed, start, stop), body: h("div", {class: "page effects"},
      listed.length || running.length ? [listed.length > 0 && who, effect, runs] : h("p", {class: "empty"}, "No lamp here can run effects as far as the add-on knows."))};
}
