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

const STATE = {connecting: "Looking for the bridge…", sending: "Sending the firmware…", restarting: "Waiting for the bridge to restart…"};
export const progressText = job => job.state === "sending" ? `Installing firmware, ${job.percent}%` : "Installing firmware";

const versions = f => [f.version ? `LinkaBLE ${f.version}` : "version not known", f.esphome && `ESPHome ${f.esphome}`].filter(Boolean).join(", ");

function ended(job, b) {
  const v = job.file.version ? ` ${job.file.version}` : "", says = b.firmware?.version;
  return {
    installed: ["check", "Installed", `${job.name} runs the new firmware${v}.`],
    other: ["warn", "Not installed", `${job.name} probably went back to its old firmware.`],
    unsure: ["ask", "The bridge is back", `Maybe with the new firmware: ${says ? `it says ${says}${says === job.before ? ", as before" : ""}` : "no version reported"}.`],
    lost: ["warn", "The bridge did not come back", `Unplug ${job.name} for 10 seconds. Still gone? Use a USB cable.`],
    failed: ["warn", "Not installed", job.text],
  }[job.state];
}

function progress(job, b, {act}) {
  if (job.active) return card({class: "card measuring", k: "install"}, h("h2", null, STATE[job.state]), h("p", {class: "quiet"}, versions(job.file)),
    h("progress", {max: 100, value: job.state === "restarting" ? null : job.percent, "aria-label": "Firmware progress"}),
    h("p", {class: "between"}, job.state === "restarting" ? "About a minute." : `${job.percent}%`),
    h("p", {class: "quiet between"}, "Keep it plugged in."));
  const [sign, title, text] = ended(job, b);
  return card({class: "card note", k: "install", role: "alert"}, icon(sign), h("div", null, h("h2", null, title), h("p", null, text),
    h("button", {type: "button", class: "plain", k: "install-done", onclick: () => act.call("update/done", {}, true)}, "OK")));
}

function builderCard(b, link, newest) {
  const beta = newest.includes("-"), want = beta ? "beta" : `v${newest}`;
  return card(null, h("h2", null, "With ESPHome Device Builder"),
    h("ol", {class: "points between"},
      h("li", null, `Open the configuration of ${b.name}.`),
      h("li", null, `Set linkable-hub to ${want} in every place (after @ or ref:).`),
      beta && h("li", null, "Put refresh: 0s below it."),
      !b.firmware?.version && h("li", null, "Not using our packages? Add linkable_firmware, too."),
      h("li", null, "Save. Tap Install, then Wirelessly.")),
    link ? h("a", {class: "outlined between", href: link, target: "_top", k: "builder"}, "Open ESPHome Device Builder")
      : h("p", {class: "quiet between"}, "Device Builder not found in Home Assistant."));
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
    if (chosen.size > MAX) { toast("Too large. At most 8 MB."); e.target.value = ""; return; }
    during("read", async () => {
      const text = await base64(chosen).catch(() => null);
      if (text === null) { toast("This file can't be read."); return; }
      const found = await act.call("update/read", {bridge: b.id, file: text}, true);
      if (found && mine !== form) act.call("update/forget", {}, true);       // the user has left meanwhile
      else if (found) { mine.file = found; ticket = found.ticket; }
    });
  };
  const pick = (text, main) => h("label", {class: `${main ? "primary" : "outlined between"} file`}, text, h("input", {type: "file", accept: ".bin", k: "firmware", "aria-label": text, disabled: mine.busy || at.problem, onchange: choose}));
  if (!file) return card(null, title, h("p", null, "Choose firmware.ota.bin from ESPHome."),
    at.problem && h("p", {class: "caution between", role: "alert"}, icon("warn"), h("span", null, at.problem)),
    pick(mine.busy ? "Reading…" : "Choose file", true));
  const install = (sure, address) => confirmFirst(`Install on ${b.name}?`, [
    !sure && `${address} did not say its name. Is it this bridge?`,
    file.older && `Older than the version that runs now (${b.firmware.version}).`,
    "Its lamps don't react for about a minute.",
    "The old firmware is not saved.",
    "If it loses Wi-Fi, you need a USB cable."].filter(Boolean),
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
    h("div", {class: "facts"}, fact("Chip", "", file.chip), file.older && fact("", "fair", "Older than the one that runs now"), file.same && fact("", "", "Same version as now")),
    !file.version && h("p", {class: "caution between"}, icon("warn"), h("span", null, "No LinkaBLE version in this file")),
    h("label", {class: "field"}, "Address of the bridge", h("input", {type: "text", k: "address", autocomplete: "off", autocapitalize: "none", spellcheck: "false", maxlength: 260,
      value: mine.address ?? at.address, oninput: e => { mine.address = e.target.value; }})),
    h("label", {class: "field"}, "Encryption key or OTA password, if any", h("input", {type: "password", k: "secret", autocomplete: "off", maxlength: 128, value: mine.secret, oninput: e => { mine.secret = e.target.value; }})),
    h("p", {class: "quiet between"}, "Without an encryption key, your Wi-Fi password and lamp keys are sent unencrypted."),
    h("button", {type: "button", class: "primary", k: "next", disabled: mine.busy || at.problem, onclick: next}, mine.busy === "check" ? "Looking for the bridge…" : mine.busy === "start" ? "Starting…" : "Continue"),
    at.problem && h("p", {class: "caution between", role: "alert"}, icon("warn"), h("span", null, at.problem)),
    pick("Choose another file"));
}

export function updatePage(ctx, id) {
  const {view} = ctx, b = view.bridges.find(x => x.id === id && !x.bluetooth), at = view.installs?.[id], job = view.install;
  const top = topBar(b ? b.name : "Install firmware", {back: "#/bridges"});
  if (!b || !at) return {top, body: h("div", {class: "page"}, h("p", {class: "empty"}, "This bridge is gone"))};
  const mine = job?.bridge === id ? job : null, newest = b.firmware?.newest || view.version;
  const gone = watched && watched !== job?.id;
  if (job) watched = mine?.active ? job.id : null;
  if (mine?.active && form.file) { ticket = null; form = empty(); }        // it has begun, even if the answer to the start was lost
  return {top, body: h("div", {class: "page update"},
    mine && progress(mine, b, ctx),
    gone && !job && card({class: "card note", role: "alert"}, icon("warn"), h("div", null, h("h2", null, "The app was restarted"),
      h("p", null, "Check the version below."))),
    !mine?.active && [
      card({class: "card bridge"}, h("h2", null, "Firmware"), rows([["Runs now", b.firmware?.version], ["Newest", newest], ["ESPHome version", b.esphome]])),
      builderCard(b, at.builder, newest), fileCard(b, at, ctx)])};
}
