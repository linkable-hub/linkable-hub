// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// One lamp, or the controls for several lamps at once.
import {h, icon, iconButton, choose, askNumber, rgbOf, hueOf} from "./util.js";
import {ASK_PROBLEM, COLORS, REACH, STATUS, age, count, levelOf, look, percent} from "./text.js";
import {badge, card, reach, rows, topBar} from "./parts.js";
import {list} from "./lamps.js";
import {savedCard} from "./network.js";
import {pickArea} from "./areas.js";
import {sameLinks, signalParts, waysCard} from "./same.js";

const own = {};      // lamp id(s) -> color on the sliders, until the page is left

export function slider(props, value, label, text, send, hold) {
  let timer, moved = false;
  // A drag that ends where it began fires no change event, so the end of the touch counts too. It comes before the change event.
  const release = () => {
    for (const kind of ["pointerup", "pointercancel"]) removeEventListener(kind, release);
    setTimeout(() => { if (moved && !timer) { moved = false; hold(false, true); } }, 50);
  };
  const input = h("input", {type: "range", "aria-label": label, "aria-valuetext": text(value), ...props, value,
    style: {"--at": `${(value - props.min) / (props.max - props.min) * 100}%`},
    onpointerdown: () => {
      for (const kind of ["pointerup", "pointercancel"]) addEventListener(kind, release);
    },
    onblur: release,
    oninput: () => {
      moved = true;
      hold(true);
      const v = Number(input.value);
      input.style.setProperty("--at", `${(v - props.min) / (props.max - props.min) * 100}%`);
      input.setAttribute("aria-valuetext", text(v));
      props.live?.(v);
    },
    // A short wait, so that arrow keys do not send a command for every step.
    onchange: () => {
      hold(true);
      clearTimeout(timer);
      timer = setTimeout(() => { timer = 0; hold(false); send(Number(input.value)); }, 350);
    }});
  return input;
}

export function controls(ids, modes, shown, ctx, ask) {
  const {act, hold} = ctx, key = ids.join();
  const head = (sign, title, text, value, live) => h("div", {class: "head"}, icon(sign),
    h("div", null, h("h2", null, title), h("p", null, text)), value !== undefined && h("b", {class: live || ""}, value),
    ask && iconButton("refresh", `Ask lamp: ${title}`, ask.go, {disabled: !!ask.problem}));
  const button = (text, change, more) => h("button", {type: "button", class: "tonal", k: `b-${text}`, onclick: () => act.light(ids, change),
    ...more}, text);
  const one = ids.length === 1;
  const known = v => one ? v ?? "Not known yet" : undefined;
  const level = shown ? shown.on ? shown.brightness && percent(shown.brightness) : 0 : null;
  const parts = [card(null, head("power", "State", one && !ctx.group ? "Turns the lamp on or off." : "Turns the lamps on or off.", known(shown && (shown.on ? "On" : "Off"))),
    h("div", {class: "buttons"}, button("On", {on: true}), button("Off", {on: false})))];

  if (modes.brightness) {
    const value = known(level === null || level === undefined ? null : `${level}%`);
    const dim = p => act.light(ids, p ? {on: true, brightness: levelOf(p)} : {on: false});
    parts.push(card(null, head("sun", "Brightness", "How bright the light is. 0% turns it off.", value, "level"),
      h("div", {class: "buttons five"}, [0, 25, 50, 75, 100].map(p =>
        h("button", {type: "button", class: "tonal", k: `p-${p}`, onclick: () => dim(p)}, `${p}%`))),
      slider({min: 0, max: 100, step: 1, k: "dim", class: level === null || level === undefined ? "unset" : "", live: v => {
        const node = document.querySelector(".level");
        if (node) node.textContent = `${v}%`;
      }}, level ?? 50, "Brightness", v => `${v}%`, dim, hold)));
  }
  if (modes.color) {
    const rgb = shown?.color?.rgb;
    const [hue, strength] = own[key] || (rgb ? hueOf(rgb) : [0, 1]);
    const send = (a, b) => { own[key] = [a, b]; act.light(ids, {on: true, color: {rgb: rgbOf(a, b)}}); };
    const now = [hue, strength], unset = rgb || own[key] ? "" : "unset";
    const strip = h("div", {class: "strip", style: {background: `linear-gradient(90deg, #FFF, rgb(${rgbOf(hue, 1)}))`}});
    parts.push(card(null, head("drop", "Color", "Pick a color, or set your own below."),
      h("div", {class: "swatches"}, COLORS.map(([name, at]) => h("button", {type: "button", class: "swatch", k: `w-${name}`, "aria-label": name,
        title: name, "aria-pressed": String(!!rgb && shown.on && Math.abs(hueOf(rgb)[0] - at) < 8 && hueOf(rgb)[1] > 0.95),
        style: {background: `rgb(${rgbOf(at, 1)})`}, onclick: () => send(at, 1)}))),
      h("h3", null, "Shade"), h("div", {class: "strip hues"}),
      slider({min: 0, max: 359, step: 1, k: "hue", class: unset, live: v => {
        now[0] = v;
        own[key] = now;
        strip.style.setProperty("background", `linear-gradient(90deg, #FFF, rgb(${rgbOf(v, 1)}))`);
      }}, hue, "Shade", v => `${v} degrees`, v => send(v, now[1]), hold),
      h("h3", null, "Strength"), strip,
      slider({min: 0, max: 100, step: 1, k: "strength", class: unset, live: v => { now[1] = v / 100; own[key] = now; }}, Math.round(strength * 100), "Strength", v => `${v}%`,
        v => send(now[0], v / 100), hold)));
  }
  if (modes.white || modes.warm) {
    const [low, high] = modes.warm || [];
    parts.push(card(null, head("white", "White", modes.warm ? "White light, cold to warm." : "Plain white light."),
      h("div", {class: "buttons"}, modes.warm
        ? [["Cold", high], ["Neutral", Math.round((low + high) / 2)], ["Warm", low]].map(([t, kelvin]) => button(t, {on: true, color: {kelvin}}))
        : button("White light", {on: true, color: {white: true}}))));
  }
  return parts;
}

export function severalPage({view, act, hold}) {
  const lamps = view.lamps.filter(l => list.picked.has(l.id));
  const top = topBar(count(lamps.length, "lamp"), {back: "#/lights"});
  if (!lamps.length) return {top, body: h("p", {class: "empty"}, "No lamp is selected.")};
  const can = name => lamps.some(l => l.modes[name]);
  const warm = lamps.map(l => l.modes.warm).filter(Boolean);
  const modes = {brightness: can("brightness"), color: can("color"), white: can("white"),
    warm: !can("white") && warm.length ? [Math.max(...warm.map(w => w[0])), Math.min(...warm.map(w => w[1]))] : null};
  if (modes.warm && modes.warm[0] >= modes.warm[1]) modes.warm = null;
  return {top, body: h("div", {class: "page"},
    card(null, h("p", null, lamps.map(l => l.name).join(", ")), h("p", {class: "quiet"}, "A lamp that cannot do something is left out."),
      h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "area", onclick: () => pickArea({view, act}, lamps)}, "Set area"))),
    controls(lamps.map(l => l.id), modes, null, {act, hold}))};
}

// What the light stands for, and its area: also for groups.
// lamp: also one of the lights of a lamp (lamp.ways); at: its bridge, for the names of the buttons then.
export function facts(lamp, view, act, at) {
  const KINDS = {lamp: "One lamp", group: "Several lamps"}, id = lamp.id, areas = new Set((lamp.ways || []).map(w => w.area));
  const set = change => act.lamp({lamp: id, number: lamp.typedNumber, kind: lamp.typedKind, ...change});
  const edit = (label, go) => iconButton("edit", at ? `${label}, ${at}` : label, go, at && {k: `${label}-${id}`});
  const differs = lamp.kind !== "group" && !lamp.bluetooth && lamp.typedNumber && lamp.toldNumber && lamp.typedNumber !== lamp.toldNumber;
  return {
    number: ["Lamp number", lamp.number ? [String(lamp.number), !lamp.bluetooth && h("small", null, lamp.typedNumber ? "typed by you" : "from the bridge"),
      differs && h("small", {class: "fair"}, `The bridge says ${lamp.toldNumber}. Leave the field empty to use that.`)] : null,
    !lamp.bluetooth && edit("Set lamp number", () => askNumber("Lamp number",
      "The number the lamp has on the bridge, from 1 to 255. Newer bridge firmware tells it by itself; else you find it in the bridge's configuration (light_id). Only FastCon lamps have one. Leave it empty if you do not know it.",
      lamp.typedNumber, number => set({number})))],
    kind: ["Stands for", KINDS[lamp.kind || (lamp.number && "lamp")] || null, edit("Set what it stands for", () => choose("This light stands for",
      [[null, lamp.toldKind ? `As the bridge says: ${KINDS[lamp.toldKind].toLowerCase()}` : "Not known yet"], ["lamp", "One lamp"],
        ["group", "Several lamps", "It is then listed under Groups."]], lamp.typedKind, kind => set({kind})))],
    area: ["Area", areas.size > 1 ? [lamp.ways.map(w => h("small", null, `${w.area || "No area"} at ${w.bridge}`)), h("small", null, "Set one area to use it for all.")] : [lamp.area || "No area", lamp.area && !lamp.areaOwn && h("small", null, "the area of its bridge")],
      edit("Set area", () => pickArea({view, act}, [lamp]))],
  };
}

// What ends a running effect. A light with effects of its own keeps them when only the brightness changes. For the others see DOCS.md, "Effects".
export const effectNote = (lamp, act) => lamp.effect && [
  h("p", {class: "quiet"}, lamp.effectBy === "light" ? "A new color ends the effect. A new brightness does not."
    : "The add-on started this effect; the lamp does not tell whether it still runs. A new color or off ends it. A command with only a brightness seems to end it too, but the lamp does not take the new brightness; the slider here sends the color along. (Tried with one lamp and one effect.) Stop sends the look from before the effect."),
  lamp.effect.changed && h("p", {class: "quiet"}, "Home Assistant shows something else since the start. That can be the effect itself, or somebody has sent a new command."),
  h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "effect-stop", onclick: () => act.effectEnd([lamp.id])}, icon("stop"), "Stop effect"))];

const ONE_MISSED = "The bridge asked once and heard no answer. One missed question is normal: ask again.";

export function lampPage({view, now, act, hold}, asked, back = "#/lights") {
  // Also under the ID of another light that is the same lamp: an old address, or one that was open while the two became one.
  const lamp = view.lamps.find(l => l.id === asked) || view.lamps.find(l => l.ways.some(w => w.id === asked)), id = lamp?.id, several = lamp?.ways.length > 0;
  if (!lamp) return {top: topBar("Lamp", {back}), body: h("p", {class: "empty"}, "This lamp is not there any more.")};
  const ask = {go: () => act.ask([id]), problem: lamp.askProblem};
  const said = (state, at) => [look(state, true) || "Nothing yet", state && h("small", null, age(at, now))];

  const status = card(null,
    h("div", {class: "sum"}, badge(lamp, "roomy"), h("p", null, lamp.reach !== "ok" ? several ? "No bridge can reach this lamp now." : REACH[lamp.reach][1]
      : lamp.effect ? `Effect: ${lamp.effect.name}` : lamp.status === "no_answer" && lamp.missed === 1 ? ONE_MISSED : STATUS[lamp.status][3])),
    lamp.reach === "ok" && effectNote(lamp, act),
    rows([["You asked", ...said(lamp.asked, lamp.asked?.at)], ["Lamp said", ...said(lamp.said, lamp.said?.at)],
      several && lamp.shownBy === "lamp" ? null : [several ? "Newest in Home Assistant" : "Home Assistant shows", ...said(lamp.shown, lamp.shownAt)]]),
    h("p", {class: "line quiet"}, reach(lamp, now)),
    lamp.askProblem ? h("p", {class: "quiet"}, ASK_PROBLEM[lamp.askProblem])
      : h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "ask", onclick: ask.go}, "Ask lamp"),
        !lamp.bluetooth && h("button", {type: "button", class: "plain", k: "identify", onclick: () => act.identify([id])}, "Identify (blinks)")));

  const {about, modes} = lamp, fact = facts(lamp, view, act);
  const can = [modes.brightness && "brightness", modes.color && "color", modes.white && "white", modes.warm && "cold to warm white"].filter(Boolean);
  const what = card(null, h("h2", null, "What this lamp is"),
    rows([
      several ? ["Lamp number", lamp.number ? String(lamp.number) : null] : fact.number, several ? null : fact.kind,
      ["Kind of lamp", about.typeText || (about.type ? "Not in the add-on's list" : null)],
      ["Type number", about.type ? String(about.type) : null],
      ["Firmware version", about.version],
      ["Can do (Home Assistant)", modes.known ? can.length ? `On, off, ${can.join(", ")}` : "On, off" : null],
      ["Can do (lamp)", about.caps],
      ["Stored group", about.group ? String(about.group) : about.group === 0 ? "None" : null],
      fact.area, several ? null : ["Bridge", lamp.bridge]]),
    h("p", {class: "quiet"}, "Lamps tell their type and version only right after pairing, and the bridge forgets it when it restarts."),
    !lamp.askProblem && !lamp.bluetooth && h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "info", onclick: () => act.info([id])}, several ? "Read from the bridges" : "Read from the bridge")),
    sameLinks({view, act}, lamp));

  const signals = lamp.signals.length ? lamp.signals : [{bridge: lamp.bridge, rssi: null, signal: null}];
  const heardBy = !several && card(null, h("h2", null, "Signal at each bridge"),
    signals.map(s => h("div", {class: "part"}, h("h3", null, s.bridge),
      signalParts(s, now))),
    !lamp.askProblem && h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "stats", onclick: () => act.stats([id])}, "Refresh numbers")));

  return {top: topBar(lamp.name, {back}), body: h("div", {class: "page"}, status, controls([id], modes, lamp.shown, {act, hold}, ask), several && waysCard({view, now, act}, lamp), what, savedCard(view, act, lamp), heardBy)};
}

export function forgetColors() {
  for (const key of Object.keys(own)) delete own[key];
}
