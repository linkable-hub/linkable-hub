// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// One lamp, or the controls for several lamps at once.
import {h, icon, iconButton, choose, askNumber, rgbOf, hueOf, say, toast, untoast} from "./util.js";
import {ASK_PROBLEM, COLORS, age, count, levelOf, look, percent, sentence, signal} from "./text.js";
import {badge, card, fold, power, reach, rows, stateText, switched, topBar} from "./parts.js";
import {list} from "./lamps.js";
import {savedCard} from "./network.js";
import {pickArea} from "./areas.js";
import {sameLinks, signalCard, waysCard} from "./same.js";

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

// Brightness, color and white, in one card. onOff: with On and Off, for pages that have them nowhere else.
export function controls(ids, modes, shown, {act, hold}, {onOff} = {}) {
  const key = ids.join(), send = change => act.light(ids, change);
  const line = (label, ...what) => h("div", {class: "line-of"}, h("h2", null, label), what);
  const button = (text, change) => h("button", {type: "button", class: "tonal", k: `b-${text}`, onclick: () => send(change)}, text);
  const parts = [onOff && line("Power", power(null, send))];

  if (modes.brightness) {
    const level = shown ? shown.on ? shown.brightness && percent(shown.brightness) : 0 : null, unset = level === null || level === undefined, open = onOff ? "" : "Not known yet";
    const dim = p => send(p ? {on: true, brightness: levelOf(p)} : {on: false});
    parts.push(line("Brightness", slider({min: 0, max: 100, step: 1, k: "dim", class: unset ? "unset" : "", "aria-valuetext": unset ? open || "Not chosen yet" : `${level}%`, live: v => {
      const node = document.querySelector(".level");
      if (node) { node.textContent = `${v}%`; node.classList.remove("open"); }
    }}, level ?? 50, "Brightness", v => `${v}%`, dim, hold), h("b", {class: `level ${unset ? "open" : ""}`}, unset ? open : `${level}%`)),
    h("div", {class: "buttons"}, [0, 25, 50, 75, 100].map(p => h("button", {type: "button", class: "tonal", k: `p-${p}`, onclick: () => dim(p)}, `${p}%`))));
  }
  if (modes.color) {
    const rgb = shown?.color?.rgb;
    const [hue, strength] = own[key] || (rgb ? hueOf(rgb) : [0, 1]);
    const paint = (a, b) => { own[key] = [a, b]; send({on: true, color: {rgb: rgbOf(a, b)}}); };
    const now = [hue, strength], fade = a => `linear-gradient(90deg, #FFF, rgb(${rgbOf(a, 1)}))`;
    const strong = slider({min: 0, max: 100, step: 1, k: "strength", live: v => { now[1] = v / 100; own[key] = now; }}, Math.round(strength * 100), "Strength", v => `${v}%`,
      v => paint(now[0], v / 100), hold);
    strong.style.setProperty("--track", fade(hue));
    parts.push(h("h2", {class: "hidden"}, "Color"), h("div", {class: "swatches", role: "group", "aria-label": "Color"}, COLORS.map(([name, at]) => h("button", {type: "button", class: "swatch", k: `w-${name}`,
      "aria-label": name, title: name, "aria-pressed": String(!!rgb && shown.on && Math.abs(hueOf(rgb)[0] - at) < 8 && hueOf(rgb)[1] > 0.95),
      onclick: () => paint(at, 1)}, h("span", {style: {background: `rgb(${rgbOf(at, 1)})`}})))),
    line("Shade", slider({min: 0, max: 359, step: 1, k: "hue", class: "hues", live: v => {
      now[0] = v;
      own[key] = now;
      strong.style.setProperty("--track", fade(v));
    }}, hue, "Shade", v => `${v} degrees`, v => paint(v, now[1]), hold)),
    line("Strength", strong));
  }
  if (modes.white || modes.warm) {
    const [low, high] = modes.warm || [];
    parts.push(line("White", h("div", {class: "buttons"}, modes.warm
      ? [["Cold", high], ["Neutral", Math.round((low + high) / 2)], ["Warm", low]].map(([t, kelvin]) => button(t, {on: true, color: {kelvin}}))
      : button("White light", {on: true, color: {white: true}}))));
  }
  return parts.some(Boolean) && card({class: "card controls"}, parts);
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
    controls(lamps.map(l => l.id), modes, null, {act, hold}, {onOff: true}))};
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
    area: ["Area", areas.size > 1 ? [lamp.ways.map(w => h("small", null, `${w.area || "No area"} at ${w.bridge}`)), h("small", null, "Set one area to use it for all.")] : [lamp.area || "No area", lamp.area && !lamp.areaOwn && h("small", null, "from its device")],
      edit("Set area", () => pickArea({view, act}, [lamp]))],
  };
}

// What ends a running effect. A light with effects of its own keeps them when only the brightness changes. For the others see DOCS.md, "Effects".
export const effectNote = (lamp, act) => lamp.effect && [
  h("p", {class: "quiet"}, lamp.effectBy === "light" ? "A new color ends the effect. A new brightness does not."
    : "Started here; the lamp does not tell whether it still runs. A new color or off ends it, and a new brightness seems to as well."),
  lamp.effect.changed && h("p", {class: "quiet"}, "Home Assistant shows something else since the start: the effect itself, or a new command."),
  h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "effect-stop", onclick: () => act.effectEnd([lamp.id])}, icon("stop"), "Stop effect"))];

// What the light does now, how sure that is, and what can be asked. more: details, shown behind an arrow; open: shown at first.
export function nowCard({now, act, render}, lamp, {chips, ask, identify, more, open}) {
  const about = more && fold(`d-${lamp.id}`, "Details", render, open), said = lamp.kind === "group" && lamp.reach === "ok" ? null : sentence(lamp);
  const verb = (k, sign, text, label, go) => h("button", {type: "button", class: "plain", k, "aria-label": label, onclick: go}, icon(sign), text);
  const known = [...chips || [], ...reach(lamp, now)].filter(Boolean);
  return card({class: "card now"}, h("div", {class: "sum"}, badge(lamp, "normal"), h("b", null, lamp.reach === "ok" && !lamp.effect ? look(lamp.shown, true) || "State not known" : stateText(lamp)),
    power(switched(lamp), change => act.light([lamp.id], change))),
  said && h("p", {class: `status ${said[2]}`}, said[1] && icon(said[1]), h("span", null, said[0])),
  lamp.reach === "ok" && effectNote(lamp, act),
  lamp.askProblem && h("p", {class: "quiet"}, ASK_PROBLEM[lamp.askProblem]),
  known.length > 0 && h("p", {class: "line quiet"}, known),
  h("div", {class: "verbs"}, !lamp.askProblem && [verb("ask", "refresh", ask, null, () => act.ask([lamp.id])),
    !lamp.bluetooth && verb("identify", "eye", "Identify", identify, () => act.identify([lamp.id]))], about && about.button),
  about?.shown && h("div", {class: "part", id: about.id}, more));
}

// Which bridge sends the commands. sender: {now, by, choices: [{id, name, signal}], can, why, note}; null if there is only one bridge.
// now: null if nobody tells; then only the light's own bridge is known. by: the name of a sender that is none of the bridges here.
// changing: lamp id -> {to: name} while the bridge is told, then {error} if that failed, until the page is left where it was seen.
// While it is told, only the toast says so: a line on the page would move the controls below it.
const changing = new Map();
export function changeNotes(lamp) {
  const state = changing.get(lamp.id);
  if (state?.error) state.seen = true;
  return state?.error && h("small", {class: "bad"}, state.error);
}

async function changeSender({act, render}, lamp, bridge) {
  const next = {to: lamp.sender.choices.find(c => c.id === bridge)?.name || "Automatic"};
  const failed = text => {
    next.error = text;
    next.to = null;      // it can be tried again
    untoast(wait);
    render();
    (next.seen ? say : toast)(text);      // the user may have gone to another page
  };
  const wait = `Changing to ${next.to}. This takes a few seconds.`;
  changing.set(lamp.id, next);
  say("");
  toast(wait);
  render();
  await (bridge ? act.sender(lamp.id, bridge, failed) : act.automatic(lamp.id, failed));
  if (!next.error) changing.delete(lamp.id);
  untoast(wait);
  render();
}

// Which bridge sends for the lamp now: its name, or null if nobody tells.
export const senderName = ({sender, ways, used}) => sender.choices.find(c => c.id === sender.now)?.name || sender.by || (ways.length > 1 ? ways.find(w => w.id === used).bridge : null);

// The device ID of a bridge here that sends now, or null.
export const senderId = ({sender, ways, used}) => sender.now || (sender.by ? null : ways.find(w => w.id === used)?.device);

// The bridge that the user has chosen for a lamp with a light at several: null for "Automatic", "" if it is none of those here. It may be out of reach now.
const chosenBridge = ({sender, ways, pinned, used}) => pinned
  && (pinned === used && (sender.now || sender.by) ? sender.now || "" : ways.find(w => w.id === pinned).device);
export const chosenName = lamp => lamp.sender.choices.find(c => c.id === chosenBridge(lamp))?.name || lamp.sender.by;

export function pickSender(ctx, lamp) {
  if (changing.get(lamp.id)?.to) return;
  const {sender, ways} = lamp, several = ways.length > 1, current = several ? chosenBridge(lamp) : sender.now;
  const about = c => ways.some(w => w.device === c.id && w.reach !== "ok") ? "Offline now" : Number.isFinite(c.signal) ? `${signal(c.signal)[0]}, ${c.signal} dBm` : "Signal not known";
  choose("Send commands from", [...several ? [[null, "Automatic", "The bridge that reaches the lamp best."]] : [], ...sender.choices.map(c => [c.id, c.name, about(c)])], current,
    bridge => { if (several || bridge !== current) changeSender(ctx, lamp, bridge); });
}

export function senderRow(lamp, ctx) {
  const {sender} = lamp;
  if (!sender) return ["Bridge", lamp.bridge];
  const now = senderName(lamp), name = sender.by ? now[0].toUpperCase() + now.slice(1) : now || lamp.bridge, small = [changeNotes(lamp), sender.note && h("small", {class: "fair"}, sender.note)];
  if (!sender.can) return [now ? "Sent by" : "Bridge", [name, small, sender.why && h("small", null, `Who sends can't be chosen. ${sender.why}`)]];
  return ["Sent by", [h("button", {type: "button", class: "drop", k: "sender", "aria-haspopup": "dialog", "aria-label": `Sent by ${name}. Change`, "aria-disabled": changing.get(lamp.id)?.to && "true",
    onclick: () => pickSender(ctx, lamp)}, h("span", null, name), icon("down")), small]];
}

export function lampPage(ctx, asked, back = "#/lights") {
  const {view, now, act, hold} = ctx;
  // Also under the ID of another light that is the same lamp: an old address, or one that was open while the two became one.
  const lamp = view.lamps.find(l => l.id === asked) || view.lamps.find(l => l.ways.some(w => w.id === asked)), id = lamp?.id, several = lamp?.ways.length > 0;
  if (!lamp) return {top: topBar("Lamp", {back}), body: h("p", {class: "empty"}, "This lamp is not there any more.")};

  const said = (name, state, at) => state && [name, [look(state, true), h("small", null, age(at, now))]];
  const more = [rows([said("You asked", lamp.asked, lamp.asked?.at), said("Lamp said", lamp.said, lamp.said?.at),
    !(several && lamp.shownBy === "lamp") && said(several ? "Newest in Home Assistant" : "Home Assistant shows", lamp.shown, lamp.shownAt)]),
  !lamp.asked && h("p", {class: "quiet"}, "Nothing was asked on this page yet.")];

  const {about, modes} = lamp, fact = facts(lamp, view, act);
  const can = [modes.brightness && "brightness", modes.color && "color", modes.white && "white", modes.warm && "cold to warm white"].filter(Boolean);
  const told = [["Kind of lamp", about.typeText || about.type ? [about.typeText || "Not in the add-on's list", about.type && h("small", null, `type number ${about.type}`)] : null],
    ["Firmware version", about.version], ["Can do (lamp)", about.caps, "what the lamp says it can do"], ["Stored group", about.group ? String(about.group) : about.group === 0 ? "None" : null],
    ["Can do (Home Assistant)", modes.known ? can.length ? `On, off, ${can.join(", ")}` : "On, off" : null, "what Home Assistant can set"]];
  const open = told.filter(t => !t[1]).map(t => t[2] || t[0].toLowerCase());
  const what = card(null, h("h2", null, "What this lamp is"),
    rows([several ? lamp.number && ["Lamp number", String(lamp.number)] : fact.number, several ? null : fact.kind, fact.area, several ? null : senderRow(lamp, ctx), ...told.filter(t => t[1]).map(t => t.slice(0, 2))]),
    open.length > 0 && h("p", {class: "quiet"}, `Not known yet: ${open.join(", ")}.`,
      !lamp.bluetooth && !(about.type && about.version) && " Lamps tell their type and version only right after pairing, and the bridge forgets it when it restarts."),
    !lamp.askProblem && !lamp.bluetooth && h("div", {class: "links"}, h("button", {type: "button", class: "plain", k: "info", onclick: () => act.info([id])}, several ? "Read from the bridges" : "Read from the bridge")),
    sameLinks({view, act}, lamp));

  return {top: topBar(lamp.name, {back}), body: h("div", {class: "page"},
    nowCard(ctx, lamp, {ask: "Ask lamp", identify: "Identify (blinks)", more, open: lamp.status === "different" && !lamp.effect}),
    controls([id], modes, lamp.shown, {act, hold}), several && waysCard(ctx, lamp), what, savedCard(view, act, lamp), !several && signalCard(ctx, lamp))};
}

export function forgetColors() {
  for (const key of Object.keys(own)) delete own[key];
  for (const [id, state] of changing) if (state.seen) changing.delete(id);
}
