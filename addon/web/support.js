// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The support bundle: choose a time, look at exactly what goes in, then download or copy it. What is in it is decided in lampui/support.py.
import {h, icon, toast} from "./util.js";
import {card, topBar} from "./parts.js";

const TIMES = [["900", "Last 15 minutes"], ["3600", "Last hour"], ["86400", "Last 24 hours"], ["", "From … to …"]];
const MAX_COPY = 100000;         // characters; more than that is no fun in a clipboard, least of all on a phone
const day = at => new Date(at).toLocaleString("en-US", {dateStyle: "medium", timeStyle: "short"});
const local = at => new Date(at - new Date(at).getTimezoneOffset() * 60000).toISOString().slice(0, 16);      // for the two time fields
const size = bytes => bytes < 1000 ? `${bytes} bytes` : bytes < 1e6 ? `${Math.round(bytes / 1000)} KB` : `${(bytes / 1e6).toFixed(1)} MB`;

// gone: the add-on does not have the file any more, only this page still shows it.
const fresh = () => ({time: "3600", from: "", to: "", names: false, busy: false, bundle: null, gone: false, refused: null, info: null, box: null, scroll: 0});
let now = fresh();
export function forgetSupport() { now = fresh(); }

export const supportLink = () => h("a", {class: "card go between", href: "#/support", k: "support"}, icon("ask"), h("div", null, h("h2", null, "Something not working?"),
  h("p", {class: "quiet"}, "Make a support bundle")), icon("right"));

const NO_FILE = "File gone. Make it again.";
const forget = () => { now.bundle = now.box = now.refused = null; };         // what was shown is not what would come out now
const choice = c => [c.names, c.time, c.from, c.to].join("\n");

async function make(ctx) {
  if (now.busy) return;
  let from = null, to = null;
  if (!now.time) {
    [from, to] = [now.from, now.to].map(text => new Date(text).getTime());
    if (!(from <= to)) { toast("Start must be before end."); return; }
    to += 59999;                   // the field has no seconds: that minute is a part of it
  }
  const mine = now, asked = choice(mine);
  mine.busy = true;
  toast("Collecting…");
  ctx.hold(false, true);
  const answer = await ctx.act.call("support/bundle", {last: Number(mine.time) || null, from, to, names: mine.names}, true);      // lamps do not wait for it
  mine.busy = false;
  const fits = answer && asked === choice(mine);
  if (fits && answer.refused) {
    mine.bundle = mine.box = null;
    mine.refused = answer.refused;
  } else if (fits) {
    mine.refused = null;
    mine.bundle = answer;
    mine.gone = false;
    mine.scroll = 0;
    mine.box = h("textarea", {class: "code bundle", readonly: true, rows: 18, spellcheck: "false", wrap: "off", k: "bundle", "aria-label": "The support bundle", value: answer.text,
      onscroll: e => { if (e.target.isConnected) mine.scroll = e.target.scrollTop; }});
  }
  ctx.render();
  if (fits && now === mine) {
    toast(mine.refused ? "No file was made." : "Ready. Read before posting.");
    const heading = document.querySelector("[data-k=ready]");       // on a phone it is below the edge
    heading?.focus({preventScroll: true});
    heading?.scrollIntoView();
  }
}

// A download that fails tells nobody. So ask first whether the file is still there, then press the link again.
async function download(e, ctx) {
  if (e.isTrusted === false) return;
  e.preventDefault();
  const link = e.currentTarget, mine = now, answer = await ctx.act.call("support/there", {ticket: mine.bundle.ticket}, true);
  if (!answer || now !== mine) return;           // it has said what is wrong
  if (answer.there) link.click();
  else {
    mine.gone = true;
    toast(NO_FILE);
    ctx.render();
    document.querySelector("[data-k=again]")?.focus();
  }
}

async function copy() {
  const {box, bundle} = now;
  let copied = false;
  box.select();
  try { await navigator.clipboard.writeText(bundle.text); copied = true; } catch { copied = document.execCommand("copy"); }
  if (copied) box.setSelectionRange(0, 0);
  toast(copied ? "Copied." : "Copy it yourself: the text is selected.");
}

function result(ctx) {
  const {bundle, box, scroll} = now, long = bundle.text.length > MAX_COPY;
  requestAnimationFrame(() => { box.scrollTop = scroll; });
  return card({class: "card", k: "result"}, h("h2", {k: "ready", tabindex: -1}, "Read before posting"),
    h("p", {class: "quiet"}, `${bundle.name}, ${size(bundle.bytes)}, times in UTC`),
    bundle.notes.map(n => h("p", {class: "caution between"}, icon("warn"), n.replace(/\d{4}-\d\d-\d\d \d\d:\d\d:\d\d/g, t => day(`${t.replace(" ", "T")}Z`)))),
    bundle.cut > 0 && h("p", {class: "caution between"}, icon("warn"), `Too large: the oldest ${bundle.cut.toLocaleString("en-US")} events are left out.`),
    box,
    now.gone ? [h("p", {class: "caution between"}, icon("warn"), NO_FILE),
      h("button", {type: "button", class: "primary", k: "again", disabled: now.busy, onclick: () => make(ctx)}, now.busy ? "Collecting…" : "Make it again")]
      : h("a", {class: "primary", href: `api/support/file/${bundle.ticket}`, download: bundle.name, k: "download", onclick: e => download(e, ctx)}, icon("down"), "Download"),
    h("button", {type: "button", class: "outlined copy", k: "copy", disabled: long, onclick: copy}, "Copy"),
    long && h("p", {class: "quiet between"}, "Too long to copy"),
    h("p", {class: "quiet between"}, `Download does nothing? ${long ? "Open" : "Use Copy, or open"} this page in a browser.`));
}

export function supportPage(ctx) {
  const {render, hold, act} = ctx, mine = now;
  if (!mine.info) {
    mine.info = {};
    act.call("support/info", {}, true).then(answer => { if (answer) { mine.info = answer; render(); } });
  }
  const moment = (name, label) => h("label", {class: "field"}, label, h("input", {type: "datetime-local", k: name, value: now[name],
    onfocus: () => hold(true), onblur: () => hold(false), oninput: e => { now[name] = e.target.value; forget(); }}));      // held: a redraw would close its calendar
  const pick = value => {
    now.time = value;
    if (!value && !now.from) { now.from = local(ctx.now - 3600000); now.to = local(ctx.now); }
    forget();
    hold(false, true);
  };
  return {top: topBar("Support bundle", {back: "#/bridges"}), body: h("div", {class: "page"},
    card(null, h("h2", null, "Which time?"),
      h("div", {class: "times", role: "group", "aria-label": "Which time?"}, TIMES.map(([value, text]) =>
        h("button", {type: "button", class: "chip", k: `t-${value}`, "aria-pressed": String(now.time === value), onclick: () => pick(value)}, text))),
      !now.time && h("div", {class: "from-to"}, moment("from", "From"), moment("to", "To")),
      h("p", {class: "quiet between"}, [mine.info.since ? `Recorded since ${day(mine.info.since)}.` : `The last ${mine.info.days || 3} days at most.`,
        mine.info.saved === false && "A restart clears it."].filter(Boolean).join(" ")),
      h("label", {class: "tick between"}, h("input", {type: "checkbox", k: "names", checked: now.names, onchange: e => { now.names = e.target.checked; forget(); render(); }}),
        h("span", null, "Include names")),
      h("p", {class: "quiet between"}, `Left out: keys, passwords, addresses, ${now.names ? "rooms" : "names"}. Shows when lamps were switched.`),
      h("button", {type: "button", class: now.bundle ? "outlined copy" : "primary", k: "make", disabled: now.busy, onclick: () => make(ctx)}, now.busy ? "Collecting…" : now.bundle ? "Show it again" : "Show the bundle")),
    now.refused && card({class: "card", k: "result"}, h("h2", {k: "ready", tabindex: -1}, "No file was made"), h("p", {class: "caution between"}, icon("warn"), now.refused)),
    now.bundle && result(ctx))};
}
