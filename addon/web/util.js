// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Small helpers. Text always goes in as text nodes, never as HTML: lamp names come from outside.

export function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name === "style") for (const [k, v] of Object.entries(value)) node.style.setProperty(k, v);
    else if (name === "k") node.dataset.k = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "value") node.value = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...kids.flat(9).filter(x => x !== undefined && x !== null && x !== false && x !== ""));
  return node;
}

const ICONS = {
  bulb: "M9 18h6M10 21h4M8.5 15a6 6 0 1 1 7 0v3h-7z",
  play: "M7 4.5v15l12-7.5z",
  bridge: "M12 13v8M8.5 9.5a5 5 0 0 1 7 0M5.5 6.5a9.2 9.2 0 0 1 13 0M12 13h.01",
  search: "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM15.5 15.5 20 20",
  select: "M11 6h9M11 12h9M11 18h9M3.5 6l1.5 1.5L8 4.5M3.5 12l1.5 1.5 3-3M3.5 18l1.5 1.5 3-3",
  roomy: "M4 4h16v16H4zM4 14h16",
  normal: "M4 5h16v5H4zM4 14h16v5H4z",
  compact: "M4 6h16M4 12h16M4 18h16",
  table: "M4 5h16v14H4zM4 10h16M4 14.500h16M10 5v14",
  effect: "M11 4l1.700 4.800L17.500 10.500l-4.800 1.700L11 17l-1.700-4.800L4.500 10.500l4.800-1.700zM18 15v5M15.500 17.500h5",
  area: "M4 11l8-7 8 7v9h-5v-5H9v5H4z",
  back: "M20 12H4M11 5l-7 7 7 7",
  close: "M6 6l12 12M18 6 6 18",
  down: "M6 9l6 6 6-6",
  up: "M6 15l6-6 6 6",
  right: "M9 6l6 6-6 6",
  power: "M12 3v9M6.5 7a8 8 0 1 0 11 0",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.4 1.4M17.6 17.6 19 19M19 5l-1.4 1.4M6.4 17.6 5 19",
  drop: "M12 3s6 6.3 6 11a6 6 0 0 1-12 0c0-4.700 6-11 6-11z",
  white: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 3v18M12 8h8M12 12h9M12 16h8",
  refresh: "M20 5v5h-5M19.500 10A8 8 0 1 0 20 13.500",
  eye: "M2 12s3.600-6.500 10-6.500S22 12 22 12s-3.600 6.500-10 6.500S2 12 2 12zM12 9.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5z",
  check: "M5 12.500l4.500 4.500L19 7.500",
  sent: "M12 20V5M6 11l6-6 6 6",
  warn: "M12 4 2.500 20h19zM12 10v5M12 17.500h.01",
  ask: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9.500 9.500a2.500 2.500 0 1 1 3.500 2.300c-.700.300-1 .800-1 1.700M12 16.500h.01",
  drag: "M5 9h14M5 15h14",
  group: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  stop: "M6 6h12v12H6z",
  pause: "M7 5h3.500v14H7zM13.500 5H17v14h-3.500z",
  edit: "M4 20l1-4L16 5l3 3L8 19z",
  map: "M12 3a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5zM5 16a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5zM19 16a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5zM10.900 7.700 6.200 16.300M13.100 7.700l4.700 8.600",
  pin: "M9 3h6M10 3v6l-3 4h10l-3-4V3M12 13v8",
  key: "M8 11a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM11 12.500 20 3.500M16 7.500l3 3",
  add: "M12 5v14M5 12h14",
  less: "M5 12h14",
  remove: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5",
  whole: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  save: "M12 4v11M7 10.500l5 5 5-5M4 20h16",
};
export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

// The same as h() for drawings.
export function draw(tag, props, ...kids) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name === "k") node.dataset.k = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value);
  }
  node.append(...kids.flat(9).filter(x => x !== undefined && x !== null && x !== false && x !== ""));
  return node;
}

export const iconButton = (name, label, onclick, props) =>
  h("button", {class: "icon-button", type: "button", "aria-label": label, title: label, k: `i-${label}`, onclick, ...props}, icon(name));

// What the page remembers on this device. A browser may forbid it; then it just forgets.
export function remember(name, value) {
  try { localStorage.setItem(`lampui-${name}`, value); } catch { /* not allowed here */ }
}
export function remembered(name) {
  try { return localStorage.getItem(`lampui-${name}`); } catch { return null; }
}

// Read out by a screen reader, once: this place stays while the page is drawn anew around it.
const said = h("div", {class: "hidden", role: "alert", id: "said"});
document.body.append(said);
export function say(text) {
  if (said.textContent !== text) said.textContent = text;
}

let toastTimer;
export function toast(text) {
  const node = document.getElementById("toast");
  node.textContent = text;
  node.className = "shown";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.className = ""; }, Math.max(5000, 60 * text.length));      // time to read it
}

// Takes it away before its time, unless there is another one by now.
export function untoast(text) {
  const node = document.getElementById("toast");
  if (node.textContent === text) node.textContent = node.className = "";
}

export function dialog(title, ...body) {
  const node = h("dialog", {"aria-labelledby": "dialog-title"}, h("h2", {id: "dialog-title"}, title), body);
  node.addEventListener("close", () => node.remove());
  node.addEventListener("click", e => { if (e.target === node) node.close(); });
  document.body.append(node);
  node.showModal();
  return node;
}

// A list to pick one from. options: [value, text, small text?]. more: a line above it.
export function choose(title, options, current, done, more) {
  const node = dialog(title, more && h("p", null, more),
    h("div", {class: "options", role: "group", "aria-labelledby": "dialog-title"}, options.map(([value, text, small]) =>
      h("button", {type: "button", class: "option", "aria-pressed": String(value === current), autofocus: value === current,
        onclick: () => { node.close(); done(value); }},
      h("span", {class: "radio"}), h("span", null, text, small && h("small", null, small))))),
    h("div", {class: "dialog-end"}, h("button", {type: "button", class: "plain", onclick: () => node.close()}, "Cancel")));
  return node;
}

export function askNumber(title, text, current, done) {
  const input = h("input", {type: "number", min: 1, max: 255, step: 1, inputmode: "numeric", "aria-label": title, autofocus: true,
    value: current ?? ""});
  const save = () => {
    if (!input.reportValidity()) return;
    node.close();
    done(input.value === "" ? null : Number(input.value));
  };
  input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); save(); } });
  const node = dialog(title, h("p", null, text), input, h("div", {class: "dialog-end"},
    h("button", {type: "button", class: "plain", onclick: () => node.close()}, "Cancel"),
    h("button", {type: "button", class: "plain", onclick: save}, "Save")));
}

// An empty answer means the name in the field's background.
export function askText(title, current, original, done) {
  const input = h("input", {type: "text", maxlength: 64, autocomplete: "off", "aria-label": title, autofocus: true, value: current, placeholder: original});
  const save = () => {
    node.close();
    if (input.value.trim() !== current) done(input.value.trim());
  };
  input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); save(); } });
  const node = dialog(title, input, h("div", {class: "dialog-end"},
    h("button", {type: "button", class: "plain", onclick: () => node.close()}, "Cancel"),
    h("button", {type: "button", class: "plain", onclick: save}, "Save")));
}

// One question with its reasons. lines: what to know before saying yes.
// It takes no answer at first: the second click of a double click, or a held Enter key, must not say yes to something nobody has read.
// That time begins when the dialog has been drawn. What counts is when the finger or key came, not when a busy page gets to it.
// again: a second question right after the first one. Its yes is on the other side, not where the finger still is.
const TOO_SOON_MS = 600;
// more: what the user can choose below the lines. Returns the button that says yes.
export function confirmFirst(title, lines, yes, done, again, more) {
  let from = Infinity;                 // answers count from this time on
  const early = e => e.timeStamp < from;
  const confirm = h("button", {type: "button", class: "plain", "aria-disabled": "true", onclick: () => { node.close(); done(); }}, yes);
  const cancel = h("button", {type: "button", class: "plain", autofocus: true, onclick: () => node.close()}, "Cancel");
  const node = dialog(title, h("ul", {class: "points"}, lines.map(l => h("li", null, l))), more,
    h("div", {class: again ? "dialog-end apart" : "dialog-end"}, again ? [confirm, cancel] : [cancel, confirm]));
  node.addEventListener("click", e => { if (early(e)) e.stopImmediatePropagation(); }, true);
  node.addEventListener("keydown", e => { if ((e.key === "Enter" && e.repeat) || (["Enter", " "].includes(e.key) && early(e))) e.preventDefault(); });
  requestAnimationFrame(() => setTimeout(() => {
    from = performance.now() + TOO_SOON_MS;
    setTimeout(() => confirm.removeAttribute("aria-disabled"), TOO_SOON_MS);
  }));
  return confirm;
}

// What was typed as a lamp number, or null. Only plain digits: "1e1" and "0x7" are numbers to JavaScript.
export function lampNumber(text) {
  const number = /^[0-9]{1,3}$/.test(text) ? Number(text) : 0;
  return number >= 1 && number <= 255 ? number : null;
}

// A browser allows this only on a secure page; the old way needs the text in a field. Says whether it worked.
export async function copyText(text, field) {
  const box = field || document.body.appendChild(h("textarea", {class: "hidden", readonly: true, "aria-hidden": "true", value: text}));
  let copied = false;
  try { await navigator.clipboard.writeText(text); copied = true; } catch { box.select(); copied = document.execCommand("copy"); }
  if (!field) box.remove();
  return copied;
}

// Text to copy. Where the browser does not let a page copy, the text is at least selected. first: {title, text, note} of a shorter text above it, with its own button.
export function showText(title, lines, text, first) {
  const box = (label, rows, value) => h("textarea", {class: "code", readonly: true, rows, spellcheck: "false", wrap: "off", "aria-label": label, value});
  const main = box(title, first ? 8 : 12, text), top = first && box(first.title, 1, first.text.trim());
  const copy = async (field, value, close) => {
    const copied = await copyText(value, field);
    if (close) node.close();
    toast(copied ? "Copied." : "Not copied. Select the text yourself.");
  };
  const node = dialog(title, lines.map(l => h("p", null, l)),
    first && [h("div", {class: "secret"}, h("div", null, h("h3", null, first.title)), h("button", {type: "button", class: "plain", "aria-label": `Copy the line for ${first.title}`, onclick: () => copy(top, first.text)}, "Copy")), top,
      first.note && h("p", {class: "caution"}, icon("warn"), first.note), h("h3", null, "Bridge configuration")], main, h("div", {class: "dialog-end"},
      h("button", {type: "button", class: "plain", onclick: () => node.close()}, "Close"),
      h("button", {type: "button", class: "plain", onclick: () => copy(main, text, !first)}, "Copy")));
  main.setSelectionRange(0, 0);
  main.scrollTop = 0;
}

export const natural = new Intl.Collator("en", {numeric: true, sensitivity: "base"}).compare;

export function rgbOf(hue, strength) {
  const f = n => { const x = (n + hue / 60) % 6; return Math.round(255 * (1 - strength * Math.max(0, Math.min(x, 4 - x, 1)))); };
  return [f(5), f(3), f(1)];
}
export function hueOf([r, g, b]) {
  const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
  if (!d) return [0, 0];
  const x = max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [Math.round(x * 60), d / max];
}
