// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Parts that more than one page uses.
import {h, icon} from "./util.js";
import {REACH, STATUS, age, colorName, look, signal} from "./text.js";

export function badge(lamp, size) {
  const on = lamp.shown?.on;
  const rgb = !on ? null : lamp.shown.color?.rgb || [235, 220, 197];
  const bright = rgb && [0.2126, 0.7152, 0.0722].reduce((s, w, i) => {
    const c = rgb[i] / 255;
    return s + w * (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  }, 0);
  const label = lamp.number ? `Lamp number ${lamp.number}` : lamp.kind === "group" ? "Several lamps" : "Number not known yet";
  return h("span", {class: `badge ${size || ""} ${on ? "" : "dark"}`, role: "img", "aria-label": label, title: label,
    style: rgb && {background: `rgb(${rgb})`, color: bright > 0.18 ? "#000" : "#FFF"}},
  lamp.number ? String(lamp.number) : icon(lamp.kind === "group" ? "group" : "bulb"));
}

// calm: the marks that many lamps have. A line above them says so.
export function statusMark(lamp, calm) {
  const [text, sign, kind] = STATUS[lamp.status];
  if (lamp.effect) return null;
  const quiet = calm?.includes(lamp.status);
  return lamp.reach === "ok" && text && h("span", {class: `status ${kind}`, title: quiet ? text : null}, sign && icon(sign),
    quiet ? h("span", {class: "hidden"}, text) : text);
}

export const stateText = lamp => lamp.reach !== "ok" ? REACH[lamp.reach][0] : lamp.effect ? `Effect: ${lamp.effect.name}` : look(lamp.shown) || "State not known";

export function signalChip(rssi, {short} = {}) {
  const [text, bars, kind] = signal(rssi);
  const node = h("span", {class: `signal ${kind}`, title: rssi === null || rssi === undefined ? "Signal not known yet" : `${rssi} dBm`},
    h("span", {class: "bars", "aria-hidden": "true"}, [1, 2, 3].map(i => h("i", {class: i <= bars ? "lit" : ""}))),
    h("span", {class: short ? "hidden" : ""}, short || text === "Not known" ? "Signal not known" : text));
  return node;
}

// Signal and last heard on one line, as far as they are known. The list says once why nothing is.
export const reach = (lamp, now) => [lamp.rssi !== null && signalChip(lamp.rssi), lamp.heardAt && heard(lamp, now)].filter(Boolean);

export const heard = (lamp, now) => lamp.heardAt ? `Heard ${age(lamp.heardAt, now)}` : "Not heard yet";

export const card = (props, ...kids) => h("section", {class: "card", ...props}, kids);

export const rows = pairs => h("dl", {class: "rows"}, pairs.filter(Boolean).map(([name, value, end]) =>
  h("div", null, h("dt", null, name), h("dd", {class: value === null || value === undefined ? "quiet" : ""}, value ?? "Not known yet"), end)));

export function topBar(title, {back, actions, k} = {}) {
  return h("header", {class: "top"},
    back && h("a", {class: "icon-button", href: back, "aria-label": "Back", k: "back"}, icon("back")),
    h("h1", {tabindex: -1, k: k || "title"}, title), actions);
}

// A choice of a few, one tap each. options: [value, text, icon?]
export function toggle(label, options, current, done, {icons, words = true, k = label} = {}) {
  return h("div", {class: `toggle ${icons && !words ? "signs" : ""}`, role: "group", "aria-label": label}, options.map(([value, text, sign]) =>
    h("button", {type: "button", k: `${k}-${value}`, "aria-pressed": String(value === current), title: words ? null : text, "aria-label": words ? null : text,
      onclick: () => done(value)}, icons && sign && icon(sign), words && text)));
}

export {colorName};
