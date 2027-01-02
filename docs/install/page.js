// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Chooses the firmware: the newest release, or the newest beta with ?beta or while there is no release. ESP Web Tools installs it.
const button = document.querySelector("esp-web-install-button");
const line = document.getElementById("version");
button.hidden = true;

// A bridge tells its project over USB, not the name in the manifest. Without this, each update would ask to erase the lamps' key.
button.overrides = {checkSameFirmware: (manifest, info) => info.firmware === "linkable-hub.bridge"};

const wanted = new URLSearchParams(location.search).has("beta") ? ["beta"] : ["release", "beta"];
let found;
for (const channel of wanted) {
  const path = `firmware/${channel}/manifest.json`;
  const reply = await fetch(path, {cache: "no-cache"}).catch(() => null);
  if (reply?.ok) { found = {path, ...await reply.json()}; break; }
}
if (found) {
  await import("./esp-web-tools/install-button.js");
  button.manifest = found.path;
  line.textContent = `${found.version} · ${[...new Set(found.builds.map(b => b.chipFamily))].join(" · ")}`;
  button.hidden = false;
} else {
  line.textContent = "No firmware here yet.";
}
