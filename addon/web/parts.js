// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Parts that more than one page uses.
import {dialog, h, icon, iconButton} from "./util.js";
import {REACH, STATUS, age, colorName, look, signal} from "./text.js";

// plain: a bulb in place of the lamp's number.
export function badge(lamp, size, plain) {
  const on = lamp.shown?.on;
  const rgb = !on ? null : lamp.shown.color?.rgb || [235, 220, 197];
  const bright = rgb && [0.2126, 0.7152, 0.0722].reduce((s, w, i) => {
    const c = rgb[i] / 255;
    return s + w * (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  }, 0);
  const label = lamp.number ? `Lamp number ${lamp.number}` : lamp.kind === "group" ? "Several lamps" : "Number not known yet";
  return h("span", {class: `badge ${size || ""} ${on ? "" : "dark"}`, role: "img", "aria-label": label, title: label,
    style: rgb && {background: `rgb(${rgb})`, color: bright > 0.18 ? "#000" : "#FFF"}},
  lamp.number && !plain ? String(lamp.number) : icon(lamp.kind === "group" ? "group" : "bulb"));
}

// The one status that a list shows: the lamp itself says that it shows something else.
export function differs(lamp) {
  const [text, sign, kind] = STATUS.different;
  return lamp.status === "different" && lamp.reach === "ok" && !lamp.effect && h("span", {class: `status ${kind}`}, icon(sign), text);
}

export const stateText = lamp => lamp.reach !== "ok" ? REACH[lamp.reach][0] : lamp.effect ? `Effect: ${lamp.effect.name}` : look(lamp.shown) || "State not known";

const bars = lit => h("span", {class: "bars", "aria-hidden": "true"}, [1, 2, 3].map(i => h("i", {class: i <= lit ? "lit" : ""})));

// Only the bars, for a line of its own.
export function signalBars(rssi) {
  const [text, lit, kind] = signal(rssi);
  return h("span", {class: `signal ${kind}`, title: `${Math.round(rssi)} dBm`}, bars(lit), h("span", {class: "hidden"}, text));
}

export function signalChip(rssi) {
  const [text, lit, kind] = signal(rssi);
  return h("span", {class: `signal ${kind}`, title: rssi === null || rssi === undefined ? "Signal not known yet" : `${rssi} dBm`},
    bars(lit),
    h("span", null, text === "Not known" ? "Signal not known" : text));
}

// Signal and last heard on one line, as far as they are known.
export const reach = (lamp, now) => [lamp.rssi !== null && signalChip(lamp.rssi), lamp.heardAt && heard(lamp, now)].filter(Boolean);

export const heard = (lamp, now) => lamp.heardAt ? `Heard ${age(lamp.heardAt, now)}` : "Not heard yet";

// A small frame with a name and what is known.
export const fact = (label, kind, ...value) => h("span", {class: `fact ${kind || ""}`}, label && h("small", null, label), h("span", null, value));

// The same for how a radio signal is heard.
export function signalFact(label, rssi, more) {
  const [text, lit, kind] = signal(rssi);
  return fact(label, kind, more, bars(lit), h("span", {class: "hidden"}, `${text}, `), `${rssi} dBm`);
}

// Whether a light is on, for On and Off. An effect sent through a group may run in a lamp that Home Assistant still shows as off: then nobody knows.
export const switched = lamp => lamp.reach !== "ok" || lamp.effect && !lamp.effect.changed && !lamp.shown?.on ? null : lamp.shown;

// On and Off as one control; what the light shows is marked. shown: null when that is not known. name: for lists, where the buttons need one.
export const power = (shown, send, {name, k = "b", off: disabled} = {}) => h("span", {class: "power"}, [["On", true], ["Off", false]].map(([text, on]) =>
  h("button", {type: "button", k: `${k}-${text}`, "aria-label": name && `${name}: ${text}`, "aria-pressed": String(shown?.on === on), disabled, onclick: () => send({on})}, text)));

// Details behind an arrow. They stay open or closed until the page is loaded again. start: this opens them, unless the user has closed them.
const turned = new Map();
export function fold(key, label, render, start = false) {
  if (start && !turned.has(key)) turned.set(key, true);      // stays open when the reason is gone: nothing moves under a finger
  const shown = turned.get(key) ?? false, id = `about-${encodeURIComponent(key)}`;
  return {shown, id, button: h("button", {type: "button", class: "icon-button", k: `more-${key}`, "aria-expanded": String(shown), "aria-controls": id, "aria-label": label,
    onclick: () => { turned.set(key, !shown); render(); }}, icon(shown ? "up" : "down"))};
}

// One line of explanation, for those who ask.
export const help = (title, ...lines) => iconButton("ask", title, () => {
  const node = dialog(title, lines.map(l => h("p", null, l)), h("div", {class: "dialog-end"}, h("button", {type: "button", class: "plain", autofocus: true, onclick: () => node.close()}, "Close")));
});

export const card = (props, ...kids) => h("section", {class: "card", ...props}, kids);

export const rows = pairs => h("dl", {class: "rows"}, pairs.filter(Boolean).map(([name, value, end]) =>
  h("div", null, h("dt", null, name), h("dd", {class: value === null || value === undefined ? "quiet" : ""}, value ?? "Not known yet"), end)));

// name: the title is a name that the user can choose. A longer one is a little smaller, so that most fit on one line of a phone.
export function topBar(title, {back, actions, k, name} = {}) {
  return h("header", {class: "top"},
    back && h("a", {class: "icon-button", href: back, "aria-label": "Back", k: "back"}, icon("back")),
    h("h1", {class: name && title.length > 14 ? "name" : "", tabindex: -1, k: k || "title"}, title), actions);
}

// The "+" in the top bar of a list.
export const addLink = (href, label) => h("a", {class: "icon-button", href, "aria-label": label, title: label, k: `i-${label}`}, icon("add"));

// A choice of a few, one tap each. options: [value, text, icon?]
export function toggle(label, options, current, done, {icons, k = label} = {}) {
  return h("div", {class: "toggle", role: "group", "aria-label": label}, options.map(([value, text, sign]) =>
    h("button", {type: "button", k: `${k}-${value}`, "aria-pressed": String(value === current),
      onclick: () => done(value)}, icons && sign && icon(sign), text)));
}

export {colorName};
