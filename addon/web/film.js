// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// A strip of eight small pictures per show: five lamps side by side, one picture after another. Drawn by hand from what the shows do, not measured.
import {h} from "./util.js";

const LAMPS = [0, 1, 2, 3, 4], FRAMES = [0, 1, 2, 3, 4, 5, 6, 7];
const RED = 0, AMBER = 38, YELLOW = 54, GREEN = 125, CYAN = 185, BLUE = 222, VIOLET = 275, MAGENTA = 305;
const hue = (degrees, level = 1) => `hsl(${Math.round(degrees) % 360} 95% ${Math.round(6 + 48 * level)}%)`;
const white = (level = 1) => `hsl(40 20% ${Math.round(6 + 88 * level)}%)`;
const DARK = white(0);
const all = color => LAMPS.map(() => color);
const only = (lit, color, back) => LAMPS.map(i => i === lit ? color : back);
const rainbow = from => LAMPS.map(i => hue(from + i * 72));
const OWN = [RED, CYAN, YELLOW, VIOLET, GREEN];                     // where the dice stop
const own = LAMPS.map(i => hue(OWN[i]));
const breaths = colors => colors.flatMap(color => [all(color(0.25)), all(color(1))]);
// Every lamp runs through the colors, then one after another stops.
const dice = FRAMES.map(f => LAMPS.map(i => i < f - 2 ? own[i] : hue(f * 80 + 20)));
const at = degrees => level => hue(degrees, level);

const FILMS = {
  main: [only(3, white(), hue(BLUE)), all(hue(GREEN)), all(hue(RED)), LAMPS.map(i => hue(i < 3 ? BLUE : AMBER)), own, only(1, white(), DARK), rainbow(0), all(white())],
  breathing: breaths([at(GREEN), at(AMBER), at(RED), at(CYAN)]),
  chases: FRAMES.map(f => only(f % 5, hue(f < 5 ? AMBER : CYAN), hue(f < 5 ? BLUE : VIOLET, 0.3))),
  laps: FRAMES.map(f => LAMPS.map(i => hue([RED, GREEN, BLUE][Math.floor((f * 1.6 + 4 - i) / 5)] ?? BLUE))),
  gradients: FRAMES.map(f => LAMPS.map(i => hue(f * 45 + i * 22))),
  dice,
  colors: [all(hue(MAGENTA)), all(hue(GREEN)), all(hue(YELLOW)), [RED, RED, GREEN, BLUE, BLUE].map(c => hue(c)), LAMPS.map(i => hue(i % 2 ? CYAN : MAGENTA)),
    LAMPS.map(i => hue(i < 3 ? BLUE : AMBER)), own, [...own.slice(2), ...own.slice(0, 2)]],
  flashes: FRAMES.map(f => f > 5 ? all(white()) : LAMPS.map(i => white(i === f % 5 || i === (f * 3 + 2) % 5 ? 1 : 0.17))),
  rainbows: FRAMES.map(f => f < 4 ? all(hue(f * 90)) : rainbow(f * 40)),
  roll_call: FRAMES.map(f => only(f, white(), DARK)),
  // the shows of components/light_shows
  "light_show/breathing": breaths([white, at(AMBER), at(BLUE), white]),
  "light_show/chase": FRAMES.map(f => only(f % 5, [hue(AMBER), white(), hue(CYAN)][Math.floor(f / 3)], hue([BLUE, VIOLET, RED][Math.floor(f / 3)], 0.3))),
  "light_show/roll_the_dice": dice,
};

const picture = frame => `linear-gradient(90deg, ${frame.map((color, i) => `${color} ${i * 20}% ${i * 20 + 20}%`).join(", ")})`;

// Nothing for a show that the app does not know.
export function film(show) {
  const key = show.id.startsWith("light_show:") ? `light_show/${show.key}` : show.key;
  return Object.hasOwn(FILMS, key) && h("div", {class: "film", "aria-hidden": "true"}, FILMS[key].map(frame => h("span", {style: {background: picture(frame)}})));
}
