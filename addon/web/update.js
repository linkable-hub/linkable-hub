// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// New firmware for a bridge: with ESPHome Device Builder, or from a file. The add-on does the work, so this page can be closed meanwhile.
import {confirmFirst, h, icon, toast} from "./util.js";
import {card, fact, rows, topBar} from "./parts.js";

const MAX = 8 * 1024 * 1024;         // as image.MAX_BYTES
const empty = () => ({busy: null, file: null, address: null, secret: ""});
let form = empty(), ticket = null, watched = null;       // watched: the install that this page has seen running

// The add-on drops the file by itself too, after a while.
export function forgetUpdate(act) {
  if (ticket) act.call("update/forget", {}, true);
  form = empty();
  ticket = watched = null;
}

export const updateHref = b => `#/update/${encodeURIComponent(b.id)}`;
export const updateLink = b => !b.bluetooth && h("a", {class: "plain", href: updateHref(b), k: `update-${b.id}`}, "Install firmware");

const STATE = {connecting: "Looking for the bridge…", sending: "Sending the firmware…", restarting: "Waiting for the bridge to start again…"};
export const progressText = job => job.state === "sending" ? `Installing firmware, ${job.percent}%` : "Installing firmware";

const versions = f => [f.version ? `LinkaBLE ${f.version}` : "LinkaBLE version not known", f.esphome && `ESPHome ${f.esphome}`].filter(Boolean).join(", ");

function ended(job, b) {
  const v = job.file.version ? ` ${job.file.version}` : "", says = b.firmware?.version;
  return {
    installed: ["check", "Installed", `${job.name} is back with the new firmware${v}.`],
    other: ["warn", "Not installed", `${job.name} is back, but not with the firmware from the file. Most likely it went back to the one it had, because the new one did not start properly. Its log in ESPHome can tell why.`],
    unsure: ["ask", "The bridge is back", `The file arrived, and ${job.name} is online. But the add-on can't tell whether it runs the firmware from the file: ${says ? `it says ${says}${says === job.before ? ", as before" : ""}` : "it does not say its version"}.`],
    lost: ["warn", "The bridge did not come back", `The file arrived, but ${job.name} is not in Home Assistant again after 5 minutes. Unplug it, wait 10 seconds and plug it in. If it stays away, install its firmware with a USB cable. This page tells if it comes back.`],
    failed: ["warn", "Not installed", job.text],
  }[job.state];
}

function progress(job, b, {act}) {
  if (job.active) return card({class: "card measuring", k: "install"}, h("h2", null, STATE[job.state]), h("p", {class: "quiet"}, versions(job.file)),
    h("progress", {max: 100, value: job.state === "restarting" ? null : job.percent, "aria-label": "How far the firmware is"}),
    h("p", {class: "between"}, job.state === "restarting" ? "This takes about a minute." : `${job.percent}%`),
    h("p", {class: "quiet between"}, "Leave the bridge plugged in. You can close this page."));
  const [sign, title, text] = ended(job, b);
  return card({class: "card note", k: "install", role: "alert"}, icon(sign), h("div", null, h("h2", null, title), h("p", null, text),
    h("button", {type: "button", class: "plain", k: "install-done", onclick: () => act.call("update/done", {}, true)}, "OK")));
}

function builderCard(b, link, newest) {
  const beta = newest.includes("-"), want = beta ? "beta" : `v${newest}`;
  return card(null, h("h2", null, "With ESPHome Device Builder"), h("p", null, "The usual way, if the bridge's configuration is there."),
    h("ol", {class: "points between"},
      h("li", null, `Open the configuration of ${b.name}.`),
      h("li", null, `Find linkable-hub in it. The version after @ or ref: has to be ${want}, in every place.`),
      beta && h("li", null, "With beta, put refresh: 0s below it. Otherwise ESPHome may build from a copy that is up to a day old."),
      !b.firmware?.version && h("li", null, "If you don't use our packages: add linkable_firmware to the components: below the source, and linkable_firmware: as a line of its own. Without it, the bridge does not say its version."),
      h("li", null, "Save, then Install, Wirelessly.")),
    link ? h("a", {class: "outlined between", href: link, target: "_top", k: "builder"}, "Open ESPHome Device Builder")
      : h("p", {class: "quiet between"}, "Home Assistant knows of no Device Builder with this bridge's configuration. It may be on another computer."));
}

const base64 = file => new Promise((done, failed) => {
  const reader = new FileReader();
  reader.onload = () => done(String(reader.result).split(",")[1] || "");
  reader.onerror = failed;
  reader.readAsDataURL(file);
});

function fileCard(b, at, {act, render}) {
  const mine = form, {file} = mine, title = h("h2", null, "From a file");
  const during = async (what, work) => {
    mine.busy = what;
    render();
    try { return await work(); } finally { mine.busy = null; render(); }
  };
  const choose = e => {
    const [chosen] = e.target.files;
    if (!chosen) return;
    if (chosen.size > MAX) { toast("This file is too large for a bridge. At most 8 MB."); e.target.value = ""; return; }
    during("read", async () => {
      const text = await base64(chosen).catch(() => null);
      if (text === null) { toast("The browser could not read this file."); return; }
      const found = await act.call("update/read", {bridge: b.id, file: text}, true);
      if (found && mine !== form) act.call("update/forget", {}, true);       // the user has left meanwhile
      else if (found) { mine.file = found; ticket = found.ticket; }
    });
  };
  const pick = (text, main) => h("label", {class: `${main ? "primary" : "outlined between"} file`}, text, h("input", {type: "file", accept: ".bin", k: "firmware", "aria-label": text, disabled: mine.busy || at.problem, onchange: choose}));
  if (!file) return card(null, title, h("p", null, "For firmware that you built yourself. In ESPHome, download the OTA file (firmware.ota.bin), not the factory file."),
    at.problem && h("p", {class: "caution between", role: "alert"}, icon("warn"), h("span", null, at.problem)),
    pick(mine.busy ? "Reading…" : "Choose the file", true));
  const install = (sure, address) => confirmFirst(`Install on ${b.name}?`, [
    sure && `The bridge was found at ${address}.`,
    file.older && `This is an older version than the one that runs now (${b.firmware.version}).`,
    !sure && "The device at this address did not say its name. Go on only if you are sure that it is this bridge.",
    "For about a minute, the lamps of this bridge can't be controlled.",
    "The firmware that runs now is not saved here. To go back, you need its file or its configuration.",
    "If the new firmware crashes in its first minute, most ESP32 bridges go back to the old one by themselves. If it only can't join your Wi-Fi, they don't: then you need a USB cable."].filter(Boolean),
  "Install", () => during("start", async () => {
    const begun = await act.call("update/start", {ticket: file.ticket, secret: mine.secret.trim() || null}, true);
    if (begun && mine === form) { ticket = null; form = empty(); scrollTo(0, 0); }
  }));
  const next = async () => {
    const address = mine.address ?? at.address;
    const found = await during("check", () => act.call("update/check", {ticket: file.ticket, address}, true));
    if (found && mine === form) install(found.sure, address.trim());
  };
  return card(null, title,
    h("p", {k: "file"}, `File: ${file.node}, ${versions(file)}`),
    h("div", {class: "facts"}, fact("Chip", "", file.chip), file.older && fact("", "fair", "Older than now"), file.same && fact("", "", "Same version as now")),
    !file.version && h("p", {class: "caution between"}, icon("warn"), h("span", null, "The file does not say a LinkaBLE version. It may be firmware without LinkaBLE.")),
    h("label", {class: "field"}, "Address of the bridge", h("input", {type: "text", k: "address", autocomplete: "off", autocapitalize: "none", spellcheck: "false", maxlength: 260,
      value: mine.address ?? at.address, oninput: e => { mine.address = e.target.value; }})),
    h("label", {class: "field"}, "Encryption key or OTA password", h("input", {type: "password", k: "secret", autocomplete: "off", maxlength: 128, value: mine.secret, oninput: e => { mine.secret = e.target.value; }})),
    h("p", {class: "quiet between"}, "From the bridge's configuration: key under api: encryption:, or password under ota:. Leave it empty if there is neither. Without the key, the file goes through your network unencrypted, with your Wi-Fi password and lamp keys in it."),
    h("button", {type: "button", class: "primary", k: "next", disabled: mine.busy || at.problem, onclick: next}, mine.busy === "check" ? "Looking for the bridge…" : mine.busy === "start" ? "Starting…" : "Continue"),
    at.problem && h("p", {class: "caution between", role: "alert"}, icon("warn"), h("span", null, at.problem)),
    pick("Choose another file"));
}

export function updatePage(ctx, id) {
  const {view} = ctx, b = view.bridges.find(x => x.id === id && !x.bluetooth), at = view.installs?.[id], job = view.install;
  const top = topBar(b ? b.name : "Install firmware", {back: "#/bridges"});
  if (!b || !at) return {top, body: h("div", {class: "page"}, h("p", {class: "empty"}, "This bridge is not there any more."))};
  const mine = job?.bridge === id ? job : null, newest = b.firmware?.newest || view.version;
  const gone = watched && watched !== job?.id;
  if (job) watched = mine?.active ? job.id : null;
  if (mine?.active && form.file) { ticket = null; form = empty(); }        // it has begun, even if the answer to the start was lost
  return {top, body: h("div", {class: "page update"},
    mine && progress(mine, b, ctx),
    gone && !job && card({class: "card note", role: "alert"}, icon("warn"), h("div", null, h("h2", null, "The add-on was restarted"),
      h("p", null, "It does not know how the install ended. If the file had not arrived completely, the bridge still has its old firmware. Look at the version below, then try again if needed."))),
    !mine?.active && [
      card({class: "card bridge"}, h("h2", null, "Firmware"), rows([["Runs now", b.firmware?.version], ["Newest", newest], ["ESPHome version", b.esphome]])),
      builderCard(b, at.builder, newest), fileCard(b, at, ctx)])};
}
