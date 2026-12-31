// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The bridges that wait to be added, a full backup, starting over with an empty page, and what comes back from the backup.
// The backup holds the keys: it goes from the answer straight into the download, and the page does not keep it.
import {h, confirmFirst, icon, toast} from "./util.js";
import {count} from "./text.js";
import {card, topBar} from "./parts.js";
import {saveFile} from "./export.js";

const MIN = 10, MAX = 200, MAX_TEXT = 16 * 1024 * 1024;
const fresh = () => ({protect: false, password: "", again: "", busy: false, mark: null, have: false, keep: true});
const unread = () => ({text: "", password: "", locked: false, busy: false, found: null});
let form = fresh(), file = unread();
export function forgetStartOver() { form = fresh(); file = unread(); }

const leftOut = n => `Left out ${count(n, "number")} that another light of the bridge has now.`;

// -- the bridges page ------------------------------------------------------------------------------------------------------
export function foundBridges({view, act}) {
  if (!view.found.length) return null;
  const add = some => act.call("bridges/add", {bridges: some.map(b => b.id)}).then(done => done && toast(`${count(some.length, "bridge")} added.${done.leftOut ? ` ${leftOut(done.leftOut)}` : ""}`));
  const one = b => card({class: "card go"}, h("div", null, h("h3", null, b.name),
    h("p", {class: "quiet"}, [count(b.lamps, "light"), b.model, b.online === false && "offline"].filter(Boolean).join(" · "))),
  h("button", {type: "button", class: "tonal", k: `add-${b.id}`, "aria-label": `Add ${b.name}`, onclick: () => add([b])}, icon("add"), "Add"));
  return h("section", {class: "found", "aria-labelledby": "found"},
    h("div", {class: "head"}, h("div", null, h("h2", {id: "found"}, "Bridges found"), h("p", null, "In Home Assistant, but not on this page yet.")),
      view.found.length > 1 && h("button", {type: "button", class: "tonal", k: "add-all", onclick: () => add(view.found)}, "Add all")),
    h("div", {class: "bridges"}, view.found.map(one)));
}

export const backupLinks = () => h("nav", {class: "links-row", "aria-label": "Backup"},
  h("a", {class: "tonal", href: "#/start-over", k: "start-over"}, icon("save"), "Backup and start over"),
  h("a", {class: "tonal", href: "#/restore", k: "restore"}, icon("down"), "Restore a backup"));

export const removeButton = (b, {act}) => h("button", {type: "button", class: "plain bad", k: `remove-${b.id}`, onclick: () => confirmFirst(`Remove ${b.name} from this page?`, [
  "The page does not show or control it and its lights any more, and it gets no new key.",
  "Home Assistant, the bridge and the lamps stay as they are.",
  "It goes to Bridges found, where you can add it again. What you have set for its lights stays saved."], "Remove",
() => act.call("bridges/remove", {bridge: b.id}).then(done => done && toast(`${b.name} is off the page.`)))}, "Remove from this page");

// Lights, Groups, Effects and Shows while no bridge is added.
export const nothingAdded = title => ({top: topBar(title), body: h("div", {class: "page"}, h("p", {class: "empty"}, "No bridge is added yet."),
  h("a", {class: "primary", href: "#/bridges", k: "to-bridges"}, icon("bridge"), "Add your bridges"))});

// -- backup and start over ---------------------------------------------------------------------------------------------------
const trouble = text => card({class: "card note", role: "alert"}, icon("warn"), h("div", null, h("h2", null, "Not right now"), h("p", null, text)));

function save(answer) {
  const day = new Date(), two = v => String(v).padStart(2, "0");
  saveFile(answer.text, "application/json", `linkable-hub-backup-${day.getFullYear()}-${two(day.getMonth() + 1)}-${two(day.getDate())}.json`);
}

export function startOverPage(ctx) {
  const {view, act, render, go} = ctx, top = topBar("Backup and start over", {back: "#/bridges"});
  if (view.startOver.problem) return {top, body: h("div", {class: "page"}, trouble(view.startOver.problem))};
  const keep = form.keep || view.startOver.ownLights;
  const tick = (name, title, text, more) => h("label", {class: "tick"}, h("input", {type: "checkbox", k: name, checked: form[name],
    onchange: e => { form[name] = e.target.checked; render(); }, ...more}), h("span", null, title, text && h("small", null, text)));
  const field = (label, name) => h("label", {class: "field"}, label, h("input", {type: "password", maxlength: MAX, autocomplete: "new-password", k: name, value: form[name],
    oninput: e => { form[name] = e.target.value; }}));
  const make = async () => {
    const mine = form;
    mine.busy = true;
    render();
    const answer = await act.call("backup/make", {password: mine.protect ? mine.password : null});
    mine.busy = false;
    if (answer && mine === form) {
      Object.assign(mine, {password: "", again: "", protect: false, mark: answer.mark, have: false});
      save(answer);
      toast("The backup is ready. Your browser saves it.");
    }
    render();
  };
  const ask = () => {
    const problem = !form.protect ? null : form.password.length < MIN ? `The password needs at least ${MIN} characters.` : form.password !== form.again ? "The two passwords are not the same." : null;
    if (problem) { toast(problem); return; }                              // typing does not draw the page again: look now
    confirmFirst("Save a backup with the keys?", ["Whoever has this file can control your lamps. Treat it like a password.",
      form.protect ? "The file only opens with your password. Nobody can recover it if you forget it." : "This file has no password. Do not send it to anyone or post it."], "Save", make);
  };
  const clear = async () => {
    const mine = form;
    mine.busy = true;
    render();
    const done = await act.call("start-over", {mark: mine.mark, keepNetworks: keep});
    mine.busy = false;
    if (!done) { Object.assign(mine, {mark: null, have: false}); render(); return; }
    toast("The page is empty now. Add your bridges again.");
    go("#/bridges");
  };
  return {top, body: h("div", {class: "page"},
    card(null, h("h2", null, "1. Save a backup"), h("p", null, "One file with your settings, the picture of the map, and the networks with their keys."),
      h("p", {class: "quiet between"}, "Whoever has this file can control your lamps."),
      tick("protect", "Protect the file with a password", "You need it to restore the backup."),
      form.protect && [field(`Password, at least ${MIN} characters`, "password"), field("The same password again", "again")],
      h("button", {type: "button", class: form.mark ? "outlined between" : "primary", k: "make", disabled: form.busy, onclick: ask}, form.mark ? "Save it again" : [icon("save"), "Save the backup"])),
    card(null, h("h2", null, "2. Start over"), h("p", null, "Empties this page, so that you can add your bridges again. Home Assistant, the bridges and the lamps stay as they are."),
      form.mark ? tick("have", "I have the backup file") : h("p", {class: "quiet between"}, "Save a backup first."),
      tick("keep", "Keep the networks and their keys", view.startOver.ownLights ? "They have to stay: they make the lights of this computer's Bluetooth in Home Assistant."
        : form.keep ? "Best for most people." : "They are deleted here. Only the backup has them then.", view.startOver.ownLights && {checked: true, disabled: true}),
      h("button", {type: "button", class: "primary", k: "clear", disabled: form.busy || !form.mark || !form.have, onclick: () => confirmFirst("Start over?", [
        "Off this page: all bridges and lights, their order, the numbers and kinds you typed, your answers about the same lamp, which of a lamp's lights the add-on uses, places on the map, the picture and the map service.",
        "Back when you add your bridges: lights, groups and areas, from Home Assistant.",
        "Back from the backup: what you had set in this add-on.",
        keep ? "The networks and their keys stay." : "The networks and their keys are deleted here. Without the backup nobody can get the keys back.",
        "What a bridge has saved itself stays there. No lamp gets a command. An effect or show that runs goes on."], "Start over", clear)}, icon("refresh"), "Start over")))};
}

// -- restore -------------------------------------------------------------------------------------------------------------------
async function read(text, {act, render}) {
  const mine = file;
  if (mine.busy) return;
  mine.busy = true;
  render();
  const answer = await act.call("backup/read", {text, password: mine.locked ? mine.password : null});
  mine.busy = false;
  if (answer?.needsPassword) Object.assign(mine, {locked: true, text});
  else if (answer) Object.assign(mine, {text: "", password: "", locked: false, found: answer});
  render();
}

export function restorePage(ctx) {
  const {view, act, render, go} = ctx, top = topBar("Restore a backup", {back: "#/bridges"}), f = file.found;
  if (view.startOver.problem) return {top, body: h("div", {class: "page"}, trouble(view.startOver.problem))};
  const another = h("button", {type: "button", class: "outlined", k: "another", onclick: () => { forgetStartOver(); render(); }}, "Choose another file");
  if (file.locked) return {top, body: h("div", {class: "page"}, card(null, h("h2", null, "This backup has a password"),
    h("label", {class: "field"}, "Password", h("input", {type: "password", maxlength: MAX, autocomplete: "off", k: "password", value: file.password,
      oninput: e => { file.password = e.target.value; }, onkeydown: e => { if (e.key === "Enter") read(file.text, ctx); }})),
    h("button", {type: "button", class: "primary", k: "open", disabled: file.busy, onclick: () => read(file.text, ctx)}, file.busy ? "Reading…" : "Open")), another)};
  if (f) {
    const absent = f.networks.filter(n => !n.here);
    const has = [f.order && `Order of ${count(f.order, "light")}`, f.numbers && count(f.numbers, "typed lamp number"), f.kinds && `${count(f.kinds, "light")} marked as lamp or group`,
      f.same && count(f.same, "answer about the same lamp", "answers about the same lamp"), f.pins && count(f.pins, "choice of the light to use for a lamp", "choices of the light to use for a lamp"),
      f.picture && "The picture of the property", f.places && `${count(f.places, "place")} on the picture`, f.ground && `${count(f.ground, "place")} on the map`,
      f.source.length > 0 && `The map service, turned on again. The page then asks ${f.source.join(", ")}`, ...absent.map(n => `Network ${n.name} with its key, ${count(n.lamps, "lamp")}`)].filter(Boolean);
    const restore = async () => {
      const mine = file;
      mine.busy = true;
      render();
      const done = await act.call("backup/restore", {ticket: f.ticket});
      mine.busy = false;
      if (!done) { render(); return; }
      toast(done.leftOut ? `Restored. ${leftOut(done.leftOut)}` : "Restored.");
      go("#/bridges");
    };
    return {top, body: h("div", {class: "page"},
      view.found.length > 0 && card({class: "card note"}, icon("warn"), h("div", null, h("h2", null, "Add your bridges first?"),
        h("p", null, `${count(view.found.length, "bridge")} found and not added. You can also restore now and add them later.`), h("a", {class: "plain", href: "#/bridges", k: "to-bridges"}, "To the bridges"))),
      card(null, h("h2", null, f.created ? `Backup of ${f.created}` : "This backup"),
        has.length ? h("ul", {class: "points between"}, has.map(t => h("li", null, t))) : h("p", null, "There is nothing in it to restore."),
        f.networks.length > absent.length && h("p", {class: "quiet between"}, `${count(f.networks.length - absent.length, "network")} of the backup ${f.networks.length - absent.length === 1 ? "is" : "are"} here already and ${f.networks.length - absent.length === 1 ? "stays" : "stay"} as now.`),
        f.missing > 0 && h("p", {class: "quiet between"}, `${count(f.missing, "light")} in it ${f.missing === 1 ? "is" : "are"} not on this page now. What was set for them waits until they are.`),
        f.bad > 0 && h("p", {class: "caution between"}, icon("warn"), `${count(f.bad, "entry", "entries")} in it make no sense and are left out.`),
        has.length > 0 && [h("p", {class: "quiet between"}, "This replaces what you have set for the same lights since. Nothing is sent to a lamp."),
          h("button", {type: "button", class: "primary", k: "go", disabled: file.busy, onclick: restore}, file.busy ? "Restoring…" : "Restore")]), another)};
  }
  return {top, body: h("div", {class: "page"},
    card(null, h("p", null, "Brings back what Home Assistant cannot tell: the order, numbers and kinds you typed, your answers about the same lamp, which of a lamp's lights to use, the map and missing networks."),
      h("p", {class: "quiet between"}, "Add your bridges first. You see what is in the file before anything changes."),
      h("label", {class: "primary file"}, icon("down"), file.busy ? "Reading…" : "Choose the file", h("input", {type: "file", k: "file", disabled: file.busy, "aria-label": "Choose the file",
        onchange: async e => {
          const chosen = e.target.files[0];
          if (!chosen) return;
          if (chosen.size > MAX_TEXT) toast("This is too large for a backup.");
          else read(await chosen.text().catch(() => ""), ctx);
        }}))))};
}
