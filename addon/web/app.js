// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
import {confirmFirst, h, icon, say, toast} from "./util.js";
import {count} from "./text.js";
import {topBar} from "./parts.js";
import {lampsPage, list, wide} from "./lamps.js";
import {groupPage, groupsPage} from "./groups.js";
import {effectsPage} from "./effects.js";
import {forgetColors, lampPage, severalPage} from "./lamp.js";
import {leaveOrder, orderPage, showsPage, tickShows} from "./shows.js";
import {bridgesPage} from "./bridges.js";
import {bridgePage} from "./bridge.js";
import {networksPage} from "./networks.js";
import {exportPage, forgetConfig, importPage} from "./config.js";
import {forgetKey, networkPage} from "./network.js";
import {pairPage} from "./pair.js";
import {forgetRekey, rekeyPage} from "./rekey.js";
import {forgetMap, leaveMap, mapPage} from "./map.js";
import {samePage} from "./same.js";
import {addBridgePage, nothingAdded} from "./add.js";
import {forgetSupport, supportLink, supportPage} from "./support.js";
import {forgetUpdate, updatePage} from "./update.js";

const app = document.getElementById("app");
const POLL_MS = 2000;
const START_MS = 6000;         // a bridge says within this time that a show has started
let view = null, revision = "", clock = 0, lost = false, held = false, wanted = false, epoch = 0, queue = Promise.resolve(), busy = 0, pressed = false;
let asked = 0, seen = 0;         // requests for the state are counted: the last one, and the one whose answer is shown
const questions = new Map();  // requests on the way that may be answered with a question -> how many alike, and whether one was asked
const plays = new Set();      // the shows that were asked for and did not start yet; Stop ends them
const waits = new Map();      // shows that were sent, until the bridge says that they play; each for START_MS at most
const player = show => show.startsWith("script.") ? "" : show.slice(0, show.lastIndexOf(":"));      // who plays it: one at a time
const starts = new Map();     // the same for effects: with their lamps, because Stop is for some lamps only
const withMembers = ids => ids.flatMap(id => [id, ...(view.lamps.find(l => l.id === id)?.members || []).map(m => m.id)]);

// -- theme: Home Assistant's own setting if this page can see it, else the browser's --------------------------------------
const light = matchMedia("(prefers-color-scheme: light)");
function theme() {
  let dark;
  try {
    if (parent !== window) dark = parent.document.querySelector("home-assistant")?.hass?.themes?.darkMode;
  } catch { /* another origin */ }
  const name = (dark ?? !light.matches) ? "dark" : "light";
  if (document.documentElement.dataset.theme !== name) document.documentElement.dataset.theme = name;
}
light.addEventListener("change", theme);
theme();

// -- talking to the add-on. Relative addresses, because Home Assistant puts the page under a path of its own --------------
async function load() {
  const mine = epoch, turn = ++asked;
  try {
    const response = await fetch(`api/state?have=${encodeURIComponent(revision)}`, {signal: AbortSignal.timeout(10000)});
    if (!response.ok) throw new Error(response.status);
    const answer = await response.json();
    if (mine !== epoch || busy || turn < seen) return;        // asked before a command, or overtaken by a later answer: old news
    seen = turn;
    const first = lost || !view, old = clock;
    clock = answer.now - performance.now();
    lost = false;
    if (answer.view) { view = answer.view; revision = answer.revision; }
    for (const s of view?.shows || []) if (s.playing) waits.delete(s.id);
    settle(true);
    if (answer.view || first || Math.abs(clock - old) > 5000) render();
  } catch {
    if (!lost && turn > seen) { lost = true; render(); }
  }
}

// again: what to do with a yes, if the add-on wants one first.
// failed: gets the text of what went wrong, for a place of its own on the page.
// again: sends it once more, with the lights of the question that the user said yes to.
function post(path, data, done, atOnce, again, failed = toast) {
  epoch++;
  const weight = ["lamp/sender", "way"].includes(path) ? 0 : 1;      // these wait for a bridge for seconds: neither commands nor the page wait for them
  busy += weight;
  const ends = new AbortController();
  if (path === "shows/play") { ends.show = data.show; plays.add(ends); }
  if (path === "shows/stop") {
    for (const play of plays) play.abort();
    plays.clear();
    waits.clear();
  }
  if (path === "effects/start") starts.set(ends, withMembers(data.lamps));
  if (path === "effects/stop") {
    const these = new Set(withMembers(data.lamps));
    for (const [start, ids] of starts) if (ids.some(id => id && these.has(id))) { start.abort(); starts.delete(start); }
  }
  const mine = path === "shows/play" ? plays : path === "effects/start" ? starts : null;
  const key = JSON.stringify([path, data]), alike = again && (questions.get(key) || {left: 0, asked: false});
  if (again) { alike.left++; questions.set(key, alike); }
  const send = async () => {
    let good = null;                   // the answer, for those who wait for it
    const timer = setTimeout(() => ends.abort(), path.startsWith("rekey/") ? 20000 : path === "update/read" ? 300000 : 60000);       // those answer at once
    try {                              // a show that Stop has ended is not sent any more: its signal is spent
      const response = await fetch(`api/${path}`, {method: "POST", body: JSON.stringify(data),
        headers: {"Content-Type": "application/json", "X-Lamp-Page": "1"}, signal: ends.signal});
      const answer = await response.json().catch(() => ({}));
      if (answer.ask && again) {
        if (!alike.asked) confirmFirst(answer.ask.title, answer.ask.lines, answer.ask.yes, () => again(answer.ask.lights));     // once for a double tap
        alike.asked = true;
      }
      else if (!response.ok) failed(answer.error || "That did not work.");
      else {
        good = answer;
        if (done) toast(done(answer));
      }
    } catch {
      if (!mine || mine.has(ends)) failed("The app did not answer.");
    }
    clearTimeout(timer);
    mine?.delete(ends);
    if (again && !--alike.left) questions.delete(key);
    busy -= weight;
    epoch++;
    revision = "";
    return good;
  };
  const sent = atOnce ? send() : queue = queue.then(send);
  return sent.then(async good => {     // not part of the queue: the next command does not wait for the new state
    if (!busy) await load();           // else the last command asks for it
    return good;
  });
}

// Some steps take minutes. The add-on answers at once with the ID of the step, and says in its state how it ended.
const steps = new Map();      // ID -> what waits for the answer
let soon = 0;
function settle(news) {
  for (const [id, end] of steps) {
    const step = view?.steps?.find(s => s.id === id);
    if (step ? step.working : !news) continue;
    steps.delete(id);
    if (!step) toast("Interrupted. Check on the page how far it got.");
    else if (step.error) toast(step.error);
    end(step?.answer ?? null);
  }
  clearTimeout(soon);
  if (steps.size) soon = setTimeout(load, 700);
}
async function step(path, data) {
  const answer = await post(path, data, null, true);
  return answer?.step ? new Promise(end => { steps.set(answer.step, end); settle(false); }) : answer;
}
const lamps = (text, left) => answer => text(count(answer.done, "light")) + (answer.left ? ` ${left(count(answer.left, "light"))}` : "");
const act = {
  light: (ids, change) => post("light", {lamps: ids, change}, ids.length > 1 ? lamps(n => `Sent to ${n}.`, n => `Left out ${n} that cannot do this.`) : null),
  ask: ids => post("ask", {lamps: ids}, lamps(n => `Asking ${n}…`, n => `Left out ${n}: no number, or no bridge free.`)),
  identify: ids => post("identify", {lamps: ids}, lamps(n => `${n} will blink.`, n => `Left out ${n}: no number, or the bridge can't do it.`)),
  info: ids => post("info", {lamps: ids}, () => "Reading…"),
  stats: ids => post("stats", {lamps: ids}, () => "Reading…"),
  area: (ids, area) => post("area", {lamps: ids, area}, () => "Saved in Home Assistant."),
  effect: (ids, effect) => post("effects/start", {lamps: ids, effect}, lamps(n => `Effect sent to ${n}.`, n => `Left out ${n}.`)),
  effectEnd: ids => {
    toast("Stopping…");
    post("effects/stop", {lamps: ids}, answer => `Stop sent to ${count(answer.done, "light")}. ${answer.note}`.trim(), true);
  },
  play: show => {
    for (const other of waits.keys()) if (player(other) === player(show)) waits.delete(other);       // this one ends it
    const sent = post("shows/play", {show}, () => {
      const mine = {};
      waits.set(show, mine);
      setTimeout(async () => {
        const away = document.hidden;             // then the page does not know what happened
        if (waits.get(show) === mine && !away) await load();
        if (waits.get(show) !== mine) return;
        waits.delete(show);
        if (!away && !show.startsWith("script.")) toast("The bridge did not confirm the show.");      // a script may be over already
        render();
      }, START_MS);
      return "Sent.";
    });
    render();                 // it can be stopped from now on
    return sent;
  },
  pause: show => post("shows/pause", {show}, null, true),
  resume: show => post("shows/resume", {show}, null, true),
  stop: () => {
    toast("Stopping…");
    post("shows/stop", {}, answer => answer.text, true);     // never behind other requests
    render();
  },
  order: order => post("order", {order}),
  call: (path, data, atOnce, again) => post(path, data, null, atOnce, again),     // resolves to the answer, or to null after telling what went wrong
  step,                                           // the same for what may take minutes
  lamp: data => post("lamp", data, () => "Saved", false, confirm => act.lamp({...data, confirm})),
  bridge: data => post("bridge", data, () => "Saved"),
  same: (pairs, same, confirm) => post("same", {pairs, same, ...confirm && {confirm}}, () => same ? "Now listed as one lamp." : same === false ? "Now listed as separate lamps." : "Undone.",
    false, confirm => act.same(pairs, same, confirm)),
  sender: (lamp, bridge, failed) => post("lamp/sender", {lamp, bridge}, null, true, null, failed),
  automatic: (lamp, failed) => post("way", {lamp, way: null}, null, true, null, failed),
};

// -- drawing --------------------------------------------------------------------------------------------------------------
const NAV = [["#/lights", "bulb", "Lights"], ["#/groups", "group", "Groups"], ["#/effects", "effect", "Effects"], ["#/shows", "play", "Shows"], ["#/bridges", "bridge", "Bridges"]];
function route() {
  const [, name, id, from] = location.hash.split("/");
  let lamp = "";
  try { lamp = decodeURIComponent(id || ""); } catch { /* not an address of ours */ }
  if (view?.ready && !view.bridges.length && view.found.length && [undefined, "", "lights", "lamps", "groups", "effects", "shows"].includes(name)) {
    const [href, , title] = NAV.find(([to]) => to === `#/${name}`) || NAV[0];
    return [() => nothingAdded(title), "", href];
  }
  const bridge = name === "lamp" && from && view?.bridges?.some(b => encodeURIComponent(b.id) === from);      // came from a bridge's page
  const group = name === "lamp" && view?.lamps?.find(l => l.id === lamp && l.kind === "group");
  if (bridge) return [context => (group ? groupPage(context, group, `#/bridge/${from}`) : lampPage(context, lamp, `#/bridge/${from}`)), lamp, "#/bridges"];
  if (group) return [context => groupPage(context, group), lamp, "#/groups"];
  const parent = name === "lamp" && from && view?.lamps?.find(l => l.kind === "group" && encodeURIComponent(l.id) === from);
  if (parent) return [context => lampPage(context, lamp, `#/lamp/${from}`), lamp, "#/groups"];
  if (name === "groups") return [groupsPage, "", "#/groups"];
  if (name === "add-bridge") return [addBridgePage, "", "#/bridges"];
  if (name === "add-light") return [pairPage, "", "#/lights"];
  if (name === "pair") return [context => pairPage(context, "", "#/networks"), "", "#/bridges"];
  if (name === "export" || name === "start-over") return [exportPage, "", "#/bridges"];      // the second ones are old addresses
  if (name === "import" || name === "restore") return [importPage, "", "#/bridges"];
  if (name === "bridge") return [bridgePage, lamp, "#/bridges"];
  if (name === "update") return [updatePage, lamp, "#/bridges"];
  if (name === "effects") return [effectsPage, "", "#/effects"];
  return name === "lamp" ? [lampPage, lamp, "#/lights"] : name === "several" ? [severalPage, "", "#/lights"] : name === "same" ? [samePage, "", "#/lights"] : name === "shows" ? [showsPage, "", "#/shows"]
    : name === "order" ? [orderPage, "", "#/shows"] : name === "bridges" ? [bridgesPage, "", "#/bridges"] : name === "networks" ? [networksPage, "", "#/bridges"]
    : name === "network" ? [networkPage, lamp, "#/bridges"] : name === "rekey" ? [rekeyPage, lamp, "#/bridges"]
    : name === "map" ? [mapPage, "", "#/bridges"] : name === "support" ? [supportPage, "", "#/bridges"]
    : [lampsPage, "", "#/lights"];      // also an old #/lamps
}

function hold(on, redraw) {
  held = on;
  if (redraw) pressed = false;      // the slider knows that its touch is over
  if (!on && (wanted || redraw)) render();
}

// A button that is replaced while a finger is on it never gets its click. So nothing is redrawn until the click had its chance.
// The same while something scrolls: what is replaced under the finger no longer follows it, and has no momentum. A finger that scrolls says "pointercancel" though
// it is still down, and "touchend" when it is not.
const QUIET_MS = 200;                // no scrolling for so long: it has ended
const touching = new Set();
let release = 0, rolling = 0;
function press(ms) {          // how long at most, so that a lost "up" cannot stop the page
  pressed = true;
  clearTimeout(release);
  release = setTimeout(letGo, ms);
}
function letGo() {
  clearTimeout(release);
  touching.clear();
  pressed = false;
  if (wanted) render();
}
const put = new Map();        // where render() itself has scrolled to: that is no one's finger
addEventListener("scroll", e => {
  const node = e.target === document ? document.scrollingElement : e.target, [left, top] = put.get(node) || [];
  if (node.scrollLeft === left && node.scrollTop === top) return;
  if (touching.size) press(10000);
  clearTimeout(rolling);
  rolling = setTimeout(stopped, QUIET_MS, false);
}, {capture: true, passive: true});
function stopped(quietly) {
  clearTimeout(rolling);
  rolling = 0;
  if (wanted && !quietly) render();
}
const up = () => { if (pressed) press(300); };      // on a touch screen the click comes a little later
addEventListener("pointerdown", e => { touching.add(e.pointerId); press(10000); }, true);
const lifted = e => { touching.delete(e.pointerId); if (!touching.size) up(); };
addEventListener("pointerup", lifted, true);
addEventListener("pointercancel", e => { if (e.pointerType !== "touch") lifted(e); }, true);
for (const kind of ["touchend", "touchcancel"]) addEventListener(kind, e => { if (!e.touches.length) { touching.clear(); up(); } }, true);
addEventListener("keydown", () => stopped(true), true);
addEventListener("keydown", e => { if (e.key === " " && e.target.closest?.("button, input[type=checkbox]")) press(10000); }, true);
addEventListener("keyup", up, true);
addEventListener("blur", letGo);
// What was tapped last stays where it is, and not the block below it: what opens belongs to it. For as long as an answer usually takes.
const ANSWER_MS = 2000;
let used = null;
addEventListener("click", e => {      // here it is; what it does may redraw at once
  used = {k: e.target.closest?.("[data-k]")?.dataset.k, at: performance.now()};
  pressed = false;
  stopped(true);
  clearTimeout(release);
  release = setTimeout(letGo, 0);
}, true);

// The blocks of the page that are at the top of the window: the first of them that is still there stays where it is, whatever gets longer or shorter above it.
const nameOf = block => block.dataset.k || block.querySelector("h2")?.textContent || block.className;
const blocks = () => [...app.querySelectorAll("main > * > *")].filter(block => getComputedStyle(block).position !== "sticky").map(block => [nameOf(block), block.getBoundingClientRect()]);
function atTheTop() {
  const all = blocks(), from = app.querySelector(".tops")?.getBoundingClientRect().bottom || 0;
  return [...all.filter(([, r]) => r.top >= from && r.top < innerHeight / 2), ...all.filter(([, r]) => r.top < from && r.bottom > from)]
    .filter(([name]) => all.filter(([other]) => other === name).length === 1);
}
const control = k => k && app.querySelector(`[data-k="${CSS.escape(k)}"]`);
function stay(before, mine) {
  if (mine) {
    const top = control(used.k)?.getBoundingClientRect().top;
    if (top !== undefined && mine.bottom > 0 && mine.top < innerHeight && Math.abs(top - mine.top) >= 1) scrollBy(0, top - mine.top);
    return;
  }
  const now = blocks();
  for (const [name, {top}] of before) {
    const same = now.filter(([other]) => other === name);
    if (same.length !== 1) continue;
    const by = same[0][1].top - top;
    if (Math.abs(by) >= 1) scrollBy(0, by);
    return;
  }
}

function render() {
  if (held || pressed || rolling || document.querySelector("dialog[open]")) { wanted = true; return; }
  wanted = false;
  // Before the pages are drawn: the satellite map changes what is in it at once.
  const active = document.activeElement, focus = active?.dataset?.k;
  const caret = ["search", "text", "textarea", "password"].includes(active?.type) ? [active.selectionStart, active.selectionEnd] : null;
  // The positions, too: the satellite map leaves the old page while the new one is made, and the browser scrolls up by its height.
  const scrolled = [...app.querySelectorAll(".scroller")].map(n => [n.dataset.k, n.scrollLeft, n.scrollTop]), y = scrollY, before = y > 0 ? atTheTop() : [];
  const mine = used && performance.now() - used.at < ANSWER_MS ? control(used.k)?.getBoundingClientRect() || {} : null;
  const [page, id, tab] = route();
  const context = {view, now: clock + performance.now(), act, render, hold, starting: new Set([...[...plays].map(p => p.show), ...waits.keys()]), go: hash => { location.hash = hash; }};
  const parts = !view ? {top: topBar(lost ? "No connection" : "Loading"), body: h("p", {class: "empty"}, lost ? "The app does not answer. Trying again…" : "")}
    : !view.ready && page !== supportPage ? {top: topBar("Waiting for Home Assistant"), body: h("div", {class: "page"},
      h("p", {class: "empty"}, "Trying again…"), supportLink())}
    : page(context, id);
  document.getElementById("banner").replaceChildren(...[
    view?.preview && h("p", {class: "banner"}, "Preview. Nothing is sent."),
    lost && view && h("p", {class: "banner bad"}, "No connection. This may be out of date.")].filter(Boolean));

  const nav = h("nav", {class: wide() ? "tabs" : "nav", "aria-label": "Pages"}, NAV.map(([href, sign, text]) =>
    h("a", {href, k: href, "aria-current": tab === href ? "page" : null}, h("span", {class: "blob"}, icon(sign)), text)));
  app.replaceChildren(h("div", {class: "tops"}, wide() && nav, parts.top), h("main", {class: parts.wide ? "wide" : ""}, parts.body),
    h("div", {class: "bottom"}, parts.foot, parts.bar || (!wide() && nav)));
  put.clear();
  for (const [k, left, top] of scrolled) {
    const node = app.querySelector(`[data-k="${CSS.escape(k)}"]`);
    if (!node) continue;
    [node.scrollLeft, node.scrollTop] = [left, top];
    put.set(node, [node.scrollLeft, node.scrollTop]);
  }
  document.documentElement.style.setProperty("--bar-height", `${app.querySelector(".bottom").offsetHeight}px`);     // for the toast
  scrollTo(0, y);
  stay(before, mine);
  put.set(document.scrollingElement, [scrollX, scrollY]);
  if (focus) {
    const node = app.querySelector(`[data-k="${CSS.escape(focus)}"]`);
    node?.focus({preventScroll: true});
    if (caret && node) node.setSelectionRange(...caret);
  }
}

const places = {};
let here = location.hash;
addEventListener("hashchange", () => {
  places[here] = scrollY;
  here = location.hash;
  document.querySelector("dialog[open]")?.close();
  leaveOrder();
  forgetConfig();
  forgetKey();
  forgetRekey();
  forgetSupport();
  forgetMap();
  forgetUpdate(act);
  held = pressed = false;
  used = null;
  stopped(true);
  forgetColors();
  say("");
  render();
  scrollTo(0, /^#\/(lamp|bridge)\//.test(here) ? 0 : places[here] || 0);
  app.querySelector("h1")?.focus({preventScroll: true});
});
addEventListener("resize", () => render());
addEventListener("close", () => { if (wanted) render(); }, true);
addEventListener("keydown", e => {
  if (e.key === "Escape" && !document.querySelector("dialog[open]") && leaveMap()) render();
  if (e.key === "Escape" && list.picking && !document.querySelector("dialog[open]")) { list.picking = false; list.picked.clear(); render(); }
});
history.scrollRestoration = "manual";
setInterval(() => { if (!document.hidden) load(); }, POLL_MS);
setInterval(() => tickShows(clock + performance.now()), 1000);
setInterval(() => { if (view && !document.hidden) { theme(); render(); } }, 20000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { theme(); load(); } });
render();
load();
