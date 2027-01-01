// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The network map: bridges, lamps, and what each bridge has measured of a lamp. There is no line from lamp to lamp, because nobody can know one (netmap.py).
import {h, choose, draw, icon, iconButton, natural, toast} from "./util.js";
import {ASK_PROBLEM, age, count} from "./text.js";
import {card, rows, signalChip, topBar} from "./parts.js";
import {forgetPlacing, leavePlacing, mapPicker, movable, nameOf, onPhoto, onSatellite, photo, photoCard, placing, placingBar, show as showMap, spotOf, startPhoto, tapPhoto} from "./property.js";
import {changeNotes, pickSender, senderId, senderName} from "./lamp.js";
import {forgetGround, frame, ground, groundBar, groundOf, leaveGround, movableGround, placingGround, sourceCard, startGround, startPlacing} from "./satellite.js";

const PAUSE_MS = 6000;            // a bridge counts a question as unanswered after 5 s
const GIVE_UP = 3;                // so many failures in a row: Home Assistant or the bridges are away
const STAY_DB = 6;                // a lamp keeps its place until another bridge hears it so much better
const ROW = 84, LAMP = 16, BRIDGE = 24, LINE = 15;     // sizes in the drawing
const QUALITY = {good: ["Good", "good"], fair: ["Fair", "fair"], poor: ["Poor", "bad"], none: ["No answer", "bad"], null: ["Not measured enough", "none"]};
const RANK = {good: 3, fair: 2, poor: 1};

let open = null;                  // what the panel is about: {lamp, bridge?}, {bridge} or {link}
let only = null;                  // the bridge that was picked above the map, or null: all of them
let run = null;                   // the questions that are being asked: {at, of, name, stop}
let homes = new Map();            // lamp -> the bridge it was drawn at

export function forgetMap() {
  forgetPlacing();
  forgetGround();
  open = null;
  homes = new Map();
  if (run) run.stop = true;
}
export function leaveMap() {      // Escape closes the panel
  if (leavePlacing() || leaveGround()) return true;
  const was = open;
  open = null;
  return was !== null;
}

// -- where everything goes. The same data always gives the same picture ------------------------------------------------------

// The bridge that hears the lamp best. before: where it was drawn a moment ago.
export function homeOf(lamp, before) {
  const key = l => [l.old ? 0 : 1, l.signal !== null || l.answered ? 1 : 0, l.signal ?? -999, RANK[l.quality] || 0, l.light ? 1 : 0];
  const better = (a, b) => { const x = key(a), y = key(b), at = x.findIndex((v, i) => v !== y[i]); return at >= 0 && x[at] > y[at]; };
  const best = lamp.lines.reduce((a, b) => better(b, a) ? b : a, lamp.lines[0]), was = lamp.lines.find(l => l.bridge === before);
  if (!best) return null;
  return was && was.old === best.old && was.signal !== null && best.signal !== null && best.signal - was.signal < STAY_DB ? was.bridge : best.bridge;
}

// lamps: [{id, name, place: the bridge it stands at}], bridges: [id] in their order. Each bridge is the middle of its lamps, which stand left and right of it on a bow.
export function layout(lamps, bridges, width) {
  const across = Math.max(1, Math.min(bridges.length, Math.floor(width / 330))), room = width / across;
  const words = Math.min(112, room / 3 - 5);           // how wide a name may be: a bridge has a lamp on both sides
  const spread = Math.min(room / 2 - words / 2 - 4, 170), places = {bridges: {}, lamps: {}, across, words};
  let top = 0;
  places.tops = {};                // bridge -> the upper edge of its row
  for (let from = 0; from < bridges.length; from += across) {
    const some = bridges.slice(from, from + across);
    const groups = some.map(b => lamps.filter(l => l.place === b).sort((a, c) => natural(a.name, c.name) || (a.id < c.id ? -1 : 1)));
    const lines = Math.max(1, ...groups.map(g => Math.ceil(g.length / 2))), height = lines * ROW + 20;
    // Bridges that stand alone in the last line go to its middle.
    const left = (width - some.length * room) / 2;
    some.forEach((bridge, i) => {
      const x = left + room * (i + .5), y = top + height / 2 - 6, own = Math.ceil(groups[i].length / 2);
      places.bridges[bridge] = {x, y};
      places.tops[bridge] = top;
      groups[i].forEach((lamp, at) => {
        const row = Math.floor(at / 2) - (own - 1) / 2, bow = own > 2 ? 34 * (1 - Math.sqrt(1 - (row / (own / 2)) ** 2)) : 0;
        places.lamps[lamp.id] = {x: x + (at % 2 ? 1 : -1) * (spread - bow), y: y + row * ROW};
      });
    });
    top += height + (from + across < bridges.length ? 26 : 0);
  }
  return {...places, height: top};
}

// The lamps that the picked bridge never heard: in rows below its own ones.
export function placeUnheard(lamps, top, width, words) {
  const across = Math.max(1, Math.min(lamps.length, Math.floor(width / (words + 14)))), room = width / across;
  return {lamps: Object.fromEntries(lamps.map((l, i) => [l.id, {x: room * (i % across + .5), y: top + 50 + Math.floor(i / across) * (ROW + 6)}])),
    height: 50 + Math.ceil(lamps.length / across) * (ROW + 6)};
}

// What one bridge itself has measured, and nothing from another one. Lamps that neither it nor its linked partner has a light for are left out:
// it can't know them. A lamp that it has no numbers for gets an empty line, so that it is there as "never heard".
const NOTHING = {asked: null, answered: null, recent: null, quality: null, direct: null, relayed: null, route: null, signal: null, spread: null, replyMs: null, heardAt: null, earlier: null, restarted: false, old: false, light: false};
export function seenBy(bridge, lamps, links) {
  const near = [bridge, ...links.map(l => l.ends.map(e => e.bridge)).filter(ends => ends.includes(bridge)).flat()];
  return lamps.filter(l => l.lines.some(w => near.includes(w.bridge))).map(l => {
    const line = l.lines.find(w => w.bridge === bridge) || {...NOTHING, bridge};
    return {...l, lines: [line], place: bridge, unheard: !line.answered && !line.heardAt && line.signal === null};
  });
}

// The same on the user's picture: each thing where the user put it, the others in rows below. Nobody can guess their places, so the picture claims none.
function onPicture(about, things, width) {
  const w = width > 700 ? Math.min(width, Math.max(480, innerHeight * .8) * about.width / about.height) : width, height = w * about.height / about.width;
  const lamp = w < 700 ? 11 : LAMP, bridge = w < 700 ? 15 : BRIDGE;      // on a phone there is little room between them
  const at = {bridges: {}, lamps: {}, lamp, bridge, words: Math.min(112, w / 3 - 5), width: w, height, waiting: things.filter(t => !t.spot)};
  const inside = (v, r, most) => Math.min(most - r, Math.max(r, v));
  for (const t of things) {
    const r = t.kind === "lamps" ? lamp : bridge;
    if (t.spot) at[t.kind][t.id] = {x: inside(t.spot.x * w, r, w), y: inside(t.spot.y * height, r, height)};
  }
  return at;
}

// Where words fit on the picture. A name goes below its circle, above it or beside it, the words of a link somewhere on its line. They never lie on other
// words, and on a circle only if they must be there. What does not fit is left out, but never what must be there: that goes a bit further away, and if there
// is no free spot at all, where it covers the least, though never on a button of the map. seen: [left, top, right, bottom]. sat: things can lie outside, and no words lie across the edge.
// items: [{id, lines, font, must, along: the link's line}], the important ones first.
export function freeLabels(items, circles, drawn, pins, [left, top, right, bottom], sat = false, buttons = []) {
  const round = [...[...drawn].map(id => circles.get(id)), ...pins].map(c => [c.x - c.r, c.y - c.r, c.x + c.r, c.y + c.r]), taken = [...buttons], found = new Map();
  const over = (a, b) => Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0])) * Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]));
  const near = ({x, y, r}, half, more) => {
    const middle = sat && (x < left || x > right) ? x : Math.min(right - half, Math.max(left + half, x)), beside = y + 4 - more / 2;
    return [[middle, y + r + 15], [middle, y - r - 8 - more], [x + r + half + 2, beside], [x - r - half - 2, beside]];
  };
  // Up to four lines up or down, the nearest first, and always inside the picture.
  const anywhere = ({x, y, r}, half, more) => [1, 2, 3, 4].flatMap(n => [n, -n]).flatMap(n => [0, 1, -1].map(side => [
    Math.max(left + half, Math.min(right - half, x + side * (r + half + 2))), Math.max(top + 12, Math.min(bottom - more - 4, y + 4 - more / 2 + n * LINE))]));
  const outside = ({x, y}) => x < left || x > right || y < top || y > bottom;     // its name stays with it, and is not pulled into the picture
  for (const i of items) {
    paper.font = i.font;
    const half = Math.max(...i.lines.map(t => paper.measureText(t).width)) / 2 + 3, more = LINE * (i.lines.length - 1);
    const spots = i.along ? [.5, .4, .6, .3, .7, .2, .8].map(i.along).map(p => [p.x, p.y + 4]) : near(circles.get(i.id), half, more);
    const boxed = ([x, y]) => ({x, y, box: [x - half, y - 12, x + half, y + more + 4]});
    let best = spots.map(boxed)
      .filter(({box: b}) => (b[0] >= left && b[1] >= top && b[2] <= right && b[3] <= bottom || sat && (b[2] < left - 12 || b[3] < top - 12 || b[0] > right + 12 || b[1] > bottom + 12)) && !taken.some(t => over(b, t)))
      .map(s => ({...s, covers: round.reduce((sum, c) => sum + over(s.box, c), 0)})).reduce((a, b) => a && a.covers <= b.covers ? a : b, null);
    if (!best && i.must && !outside(circles.get(i.id))) best = anywhere(circles.get(i.id), half, more).map(boxed)
      .filter(({box}) => !buttons.some(b => over(box, b)))
      .map(s => ({...s, cost: [taken, round].map(those => those.reduce((sum, c) => sum + over(s.box, c), 0))}))
      .reduce((a, b) => !a || b.cost[0] - a.cost[0] < 0 || b.cost[0] === a.cost[0] && b.cost[1] < a.cost[1] ? b : a, null);
    if (!best || best.covers && !i.must) continue;
    found.set(i.id, best);
    taken.push(best.box);
  }
  return found;
}

const paper = document.createElement("canvas").getContext("2d");
// A name in at most two lines that are not wider than this.
export function twoLines(name, width, font) {
  paper.font = font;
  const fits = text => paper.measureText(text).width <= width;
  const cut = text => { let some = [...text]; if (fits(text)) return text; while (some.length && !fits(some.join("").trimEnd() + "…")) some = some.slice(0, -1); return some.join("").trimEnd() + "…"; };
  if (fits(name)) return [name];
  const words = name.split(/\s+/);
  let first = "";
  while (words.length > 1 && fits(first ? `${first} ${words[0]}` : words[0])) first = first ? `${first} ${words.shift()}` : words.shift();
  return first ? [first, cut(words.join(" "))] : [cut(name)];
}

// -- words -------------------------------------------------------------------------------------------------------------------

const pair = counts => counts && counts[1] ? `${counts[0]} of ${counts[1]} answered` : null;
const quality = line => QUALITY[line.quality];
const forgot = line => !line.heardAt && !line.answered && Boolean(line.earlier);       // it heard the lamp once, but its counts don't say it
const gone = line => line.restarted ? "Not heard since the bridge started" : "Not in its current counts";       // a bridge counts from 0 again when it starts
const result = line => line.old ? ["Old numbers", "none"] : forgot(line) && line.quality === null ? [gone(line), "none"] : quality(line);
const lastHeard = (line, now) => age(line.heardAt || line.earlier, now);
const times = line => line.asked ? `Asked ${count(line.asked, "time")}` : line.asked === 0 ? "Not asked" : "No numbers";
// The verdict is about the last questions, so the number next to it is, too.
const answers = (line, recent) => line.recent !== null ? `${line.recent}% of last ${recent}` : line.asked ? `${line.answered ?? 0} of ${line.asked}` : null;
const lineText = (line, recent) => [result(line)[0], answers(line, recent) && `${answers(line, recent)} questions answered`, line.signal !== null && `${line.signal} dBm`].filter(Boolean).join(", ");
const ROUTE = {direct: "The lamp hears this bridge directly.", relayed: "It answers only when other lamps may pass the question on."};

// -- the drawing -------------------------------------------------------------------------------------------------------------

const linkWord = link => link.old ? "Old" : link.up ? "Linked" : link.up === null ? "Not known" : "Link down";
function linkText(link) {
  const weak = link.ends.map(e => e.old ? null : e.rssi).filter(r => r !== null && r !== undefined);
  return linkWord(link) + (weak.length && link.up && !link.old ? `, ${Math.min(...weak)} dBm` : "");
}
const lineClass = line => `wire ${line.old ? "old" : line.quality || "unknown"} ${line.route === "relayed" ? "relayed" : ""}`;
const FONT = "Roboto, system-ui, sans-serif";

function label(x, y, lines, kind) {
  return draw("text", {class: kind, x, y, "text-anchor": "middle"}, lines.map((text, i) => draw("tspan", {x, dy: i ? LINE : 0}, text)));
}

// A line from circle to circle ({x, y, r}). It goes around the other circles, because a line through a lamp looks like a line between two lamps.
// box: [left, top, right, bottom] of the drawing. Straight if that works, else the smallest bow that does, else the one that stays farthest away.
const FREE = 6, CLEAR = 2.5, BESIDE = 30, BOWS = [0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6, 7, -7, 8, -8, 10, -10, 12, -12].flatMap(n => (n ? [.5, .2, .8, .05, .95] : [.5]).map(along => [n * 14, along]));       // how far out, and where
// box: where it may go. null: near its two ends, and straight if there is no clear way (the satellite map, where many circles can lie on each other).
export function reach(a, b, others, box) {
  const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, up = dx > 0 ? 1 : -1;      // the names are below the lamps, so first over them
  const edge = (p, to) => { const l = Math.hypot(to.x - p.x, to.y - p.y) || 1; return {x: p.x + (to.x - p.x) * p.r / l, y: p.y + (to.y - p.y) * p.r / l}; };
  const tight = !box, side = Math.max(a.r, b.r) + BESIDE;
  box ||= [Math.min(a.x, b.x) - side, Math.min(a.y, b.y) - side, Math.max(a.x, b.x) + side, Math.max(a.y, b.y) + side];
  let best = null, straight = null;
  for (const [bow, along] of BOWS) {
    const c = {x: a.x + dx * along + dy / d * 2 * bow * up, y: a.y + dy * along - dx / d * 2 * bow * up}, s = edge(a, c), e = edge(b, c);
    const point = t => ({x: s.x * (1 - t) ** 2 + c.x * 2 * t * (1 - t) + e.x * t ** 2, y: s.y * (1 - t) ** 2 + c.y * 2 * t * (1 - t) + e.y * t ** 2});
    const [x, y] = ["x", "y"].map(v => { const turn = (s[v] - c[v]) / (s[v] - 2 * c[v] + e[v]), all = [s[v], e[v], ...turn > 0 && turn < 1 ? [point(turn)[v]] : []]; return [Math.min(...all), Math.max(...all)]; });
    const inside = x[0] >= box[0] && x[1] <= box[2] && y[0] >= box[1] && y[1] <= box[3];
    if (!inside && best) continue;
    // Along the line in steps: as far as nothing can come nearer than what was found, but at least one pixel. So no circle is stepped over, however long the line is.
    const fast = 2 * Math.max(Math.hypot(c.x - s.x, c.y - s.y), Math.hypot(e.x - c.x, e.y - c.y)) || 1;
    let gap = inside ? FREE : -Infinity;          // more than enough does not count
    for (const o of others) {
      const far = o.r + FREE;
      if (o.x < x[0] - far || o.x > x[1] + far || o.y < y[0] - far || o.y > y[1] + far) continue;
      for (let t = 0; !(gap <= best?.gap); t = Math.min(1, t)) {
        const p = point(t), here = Math.hypot(p.x - o.x, p.y - o.y) - o.r;
        gap = Math.min(gap, here);
        if (t >= 1) break;
        t += Math.max(1, here - gap) / fast;
      }
    }
    if (!best || gap > best.gap) best = {gap, point, long: Math.hypot(e.x - s.x, e.y - s.y) || 1, d: bow ? `M${s.x} ${s.y}Q${c.x} ${c.y} ${e.x} ${e.y}` : `M${s.x} ${s.y}L${e.x} ${e.y}`};
    straight ||= best;
    if (gap >= FREE) break;
  }
  return tight && best.gap < CLEAR ? straight : best;
}

// The lines of the drawing before. They are the same as long as nothing has moved, and finding them takes the longest: a tap must not wait for it.
let known = new Map(), knownFor = "";
export function wayFinder(circles, among, box) {
  const now = JSON.stringify([box, [...circles], [...among]]);
  if (now !== knownFor) [known, knownFor] = [new Map(), now];
  return (from, to) => {
    const name = JSON.stringify([from, to]);
    if (!known.has(name)) known.set(name, reach(circles.get(from), circles.get(to), [...among].filter(id => id !== from && id !== to).map(id => circles.get(id)), box));
    return known.get(name);
  };
}

function picture(context, lamps, bridges, room) {
  const {view, render, now} = context, sat = onSatellite() && !onPhoto(view), on = sat || onPhoto(view), edit = sat ? placingGround() : placing(view), things = on ? thingsOf(view, lamps, bridges, sat) : [];
  const at = sat ? ground(context, things, room) : on ? onPicture(view.map.picture, things, room) : layout(lamps.filter(l => !l.unheard), bridges.map(b => b.id), room), width = at?.width || room;
  if (!at) return frame(room);                             // the satellite map comes in a moment
  const lampR = at.lamp || LAMP, bridgeR = at.bridge || BRIDGE;
  const waiting = on ? at.waiting : lamps.filter(l => l.unheard), low = new Set(waiting.map(t => t.id)), drawn = new Set([...lamps, ...bridges].map(t => t.id).filter(id => !low.has(id)));
  if (sat) [lamps, bridges] = [lamps, bridges].map(some => some.filter(t => drawn.has(t.id) && at[some === lamps ? "lamps" : "bridges"][t.id] || low.has(t.id)));
  for (const id of drawn) if (sat && !at.lamps[id] && !at.bridges[id]) drawn.delete(id);
  const below = at.height + 34, more = waiting.length ? placeUnheard(waiting, below, width, at.words) : null;
  for (const t of waiting) at[t.kind || "lamps"][t.id] = more.lamps[t.id];
  const head = !on && at.across > 1 && view.map.links.some(l => l.ends.every(e => at.bridges[e.bridge])) ? 26 : 0, box = sat ? null : [0, -head, width, at.height];
  const circles = new Map([...Object.entries(at.lamps).map(([id, p]) => [id, {...p, r: lampR}]), ...Object.entries(at.bridges).map(([id, p]) => [id, {...p, r: bridgeR}])]);
  const between = wayFinder(circles, on ? drawn : new Set(circles.keys()), box);
  // On the satellite map the lines end in the middle, under the circles: these keep their size while the lines grow.
  const path = (from, to) => { const {d} = between(from, to), [a, b] = [from, to].map(id => circles.get(id)); return sat ? `M${a.x} ${a.y}L${d.slice(1)}L${b.x} ${b.y}` : d; };
  const show = what => () => { open = what; render(); uncover(); };
  const key = what => e => { if (["Enter", " "].includes(e.key)) { e.preventDefault(); what(); } };
  const tap = what => ({onclick: what, onkeydown: key(what), tabindex: 0, role: "button"});
  const wires = [], marks = [], words = [], pins = [], stuck = [];
  // First the lines that matter less, so that the others are on top.
  const all = (edit ? [] : lamps).filter(l => !l.unheard && drawn.has(l.id)).flatMap(l => l.lines.filter(w => drawn.has(w.bridge)).map(w => [l, w])).sort(([a, v], [b, w]) => (v.bridge === a.place) - (w.bridge === b.place));
  for (const [lamp, line] of all) {
    const way = between(lamp.id, line.bridge), d = path(lamp.id, line.bridge), picked = open?.lamp === lamp.id;
    const chosen = lamp.pinned && lamp.entry.ways.find(w => w.id === lamp.pinned)?.device === line.bridge;
    const faint = open?.lamp ? !picked : open?.bridge ? line.bridge !== open.bridge : line.bridge !== lamp.place && !chosen;
    wires.push(draw("g", {class: `line ${faint ? "faint" : ""}`, onclick: show({lamp: lamp.id, bridge: line.bridge})},
      draw("title", null, `${lamp.name}, ${bridges.find(b => b.id === line.bridge).name}: ${lineText(line, view.map.recent)}`),
      draw("path", {class: "reach", d}), on && draw("path", {class: "casing", d}), draw("path", {class: lineClass(line), d})));
    if (chosen) {                  // the pin sits on the line to the bridge that was chosen
      const {x, y} = way.point(10 / way.long);
      pins.push(sign(x, y, "pin"));
      stuck.push({x, y, r: 9});
    }
    if (!line.old && line.quality === "none" && !faint) {
      const {x, y} = way.point(.5);
      marks.push(draw("path", {class: "cross", d: `M${x - 5} ${y - 5}l10 10M${x + 5} ${y - 5}l-10 10`}));
    }
  }
  const lines = Object.fromEntries(bridges.map(b => [b.id, [...twoLines(b.name, at.words, `700 13px ${FONT}`), ...b.online === false ? ["Offline"] : []]]));
  const lampFont = `500 13px ${FONT}`, chosenFirst = [...lamps].sort((a, b) => (b.id === open?.lamp) - (a.id === open?.lamp));
  const linked = link => !edit && link.ends.every(e => at.bridges[e.bridge] && drawn.has(e.bridge));
  const free = on && freeLabels([...bridges.map(b => ({id: b.id, lines: lines[b.id], font: `700 13px ${FONT}`, must: true})),
    ...chosenFirst.map(l => ({id: l.id, lines: twoLines(l.name, at.words, lampFont), font: lampFont, must: l.id === open?.lamp})).filter(i => drawn.has(i.id)),
    ...view.map.links.flatMap((link, i) => linked(link) ? [{id: `link-${i}`, lines: [linkText(link)], font: `12px ${FONT}`, along: between(...link.ends.map(e => e.bridge)).point}] : [])],
  circles, drawn, stuck, sat ? at.seen : [0, 0, width, at.height], sat, at.taken);
  const links = view.map.links.map((link, i) => {
    if (!linked(link)) return null;
    const [a, b] = link.ends.map(e => at.bridges[e.bridge]);
    const flat = a.y === b.y, high = on ? 0 : at.tops[link.ends[0].bridge] - 4, [up, down] = a.y < b.y ? [a, b] : [b, a];
    const from = up.y + BRIDGE + 12 + LINE * lines[up === a ? link.ends[0].bridge : link.ends[1].bridge].length, middle = on ? free.get(`link-${i}`) : {x: (a.x + b.x) / 2, y: flat ? high - 6 : (from + down.y - BRIDGE) / 2 + 4};
    const d = on ? path(...link.ends.map(e => e.bridge)) : flat ? `M${a.x} ${a.y - BRIDGE}Q${a.x} ${high} ${a.x + (b.x > a.x ? 46 : -46)} ${high}H${b.x + (b.x > a.x ? -46 : 46)}Q${b.x} ${high} ${b.x} ${b.y - BRIDGE}` : `M${up.x} ${from}L${down.x} ${down.y - BRIDGE}`;
    if (middle) words.push(label(middle.x, middle.y, [linkText(link)], "on-link"));
    return draw("g", {class: "line", k: `link-${i}`, "aria-label": `Link between ${link.ends.map(e => bridges.find(x => x.id === e.bridge).name).join(" and ")}: ${linkWord(link)}`, ...tap(show({link: i}))},
      draw("path", {class: "reach", d}), on && draw("path", {class: "casing", d}), draw("path", {class: `link ${link.old ? "old" : link.up ? "up" : link.up === null ? "unknown" : "down"}`, d}));
  });
  const nameAt = (id, x, y, text) => { const spot = free && drawn.has(id) ? free.get(id) : {x, y}; return spot && label(spot.x, spot.y, text, "name"); };
  const does = (thing, what) => edit && sat ? movableGround(things.find(t => t.id === thing)) : edit ? movable(context, things.find(t => t.id === thing), circles.get(thing), {width, height: at.height}) : {"aria-pressed": what.pressed, ...tap(show(what.show))};
  const nodes = lamps.map(lamp => {
    const {x, y} = at.lamps[lamp.id], names = twoLines(lamp.name, at.words, lampFont), picked = open?.lamp === lamp.id, silent = !lamp.lines.some(l => !l.old && (l.answered || l.heardAt));
    return draw("g", {class: `node ${picked ? "picked" : ""} ${silent ? "silent" : ""}`, k: `node-${lamp.id}`,
      "aria-label": [lamp.name, lamp.pinned && "bridge chosen by you", lamp.unheard && (forgot(lamp.lines[0]) ? gone(lamp.lines[0]).toLowerCase() : "never heard by this bridge"), lamp.changes && "changes its bridge often"].filter(Boolean).join(", "), ...does(lamp.id, {pressed: String(picked), show: picked ? null : {lamp: lamp.id}})},
    draw("title", null, lamp.name),
    on && drawn.has(lamp.id) ? draw("circle", {class: "touch", cx: x, cy: y, r: 22}) : draw("rect", {class: "touch", x: x - at.words / 2, y: y - 22, width: at.words, height: 72, rx: 12}), draw("circle", {class: "dot", cx: x, cy: y, r: lampR}),
    lamp.number ? draw("text", {class: "digit", x, y: y + 4.5, "text-anchor": "middle"}, String(lamp.number)) : null,
    lamp.changes && sign(x - 16, y - 14, "swap"),
    nameAt(lamp.id, x, y + lampR + 15, names), lamp.unheard && !on && label(x, y + lampR + 15 + LINE * names.length, [forgot(lamp.lines[0]) ? `Heard ${lastHeard(lamp.lines[0], now)}` : times(lamp.lines[0])], "asked"));
  });
  const hubs = bridges.map(b => {
    const {x, y} = at.bridges[b.id], picked = open?.bridge === b.id && !open.lamp;
    return draw("g", {class: `node hub ${picked ? "picked" : ""} ${b.online === false ? "off" : ""}`, k: `hub-${b.id}`, "aria-label": `${b.name}, ${b.online === false ? "offline" : "bridge"}`,
      ...does(b.id, {pressed: String(picked), show: picked ? null : {bridge: b.id}})},
    draw("title", null, b.name), draw("circle", {class: "dot", cx: x, cy: y, r: bridgeR}),
    draw("path", {class: "waves", transform: `translate(${x} ${y}) scale(${bridgeR / BRIDGE}) translate(-12 -13)`, d: "M12 13v8M8.500 9.500a5 5 0 0 1 7 0M5.500 6.500a9.200 9.200 0 0 1 13 0M12 13h.01"}),
    nameAt(b.id, x, y + bridgeR + 16, lines[b.id]));
  });
  const kinds = [["bridges", "bridge"], ["lamps", "lamp"]].map(([kind, word]) => [waiting.filter(t => t.kind === kind).length, word]).filter(([n]) => n);
  const title = on ? `Not on the ${sat ? "map" : "picture"} yet: ${kinds.map(([n, word]) => count(n, word)).join(", ")}` : `${waiting.some(l => forgot(l.lines[0])) ? "No answer in its counts" : "Never heard by this bridge"}: ${count(waiting.length, "lamp")}`;
  if (sat) return onGround(context, {things, lines: [links, wires], small: [marks, words, hubs.filter((_, i) => drawn.has(bridges[i].id)), nodes.filter((_, i) => drawn.has(lamps[i].id)), pins],
    waiting: [...hubs.filter((_, i) => low.has(bridges[i].id)), ...nodes.filter((_, i) => low.has(lamps[i].id))], more, edit, width, title});
  const svg = draw("svg", {class: `map ${open ? "picking" : ""} ${edit ? "edit" : ""}`, viewBox: `0 ${-head} ${width} ${(more ? below + more.height : at.height) + head}`, role: "group", "aria-label": "Network map. The same is in the table below."},
    edit && draw("rect", {class: "touch", x: 0, y: 0, width, height: at.height, onclick: tapPhoto(context, things)}),
    links, wires, marks, words, hubs, more && [draw("path", {class: "divide", d: `M8 ${below - 16}H${width - 8}`}), label(width / 2, below + 8, twoLines(title, width - 16, `700 14px ${FONT}`), "part-name")], nodes, pins);
  return on ? h("div", {class: "photo", style: {"max-width": `${width}px`}}, photo(view.map.picture), svg) : svg;
}

// The same on the satellite map. Only the lines grow with it: the circles, signs and words keep their size (satellite.js, stretch).
function onGround(context, {things, lines, small, waiting, more, edit, width, title}) {
  const scene = draw("g", {class: "scene leaflet-zoom-animated"}, lines, small);
  for (const node of small.flat()) {
    const at = node.querySelector(".dot, circle"), words = node.tagName === "text" && node;
    const [x, y] = at ? [at.getAttribute("cx"), at.getAttribute("cy")] : words ? [words.getAttribute("x"), words.getAttribute("y")] : node.getAttribute("d").match(/-?[\d.]+/g).map((v, i) => +v + 5);
    node.classList.add("steady");
    node.style.transformOrigin = `${x}px ${y}px`;
  }
  const kind = `map ${open ? "picking" : ""} ${edit ? "edit" : ""}`;
  return h("div", {class: "photo"}, frame(width, draw("svg", {class: `${kind} over`, role: "group", "aria-label": "Lamps and bridges on the map. The same is in the table below."}, scene), scene),
    more && draw("svg", {class: `${kind} waiting`, viewBox: `0 18 ${width} ${16 + more.height}`, role: "group", "aria-label": title}, label(width / 2, 42, twoLines(title, width - 16, `700 14px ${FONT}`), "part-name"), waiting));
}

// Lamps and bridges with their spots on the user's picture or on the satellite map.
const thingsOf = (view, lamps, bridges, sat) => [...bridges.map(b => ({id: b.id, name: b.name, kind: "bridges", spot: sat ? groundOf(b.id, view.map.ground[b.id]) : spotOf(b.id, view.map.spots[b.id])})),
  ...lamps.map(l => ({id: l.id, name: l.name, kind: "lamps", spot: sat ? groundOf(l.id, l.ground) : spotOf(l.id, l.spot)}))];

// What was tapped stays in sight above the panel.
function uncover() {
  const node = document.querySelector(".map .picked"), sheet = document.querySelector(".sheet");
  if (!node || !sheet) return;
  const over = node.getBoundingClientRect().bottom + 12 - sheet.getBoundingClientRect().top;
  if (over > 0) scrollBy(0, over);
}

function sign(x, y, name) {
  return draw("g", {class: `sign ${name}`}, draw("circle", {cx: x, cy: y, r: 9}),
    draw("path", {transform: `translate(${x - 6.5} ${y - 6.5}) scale(.54)`, d: name === "pin" ? "M8 3h8M10 3v7l-3 4h10l-3-4V3M12 14v7" : "M4 8h15M15 4l4 4-4 4M20 16H5M9 12l-4 4 4 4"}));
}

// -- the panel ---------------------------------------------------------------------------------------------------------------

// Which bridge sends for the lamp: the same words as on its page. null: its bridge does not tell.
function sentBy(lamp) {
  const {ways, pinned} = lamp, name = senderName(lamp), used = ways.find(w => w.id === lamp.used);
  return name && `Sent by ${name}${ways.length < 2 ? "" : pinned ? ", because you chose it" : senderId(lamp) === used.device ? ". The add-on chose it" : `. That is set on ${used.bridge}`}.`;
}

function lampPanel(context, lamp, bridges) {
  const {view, now, act} = context, entry = lamp.entry, name = id => bridges.find(b => b.id === id)?.name || "Bridge";
  const lines = [...lamp.lines].sort((a, b) => (b.bridge === open.bridge) - (a.bridge === open.bridge) || (b.bridge === lamp.place) - (a.bridge === lamp.place));
  const told = entry.sender && (entry.sender.choices.length > 1 || entry.sender.by);
  const used = entry.ways.find(w => w.id === entry.used), pinned = entry.ways.find(w => w.id === entry.pinned);
  return [h("div", {class: "links-row"},
    h("a", {class: "tonal", href: `#/lamp/${encodeURIComponent(lamp.id)}`, k: "to-lamp"}, "Open lamp"),
    entry.sender?.can && h("button", {type: "button", class: "tonal", k: "pin", onclick: () => pickSender(context, entry)}, icon("pin"), pinned ? "Change bridge" : "Choose bridge"),
    !entry.askProblem && !run && h("button", {type: "button", class: "tonal", k: "measure-lamp", onclick: () => measure(context, [lamp], view.map.enough)}, `Ask ${view.map.enough} times`)),
  [told && sentBy(entry), changeNotes(entry)].map(what => what && h("p", null, what)),
  entry.sender?.note && h("p", {class: "caution"}, icon("warn"), entry.sender.note),
  told && !entry.sender.can && h("p", {class: "quiet"}, entry.sender.why),
  pinned && pinned !== used && h("p", {class: "caution"}, icon("warn"), `${pinned.bridge} can't reach the lamp now. Until it can, commands go through ${used.bridge}.`),
  lamp.changes && h("p", {class: "caution"}, icon("warn"), `The add-on changed the bridge for this lamp ${lamp.changes} times in the last 24 hours. If that is a problem, choose one bridge.`),
  entry.askProblem && h("p", {class: "quiet"}, entry.askProblem === "number" ? "The add-on does not know this lamp's number, so nothing can be measured. Set it on the lamp's page." : ASK_PROBLEM[entry.askProblem]),
  lamp.unheard ? h("div", {class: "part"}, h("h3", null, name(lamp.place)), h("p", {class: "line"}, h("span", {class: "pill none"}, forgot(lines[0]) ? gone(lines[0]) : "Never heard")),
    h("p", null, `${forgot(lines[0]) ? `Last heard ${lastHeard(lines[0], now)}. ${lines[0].restarted ? "Since then the bridge has started again, and it counts from 0." : "That is not in the bridge's current counts."}` : "As far as the add-on knows, this bridge has never heard this lamp."} ${lines[0].asked ? `It asked ${count(lines[0].asked, "time")} and got no answer.` : lines[0].asked === 0 ? "It has not asked it yet." : "It has no numbers for it."}`))
  : lines.map(l => h("div", {class: "part"}, h("h3", null, name(l.bridge)),
    h("p", {class: "line"}, h("span", {class: `pill ${result(l)[1]}`}, result(l)[0]), signalChip(l.signal)),
    l.old && h("p", {class: "quiet"}, l.moved ? "These numbers are from before the bridge was moved." : bridges.find(b => b.id === l.bridge)?.online === false ? "The bridge is offline. This is what it said before." : "The bridge has not told new numbers for a while."),
    rows([["All questions asked", l.asked === null || l.asked === undefined ? null : String(l.asked)], ["Of these answered", l.asked ? String(l.answered ?? 0) : null],
      l.recent !== null && [`Last ${view.map.recent} questions`, `${l.recent}% answered`],
      ["Asked directly", pair(l.direct) || (l.direct ? "Not tried" : null)], ["Lamps may pass it on", pair(l.relayed) || (l.relayed ? "Not tried" : null)],
      ["Signal of its answers", l.signal === null || l.signal === undefined ? null : l.spread ? `${l.spread[1]} dBm on average, ${l.spread[2]} dBm at best` : `${l.signal} dBm`], ["Reply time", l.replyMs && `${l.replyMs[1]} ms on average, ${l.replyMs[0]} to ${l.replyMs[2]} ms`],
      ["Last heard", forgot(l) ? `${lastHeard(l, now)}, ${l.restarted ? "before the bridge started again" : "not in the bridge's current counts"}` : age(l.heardAt, now)]]),
    l.route && h("p", {class: "quiet"}, ROUTE[l.route]),
    l.quality === null && !l.old && h("p", {class: "quiet"}, `The map needs at least ${view.map.enough} questions before it says how good this is.`)))];
}

const day = at => at ? new Date(at).toLocaleString("en-US", {dateStyle: "medium", timeStyle: "short"}) : null;

function bridgePanel({view, now}, bridge, lamps) {
  const best = lamps.filter(l => l.place === bridge.id && l.lines.some(w => w.bridge === bridge.id && !w.old && w.heardAt)).length;
  const heard = lamps.filter(l => l.lines.some(w => w.bridge === bridge.id && (w.heardAt || w.earlier))).length;
  return [bridge.online === false && h("p", {class: "caution"}, icon("warn"), "This bridge is offline. Its lines show old numbers."),
    rows([["Heard so far", count(heard, "lamp")], bridge.online !== false && !only && ["Hears best", count(best, "lamp")],
      only && bridge.link && [`Link to ${bridge.link.to || "another bridge"}`, bridge.link.up === null ? null : bridge.link.up ? "Connected" : "Not connected"], only && bridge.link && ["Link signal", bridge.link.rssi === null ? null : `${bridge.link.rssi} dBm`], !bridge.bluetooth && ["Wi-Fi signal", bridge.wifi === null ? null : `${bridge.wifi} dBm`], ["Last report", age(bridge.reportAt, now)],
      !bridge.bluetooth && ["Board", bridge.model], !bridge.bluetooth && ["ESPHome version", bridge.esphome], !bridge.bluetooth && ["Firmware built on", day(bridge.built)]]),
    bridge.link && !view.map.links.some(l => l.ends.some(e => e.bridge === bridge.id)) && h("p", {class: "quiet"}, "It has a link to another bridge, but does not say to which one. So the map has no line for it.")];
}

const linkPanel = ({now}, link, bridges) => link.ends.map(e => h("div", {class: "part"}, h("h3", null, `${bridges.find(b => b.id === e.bridge)?.name} says`),
  e.old && h("p", {class: "quiet"}, e.moved ? "This is from before a bridge was moved." : "This bridge is offline. This is what it said before."),
  rows([["Link", e.up === null || e.up === undefined ? null : e.up ? "Connected" : "Not connected"], ["Signal", e.rssi === null || e.rssi === undefined ? null : `${e.rssi} dBm`], ["Other bridge heard", age(e.heardAt, now)]])));

function panel(context, lamps, bridges) {
  const {view, render} = context, lamp = lamps.find(l => l.id === open?.lamp), bridge = !open?.lamp && bridges.find(b => b.id === open?.bridge), link = view.map.links[open?.link];
  if (!lamp && !bridge && !link) return null;
  return h("section", {class: "sheet", "aria-label": lamp?.name || bridge?.name || "Bridge link"},
    h("div", {class: "head"}, h("h2", null, lamp?.name || bridge?.name || "Link between two bridges"), iconButton("close", "Close", () => { leaveMap(); render(); })),
    h("div", {class: "scroller", k: `sheet-${open.lamp || open.bridge || "link"}`, tabindex: 0, role: "group", "aria-label": "Details"},
      lamp ? lampPanel(context, lamp, bridges) : bridge ? bridgePanel(context, bridge, lamps) : linkPanel(context, link, bridges)));
}

// -- measuring: the same question as "Ask" on a lamp's page, one lamp after the other -------------------------------------------

async function measure({act, render}, lamps, times) {
  if (run) return;
  let failed = 0, row = 0;
  const mine = run = {at: 0, of: lamps.length * times, name: "", stop: false};
  for (let round = 0; round < times; round++) {
    for (const lamp of lamps) {
      if (mine.stop) break;
      Object.assign(mine, {at: mine.at + 1, name: lamp.name});
      render();
      if (await act.call("ask", {lamps: [lamp.id]})) row = 0;
      else { failed++; row++; }                                           // the others still get their question
      if (row >= GIVE_UP) mine.stop = true;
      for (let ms = 0; ms < PAUSE_MS && !mine.stop; ms += 200) await new Promise(done => setTimeout(done, 200));
    }
  }
  run = null;
  render();
  if (row >= GIVE_UP) toast(`Stopped, because ${row} questions in a row did not go out. Try again later.`);
  else if (failed) toast(`${failed} of ${count(mine.at, "question")} did not go out.`);
}

function measuring(context, lamps) {
  const able = lamps.filter(l => !l.entry.askProblem && l.entry.reach === "ok" && (!only || l.lines[0].light)), {view, render} = context;
  const minutes = times => { const m = Math.ceil(able.length * times * PAUSE_MS / 60000); return `About ${count(m, "minute")}`; };
  if (run) return h("div", {class: "card measuring"}, h("div", {class: "head"}, h("div", null, h("h2", null, run.stop ? "Stopping…" : `Asking ${run.name}`), h("p", {role: "status"}, `Question ${run.at} of ${run.of}`)),
    h("button", {type: "button", class: "outlined", k: "stop-measuring", onclick: () => { run.stop = true; render(); }}, "Stop")),
  h("progress", {max: run.of, value: run.at, "aria-label": "Questions asked"}));
  return h("button", {type: "button", class: "primary", k: "measure", disabled: !able.length, onclick: () => choose("Measure now",
    [[1, "Ask each lamp once", minutes(1)], [view.map.enough, `Ask each lamp ${view.map.enough} times`, `${minutes(view.map.enough)}. Usually enough for a color.`]], undefined, times => measure(context, able, times))}, icon("refresh"), "Measure now");
}

// -- the page ----------------------------------------------------------------------------------------------------------------

// The diagram has no places. So there it asks first what to put them on.
function placeButton(context, sat) {
  const {source} = context.view.map.satellite, onPicture = () => startPhoto(context), onMap = () => { showMap("satellite"); startGround(context); };
  return h("div", {class: "links-row", k: "place-row"}, h("button", {type: "button", class: "tonal", k: "place", onclick: sat ? onMap : onPhoto(context.view) ? onPicture : () => choose("Place them on what?", [
    [onMap, nameOf(source), source ? null : "From a map service on the internet, which you choose first."],
    [onPicture, context.view.map.picture ? "My picture" : "A picture of my own", "A photo from above or a screenshot. It stays in the add-on."]], undefined, start => start())}, icon("pin"), "Place lamps and bridges"));
}

const sample = (kind, text) => h("li", null, draw("svg", {viewBox: "0 0 44 14", "aria-hidden": "true"}, draw("line", {class: `wire ${kind}`, x1: 3, y1: 7, x2: 41, y2: 7}),
  kind === "none" && draw("path", {class: "cross", d: "M17 2l10 10M27 2l-10 10"})), h("span", null, text));

function table(lamps, bridges, now, recent) {
  const name = id => bridges.find(b => b.id === id)?.name;
  return h("div", {class: "table-box scroller", k: "map-table"}, h("table", null, h("caption", {class: "hidden"}, "What each bridge has measured of each lamp"),
    h("thead", null, h("tr", null, ["Lamp and bridge", "Result", "Answered", "Signal", "Last heard"].map((t, i) => h("th", {scope: "col", class: i ? null : "stick"}, t)))),
    h("tbody", null, lamps.flatMap(l => l.lines.map(w => h("tr", null, h("th", {scope: "row", class: "stick"}, h("a", {href: `#/lamp/${encodeURIComponent(l.id)}`, k: `row-${l.id}-${w.bridge}`}, l.name), h("small", null, name(w.bridge))),
      h("td", {class: "words"}, l.unheard && !forgot(w) ? "Never heard" : result(w)[0]), h("td", null, answers(w, recent) || "–"), h("td", null, w.signal === null || w.signal === undefined ? "–" : `${w.signal} dBm`),
      h("td", null, lastHeard(w, now) || "–")))))));
}

export function mapPage(context) {
  const {view, now} = context, top = topBar("Network map", {back: "#/bridges"});
  let lamps = view.map.lamps.filter(l => l.lines.length).map(l => {
    const entry = view.lamps.find(e => e.id === l.id), home = homeOf(l, homes.get(l.id));
    if (!only) homes.set(l.id, home);
    return entry && {...l, entry, place: home, name: entry.name, number: entry.number, pinned: entry.pinned};
  }).filter(Boolean).sort((a, b) => natural(a.name, b.name));
  // Linked bridges next to each other.
  let bridges = [];
  for (const b of view.bridges) {
    const link = view.map.links.find(l => l.ends.some(e => e.bridge === b.id)), other = link?.ends.find(e => e.bridge !== b.id).bridge;
    for (const one of [b, view.bridges.find(x => x.id === other)]) if (one && !bridges.includes(one)) bridges.push(one);
  }
  if (!lamps.length && !bridges.length) return {top, body: h("p", {class: "empty"}, "No lamps and no bridges yet, so there is nothing to draw.")};
  const total = lamps.length, all = bridges, width = Math.min(document.documentElement.clientWidth, 1400) - 24;
  if (placing(view)) {
    return {top, wide: true, body: h("div", {class: "page wide"}, placingBar(context, thingsOf(view, lamps, bridges)), picture(context, lamps, bridges, width), photoCard(context))};
  }
  const sat = onSatellite() && !onPhoto(view), off = sat && !view.map.satellite.source;
  if (sat && !off) {
    const some = thingsOf(view, lamps, bridges, true);
    startPlacing(some);
    if (placingGround()) {
      const drawing = picture(context, lamps, bridges, width);
      return {top, wide: true, body: h("div", {class: "page wide"}, groundBar(context.render), drawing)};
    }
  }
  const one = all.find(b => b.id === only);
  if (!one) only = null;
  else [lamps, bridges] = [seenBy(only, lamps, view.map.links), [one]];
  const pick = (id, text) => h("button", {type: "button", class: "chip", k: `only-${id || "all"}`, "aria-pressed": String(only === id), onclick: () => { only = id; open = null; context.render(); }}, text);
  return {top, wide: true, foot: panel(context, lamps, bridges), body: h("div", {class: "page wide"},
    mapPicker(context), off ? sourceCard(context) : placeButton(context, sat),
    all.length > 1 && h("div", {class: "chips scroller", k: "map-bridges", role: "group", "aria-label": "Which bridge"}, pick(null, "All bridges"), all.map(b => pick(b.id, b.name))),
    h("p", {class: "quiet"}, !total ? "No lamps yet, only bridges." : one ? `Only what ${one.name} measured itself. Tap a lamp or a line for the numbers.` : "Each line shows how well a bridge hears a lamp. Tap a lamp or a line for the numbers.",
      total > lamps.length && ` ${count(total - lamps.length, "lamp")} of other bridges ${total - lamps.length === 1 ? "is" : "are"} not shown.`),
    !off && picture(context, lamps, bridges, width),
    measuring(context, lamps),
    one && all.length > 1 && h("p", {class: "quiet"}, "Every bridge that has the lamp asks it. This view shows only the answers that this bridge heard."),
    sat ? !off && sourceCard(context) : photoCard(context),
    h("div", {class: "map-words"}, card(null, h("h2", null, "What the lines mean"), h("ul", {class: "legend"},
      sample("good", `Good: 80% or more of the last ${view.map.recent} questions answered`), sample("fair", "Fair: 50% or more"), sample("poor", "Poor: less than 50%"), sample("none", "No answer"),
      sample("unknown", `Not measured enough: fewer than ${view.map.enough} questions`), sample("good relayed", "Gaps: answers only through other lamps"), sample("old", "Gray: old numbers, or the bridge is offline"))),
    card(null, h("h2", null, "What the map can't show"), h("p", null, "Lamps pass messages on to each other, but they don't say which lamp reaches which. So there are no lines between lamps."),
      h("p", null, (onPhoto(view) || sat ? "Lamps and bridges stand where you put them." : `${one ? "" : "A lamp stands next to the bridge that hears it best. "}The diagram shows no distances and no rooms.`) + " The signal is that of the lamp's answers, and an answer may have been passed on by another lamp nearby."))),
    total > 0 && card({class: "card map-list"}, h("h2", null, "All numbers"), table(lamps, bridges, now, view.map.recent)))};
}
