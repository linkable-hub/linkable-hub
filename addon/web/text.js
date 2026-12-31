// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Every sentence about what is known, in one place.
import {hueOf} from "./util.js";

export const NOT_YET = "Not known yet";

export function age(at, now) {
  if (!at) return null;
  const min = Math.floor((now - at) / 60000);
  return min < 1 ? "just now" : min < 60 ? `${min} min ago` : min < 2880 ? `${Math.floor(min / 60)} h ago` : `${Math.floor(min / 1440)} d ago`;
}

export const percent = level => Math.max(1, Math.round(level * 100 / 255));
export const levelOf = p => Math.max(1, Math.round(p * 255 / 100));

export const COLORS = [["Red", 0], ["Orange", 25], ["Yellow", 55], ["Green", 120], ["Cyan", 180], ["Blue", 240], ["Purple", 275], ["Pink", 320]];
export function colorName(color) {
  if (!color) return null;
  if (!color.rgb) return color.kelvin ? `White, ${color.kelvin} K` : "White";
  const [hue, strength] = hueOf(color.rgb);
  if (strength < 0.12) return "White";
  const far = h => Math.min(Math.abs(h - hue), 360 - Math.abs(h - hue));
  const name = COLORS.reduce((a, b) => far(b[1]) < far(a[1]) ? b : a)[0];
  return strength < 0.55 ? `Pale ${name.toLowerCase()}` : name;
}

export function look(state, withColor) {
  if (!state) return null;
  if (!state.on) return "Off";
  return ["On", state.brightness && `${percent(state.brightness)}%`, withColor && colorName(state.color)].filter(Boolean).join(", ");
}

// status: [short text, icon, class, sentence]
export const STATUS = {
  confirmed: ["Confirmed", "check", "good", "The lamp shows what you asked for."],
  different: ["Lamp differs", "warn", "bad", "The lamp shows something else than you asked for."],
  reported: ["Reported", "check", "", "This is what the lamp last reported."],
  answered: ["Answered", "check", "", "The lamp answered. Its bridge does not say what."],
  asking: ["Asking", "refresh", "", "Asking the lamp what it is doing."],
  no_answer: ["No answer", "ask", "", "No answer was heard. The lamp may still work."],
  unheard: ["Asked, not known", "ask", "", "Asked, but no bridge says that it listened. So this says nothing about the lamp."],
  sent: ["Sent", "sent", "", "Sent. The lamp has not confirmed it."],
  not_heard: ["Not heard yet", "ask", "", "Not heard since its bridge started again. What is shown is from before."],
  unconfirmed: ["", null, "", "Home Assistant shows this. The lamp has not said it."],
  unknown: ["", null, "", "Nothing is known about its state yet."],
};
// The bridge compares the lamp's answer with what it has for the lamp itself. That may come from Home Assistant or from before a restart, not from this page.
const BY_BRIDGE = {confirmed: "The lamp shows what its bridge expects.", different: "The lamp shows something else than its bridge expects."};

// One sentence about what is shown: [text, icon, class].
export function sentence(lamp) {
  if (lamp.reach !== "ok") return [lamp.ways?.length ? "No bridge can reach this lamp now." : REACH[lamp.reach][1], "warn", ""];
  if (lamp.effect) return null;
  const [, sign, kind, text] = STATUS[lamp.status];
  return [lamp.status === "no_answer" && lamp.missed === 1 ? "One question got no answer. That is normal: ask again." : !lamp.askedHolds && BY_BRIDGE[lamp.status] || text, sign, kind];
}

// Why nothing can be sent to a lamp: [short, sentence]
export const REACH = {
  offline: ["Bridge offline", "The bridge is offline, so this lamp cannot be reached."],
  unavailable: ["Not available", "Home Assistant says this light is not available. Its bridge is online."],
  missing: ["State not known", "Home Assistant has no state for this light right now."],
};

export const ASK_PROBLEM = {
  number: "To ask this lamp, the add-on needs its number. Set it under \"What this lamp is\".",
  group: "This light stands for several lamps, and the add-on does not know which. Ask them one by one.",
  actions: "The add-on does not know which actions belong to this bridge. Choose them under Bridges.",
};

export function signal(rssi) {
  if (rssi === null || rssi === undefined) return ["Not known", 0, "none"];
  return rssi >= -60 ? ["Strong", 3, "good"] : rssi >= -80 ? ["Medium", 2, "fair"] : ["Weak", 1, "bad"];
}

export const count = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
