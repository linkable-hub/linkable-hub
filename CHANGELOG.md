<!--
SPDX-FileCopyrightText: 2026 Chris Valentino
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Changelog

Notable changes, newest first. Format loosely follows [Keep a Changelog](https://keepachangelog.com/).
Experimental features that live on unreleased branches are listed once they reach `beta`.

## Unreleased

### Breaking changes
- **Light shows: remove `acknowledge_flashes` from your automations and scripts.** The action `light_show_start` no longer has that
  field, and Home Assistant refuses fields it doesn't know. In a YAML button, `start("chase", false, 0, {1, 2})` is now
  `start("chase", 0, {1, 2})`. Update the bridge first: 0.1.0 still needs the field. An old call with `true` or `false` stops the build, with the line to change.
- **FastCon: `encryption:` without a key in the YAML, on a bridge that was never added by Home Assistant 2025.8 or newer:** the actions that read or change keys, lamp
  slots or pairing are refused. Only the bridge's log says so; `fastcon_get_keys` also answers with the reason. Put a key in the YAML (`encryption: key:`), or add the bridge
  with Home Assistant 2025.8 or newer.
- **Only if you tried a beta: automatic pairing ends after 5 minutes.** It can't be without an end any more. A bridge where it was asks first after the update. `mode: auto` in the
  YAML is refused: use `ask`. The action `fastcon_pairing_mode` has `seconds` in place of `minutes`, so automations need that change, and `on_mode` gives `seconds`. The select has one "Automatic".

### Added
- **Ready-made firmware and an install page** for ESP32, ESP32-S3 and ESP32-C3: [install.linkablehub.com](https://install.linkablehub.com). **New, can have faults.** Plug the board in, install from Chrome or Edge,
  choose the Wi-Fi: no ESPHome, no YAML. Updates show up in Home Assistant. See [Install from a web page](docs/INSTALL.md).
- **Add-on: a lamp that was just paired is no longer shown as "New lamp found".** The bridge lists its old offer until it restarts, up to 30 minutes. One that is reset later is offered again.
- **A bridge tells its name in ESPHome,** in a second diagnostic sensor, "LinkaBLE node name" (`linkable_firmware:`, in all packages). Home Assistant shows the `friendly_name`, but the
  bridge's actions begin with the `name:`. So the add-on now finds them by itself when the two differ, and another bridge never gets them. With older firmware it goes by the name as before,
  or "Set up" asks for it. If two such bridges have the same name, it asks for both. A first key goes
  out only if no bridge with a key answers there; and with older firmware only if no other such bridge can be without a key. Otherwise update the bridge first.
- **Sensors "Free memory" and "Free memory, lowest"** (`packages/free_memory.yaml`), in the examples for a plain ESP32. They count only memory that can hold data;
  ESPHome's `debug:` shows more there, about 23 KB in our builds.
- **Add-on: set up a bridge that has no mesh key.** Tried on one real bridge (ESP32-S3) with one RGBW lamp, 2027-01-02, also through a firmware update.
  Changing the network afterwards: simulation only. For new lamps that were never in BRMesh: "Set up" makes a network, "Home", with a random
  key, or takes a saved one, and gives it to the bridge as its first key (`fastcon_set_key`, number 1). The bridge keeps it itself. A retry sends the same key, and a
  key that the bridge has is not replaced by it. A wrong choice can be changed on the bridge's page until the first lamp is paired: the bridge gets the other key with the next number and
  forgets the first one. Until it has a key, its lights, groups and shows are off. It needs firmware that reports `keys=0`. See [Set up a bridge without a key](addon/DOCS.md#set-up-a-bridge-without-a-key).
- **Add-on: no "add it in ESPHome" after pairing on a bridge with a free lamp slot.** The add-on pairs the lamp with
  `fastcon_slot_pair`, so its light has the name you typed. Without a free slot or that action it uses `fastcon_pair_device` as before. Tried with one RGBW lamp on one real bridge.
- **Add-on: a page for each bridge**, in place of the details that unfolded: rename it, set its area (both in Home Assistant), choose what it does with new lamps,
  restart it with its own button, and see its lights, firmware and details. The firmware says "Up to date", with "Update" only for a newer version.
- **Add-on: plainer pages.** Lights and Groups show the name, the state, the area, and a warning only if something is wrong. Each show has a film strip
  instead of a description. A bridge takes one line, with bars for Wi-Fi and the link. The details are on the page of a light or bridge.
  Gone from the lists: signal, last heard, "Confirmed" and the like, sorting and filters by them, and asking several lamps at once.
- **Examples: the Wi-Fi signal of the bridge** (`wifi_signal`) **and a restart button**, which the add-on uses. Add them to your own YAML too: see [Bridges](addon/DOCS.md#what-it-does).
- **Add-on: add and remove lights. Removing from a lamp slot was tried with one real lamp, adding it back with made-up bridges only.** + on the Lights page pairs or imports; "Remove light"
  is on a light's page. A lamp in a bridge's lamp slot is removed there (`fastcon_slot_remove`): the bridge restarts, nothing is sent to the lamp, and its
  number stays taken. "Add" under "Removed lights" gives it back to the bridge (`fastcon_slot_add`) without a reset, as a new light in Home Assistant. A light of the ESPHome configuration only leaves the add-on. All lights of one lamp go together.
- **Add-on: import and export the config,** instead of "Backup and start over" and the import and export on the Networks page. One file, one import page for
  every kind of file, and an import adds its bridges, also those that appear later and those that have new IDs because
  Home Assistant was installed again. The file has a new list of bridges, with their hardware addresses; the format version stays 1, and older files
  still work. A network that is saved here stays as it is, and the page names those that are different in the file. The file name has the version, and the import page shows it. "Reset app" empties the add-on. See [Config](addon/DOCS.md#config).
- **Add-on: the mesh key is no longer hidden from you.** A network's page shows and copies it on request, and takes a typed one if none is saved. "Lines for
  ESPHome" has the line for `secrets.yaml`, and Export no longer asks twice because of the key. Logs and support bundles still never have it.
- **A bridge without a mesh key. Tried on one real bridge (ESP32-S3) so far.** For new lamps that never were in the BRMesh app: `mesh_key` can be left out. Until the
  bridge has a key it sends nothing, and refuses whatever needs one with `no_key`. The first `fastcon_set_key` makes it work: the key is active at once, and
  stays in flash. With the new example `fastcon-first-bridge.yaml` you flash once and add lamps from Home Assistant. Configurations with a key
  stay as they are. `00000000` is no key anywhere now: one that older firmware stored is dropped, the other keys stay. See [New lamps, no BRMesh](README.md#new-lamps-no-brmesh) and [A bridge without a key](docs/protocols/fastcon.md#a-bridge-without-a-key).
- **Get the key from a bridge. Tried on one real bridge so far.** The new action `fastcon_get_keys` answers with the mesh keys in the bridge and the lamps on
  each. The add-on's page Networks uses it: "Get the key from …" saves the key and the lamps it knows as a network, so nobody has to type or
  import what is in the firmware already. It asks only when you tap. The bridge needs new firmware; your YAML stays as it is. Whoever can call ESPHome actions in
  Home Assistant can read the key with it: see [Mesh key and key ring](docs/protocols/fastcon.md#mesh-key-and-key-ring), and use API encryption.
- **Pause a light show. Tried with one lamp and one show so far.** The new actions `light_show_pause` and `light_show_resume` hold a show and let it go on.
  The bridge tells Home Assistant what plays and how long it takes, with the event `esphome.light_show`. See
  [Light shows](docs/SHOWS.md#for-apps-and-automations).
- **Add-on: pause, time and length of a show.** A running show has Pause and Stop in its row, and how far it is; the Stop bar at the bottom is
  gone. Shows started with a button or an automation appear too, and so do the bridge's own light shows. This needs new firmware on
  the bridge; with an older one there is Stop, and how long the show ran the last time.
- **A bridge tells its firmware version.** The FastCon and ELK-BLEDOM packages add a diagnostic sensor, "LinkaBLE firmware".
  The add-on says when there is newer firmware (not for versions that only changed the add-on), and when a new key or a paired lamp still
  waits for a new flash. The support bundle has the version, too. A bridge tells it after its next flash; without the packages, only if you
  add `linkable_firmware:`, as in the short config in the README. To leave it out: `linkable_firmware: !remove`.
- **Add-on: update a bridge. Installing from a file was tried on one bridge so far.** Tap the hint about newer firmware. The page shows the steps for ESPHome
  Device Builder, or installs a firmware file (`firmware.ota.bin`) over Wi-Fi, with encryption or a password. It takes only a file
  that is for this bridge, and says whether the bridge came back with it. Needs no new firmware. See
  [Update a bridge](addon/DOCS.md#update-a-bridge).
- **New lamps without reflashing (`lamp_slots:`, off by default). Tried with one real lamp so far.** The firmware
  keeps room for up to 32 lamps, 20 in the package `packages/fastcon_lamp_slots.yaml`. Pair a lamp, and its light shows up in
  Home Assistant after one automatic restart of the bridge. Actions add, rename, list and remove lamps. Needs ESPHome 2026.10 or
  newer, and doesn't work together with `mqtt:`. See [Lamp slots](docs/protocols/fastcon.md#lamp-slots).
- **Pairing modes (`pairing_mode:`, off by default). "Ask first" and automatic pairing were tried with one real lamp.** The bridge can notice a new lamp that
  offers itself: it asks you first, or pairs it automatically for 5 minutes while you add lamps. The
  package is `packages/fastcon_pairing_mode.yaml`; the add-on shows the mode and the new lamps under Bridges, with "Stop" and "Start again" while it is automatic. See
  [Pairing modes](docs/protocols/fastcon.md#pairing-modes).
- **Lamp effects in the light's own effect list.** With `lamp_effects: true` a color lamp's light lists 21 effects the
  lamp runs by itself, such as Rainbow. Single ones, with their own name and speed, go under `effects:` as `fastcon:`.
- **Add-on: network map (experimental).** Under Bridges, Network map: which bridge hears which lamp and how well, with the numbers behind each line,
  for all bridges or for one alone. You can measure from there, and choose the bridge for a lamp. Lamps don't tell which other lamps they reach, so there are no lines between lamps. It can be
  drawn on your own picture of the property, which stays in the add-on, or on a satellite map to move and zoom. That one is off until you choose a map service, which then learns
  your internet address and where your home is. Tested with made-up lamps only. See [its documentation](addon/DOCS.md#network-map).
- **Add-on: compact bridge cards.** One card for each bridge with its lights and signals; the rest is behind an arrow. Network map, networks and help are three small
  buttons at the top.
- **Add-on: bridges found. Not tried with a real Home Assistant yet.** After an update all your bridges are there as before. A bridge that comes later is
  under "Bridges found" until you add it, and you can remove one from the page. Home Assistant, bridges and lamps stay as they are.
- **OpenStreetMap for the network map.** A street map of the whole world, next to the satellite pictures of the United States. It is off until you choose it.
  If you had typed OpenStreetMap's address yourself in an earlier beta, the map is off after the update: choose OpenStreetMap from the list.
- **One button for the beta add-on.** The button on the beta's pages adds the beta to Home Assistant.
- **A beta to try the next version early.** `@beta` for the firmware, `#beta` at the end of the repository address for the add-on, and
  the way back: [docs/BETA.md](docs/BETA.md). For contributors: work now goes to the branch `beta`; from 0.2.0 on `main` has releases only.
- **Normal light controls through the second bridge.** With two linked bridges, `send_from: other` on a light lets the
  second bridge send its commands; if the link is down, the first one does. The default is as before. When both bridges
  send to one lamp, it can ignore a command now and then. Tried with two bridges and five lamps. See
  [the documentation](docs/BRIDGE_LINK.md#lights-that-send-from-the-second-bridge).
- **Choose the sending bridge in the add-on.** With two linked bridges you pick for each lamp which one sends, without changing the YAML or
  flashing again. The bridge remembers it. For your own automations there is the action `fastcon_send_from`. Update the primary bridge first.
  Tried with two pairs of real bridges. See [the documentation](docs/BRIDGE_LINK.md#change-it-without-a-new-build).
- **FastCon: confirmed commands for the light of a single lamp (`confirm: true`, needs `delivery:`).** The bridge asks the
  lamp whether it shows the last change and sends it again if not, as it already does for groups and `fastcon_lamp_set`. For
  lamps that miss a lot there is a new setting, `fast_max_gap`, for more tries. Also with `delivery:`: silent lamps take
  turns, resends wait while you pair a lamp, listening leaves gaps, and a lamp that never answers gets at most 4 power
  commands per turn-on, because more can make it flicker. The timing defaults are unchanged. Tried on one lamp. See
  [Delivery manager](docs/protocols/fastcon.md#delivery-manager-opt-in).
- **The lamps' real state after a restart, also with one bridge.** The bridge asks the lamps of lights with
  `state_from_replies: true` what they show, and changes nothing on them. A silent lamp is asked six times in about 20 minutes, then about
  every 15 minutes (the later questions were tested in simulation only). `ask_after_start: false`
  turns it off; with a Bluetooth proxy it is off unless you set it to `true`. `not_heard:` is a text sensor with the lamps that
  haven't answered yet. Tried on one lamp. See [After a start](docs/protocols/fastcon.md#after-a-start-ask_after_start).
- **ESPHome light effects on group lights** (`effects:`). Each step is one command for all lamps, at the brightness set in Home
  Assistant. The lamps' own lights show only the first step, and the command that ends an effect is sent twice. Tried on one
  group of 12 RGBW lamps with nine effects, about 7 s each: after switching off, all 12 lamps said they were off, each time.
- **A device for each lamp, so Home Assistant shows "Mailbox" and not "Garden bridge Mailbox".** ESPHome can do it, and the add-on now works with it: it sets the
  area at the lamp's own device, where it failed before, and knows the lamp's name also while the light has no state. Lamps in lamp slots show their own names, not all "Light".
  **Don't change existing lights in one flash:** they lose their names, areas and labels. [The safe way](docs/protocols/fastcon.md#a-device-for-each-lamp).
  Tried with a simulated bridge, not with a real one.
- **Docs: a [Something doesn't work](docs/TROUBLESHOOTING.md) page,** and first-time steps in the README: first bridge, switching
  from another FastCon component, no app or no ESP32.

### Changed
- **Add-on: Groups, Effects and the page of a lamp are much shorter.** A group is one row with On and Off; its lamps are behind an arrow. On Effects the
  chosen lamps shrink to one line, and speed, Start and Stop stay at the bottom of the screen. On a lamp's page, one card has all controls, one button asks the lamp, and
  only known facts have a line of their own. On and Off are one control that marks what the light shows, also under Lights.
- **`melk` is now called `elk_bledom`,** after the family of lamps that MELK belongs to. Configs with the old name keep working
  unchanged, and entities keep their IDs; ESPHome shows one line about the new name. Actions and events in Home Assistant are
  still called `melk_...`. New: the log tag, the line `protocol:` in self-test reports, and the example files
  `elk-bledom-basic.yaml` and `elk-bledom-fastcon.yaml`. See
  [From melk to elk_bledom](docs/protocols/elk_bledom.md#from-melk-to-elk_bledom).
- **Light shows can be faster, and nothing asks or warns before one starts.** The bridge no longer limits flashes: a step or a move of a
  chase can take 50 ms, which is as fast as the radio sends. `flashes:` in a show file is ignored. The add-on starts shows and
  effects on the first press. See [Flashing lights](README.md#flashing-lights).

### Fixed
- **FastCon: a plain ESP32 with many lights and every option could run out of memory right after a start** ([#60](https://github.com/linkable-hub/linkable-hub/issues/60)). The
  tables for link statistics and lamp reports no longer grow by copying themselves into a piece twice as large, and while little memory is free, light entities, lamp
  reports, link statistics and the list of shows go to Home Assistant one by one. With enough memory nothing changes. Tested in simulation
  only, not on a board yet.
- **FastCon: a lamp that gets power hours after the bridge started stayed unknown.** After the sixth question without an answer it was never asked again. Now it is,
  about every 15 minutes, up to 8 lamps in one question and at most one question a minute, and never during a light show, pairing or its own update. Tested in simulation only.
- **FastCon: lights of lamp slots stopped after a key change, once the bridge was flashed with the new key** (since 0.2.0-beta.1). The key got the number
  of the YAML (1), while the lamps were still on its old number (2), so the bridge blocked their lights: "its key 2 is not stored". Now a key that the bridge
  has already keeps its number. Also, a lamp slot that had not moved yet was sent commands under the new key; now it sends nothing, and neither
  does one whose bridge was never told that the lamp moved, until its key is assigned. Tested with host tests
  only. A bridge that already has this needs `fastcon_set_light_kvno` once, see [Where the keys are](addon/DOCS.md#change-the-key).
- **FastCon pairing modes: a lamp paired by hand stayed in the list of new lamps** for up to 30 minutes ("FastCon pairing offers", seen on a real bridge). Now
  `fastcon_slot_pair` and `fastcon_pair_device` take it off at once. If you reset it later, it is offered again. Tested with host tests only.
- **FastCon pairing modes: automatic pairing could end a listen that you started,** while commands waited for lamps that don't answer. Tested with host tests only.
- **Add-on: a wrongly typed key went unnoticed.** "Get the key from …" stays on the Networks page until a bridge has told the same key. If the bridge has
  another one, the page names the network and replaces its key only if you choose that. Keys typed before this version don't count as typed.
- **Listening is no longer shown as pairing.** With linked bridges, "FastCon pairing" went `on` every minute, and the add-on said that the
  bridge was pairing already. The sensor now says `on` for pairing only. With older firmware the add-on tells them apart by the counts; after a
  restart or a lost connection it can still say "pairing" until that listen ends.
- **Add-on: Home Assistant shows what is new when it offers an update.** It said "No changelog found".
- **Add-on: pages no longer jump while you scroll.** With each update the satellite map pushed the page up by its own height, and a finger that was scrolling could lose its
  hold. Now every page stays where it is, also when something above gets longer, and is updated when the scrolling has ended.
- **Add-on: how to place lamps and bridges on the network map.** The button "Place lamps and bridges" is now above every kind of map, also the plain diagram. Before, it
  was far below, and named only lamps. The list of what has no place yet counts both, and the map also shows bridges while there are no lamps at all.
- **Add-on: a lamp's page no longer says "what was asked for" when nothing was asked there.** The bridge compares the lamp with its own last command, which can
  come from Home Assistant or from before a restart. The page now says "what its bridge expects" then.
- **Add-on: a slow answer no longer holds up your next command.** Each command waited until the page had the new state, up to
  10 seconds if that answer got stuck. Also: a long bridge name without spaces no longer makes pages scroll sideways.
- **Small fixes.** The add-on reads the light numbers that newer Home Assistant versions store differently: also for lights
  without a name, on sub-devices, renamed, or named like another light's ID. "Lamps not answering" shows a lamp's name where it
  said "light 9". On the network map, the name of a bridge or of the lamp you tapped is always there. The examples use the API key
  for updates over Wi-Fi, as ESPHome recommends; a config with an OTA password still works.
- **FastCon: small gaps after restarts and long run times.** A bridge that never gets a quiet moment now still prepares its message
  numbers for the next power cut, within about a minute. After 49 days without a restart, a command from weeks ago can no
  longer pass for a recent one. A group command right after a restart gets a number of its own, so that a lamp doesn't take it for one it already had.
- **Bridge link: a command given from inside another command's result could end the link** ("sending stalled"), or get "no answer"
  at once.
- **FastCon with `delivery:`: a lamp command given from inside another event could count as failed at once,** for example from an
  automation that runs when a lamp is identified. The lamp still got it once, but no resends.
- **FastCon with `delivery:`: a light show at the wrong moment could make a command fail at once.** It happened when a show began or ended
  just as the command was sent or right after pairing: its age was counted as 49 days. Now a show and pairing take no time from a command.
- **FastCon: a light could stay wrong after a restart if an action commanded its lamp first.** `fastcon_lamp_set` and other actions
  don't change the light in Home Assistant, but the bridge took the lamp's state as known and no longer asked. Now it still asks.

### Documentation
- **Lamps without an ESP32 were tried for real:** the add-on's `bluetooth` option controlled 21 lamps in one home. One or a few at a time
  worked well; with 20 at once, 11 of 120 commands didn't arrive ([addon/DOCS.md](addon/DOCS.md#lamps-without-an-esp32)).

## 0.1.0 - 2026-12-30

The first release. The short version is in the [release post](docs/releases/0.1.0.md).

The detailed entries follow. The fixes and changes are relative to earlier private builds.

### Added
- **Light shows (experimental, `packages/light_shows.yaml`):** scenes with animations for FastCon lamps. The bridge
  holds the show and plays it by its own clock. Three come with it: Breathing, Chase and Roll the Dice. Write your own
  as a small file without lamp numbers, and look at it first with `scripts/show_preview.py`. The bridge aims at no more
  than 2 flashes a second whatever the file says (missed commands can make more), your own commands and Stop always come first,
  and afterwards the lamps get back what they showed. A show plays on all lamps you listed or, with the action's field
  `light_ids`, on some of them, such as one room or group (add `light_ids: []` to actions you wrote before that field
  existed). Breathing was played on one real lamp, the others only on simulated ones. Without the package nothing of it is
  in the firmware. See [docs/SHOWS.md](docs/SHOWS.md).
- **FastCon: lamp reports.** Home Assistant gets an event with what each lamp says about itself, what it was told, and
  whether the two agree. The action `fastcon_lamp_report` sends all of them again. Not tested on hardware yet.
- **FastCon: which mesh key a lamp answers on.** `fastcon_link_stats` and the lamp reports have a new field `key`, the number of
  the key a lamp's last answer came under. So a lamp that is still on its old key no longer looks as if it had moved: a
  report says `confirmed` only on the key the lamp is listed on. The key itself is never sent. Not tested on hardware yet.
- **FastCon: the bridge tells Home Assistant which lamps each of its lights has.** One event per light after Home
  Assistant connects and on `fastcon_lamp_report`, so nobody has to type light IDs in. Not tested on hardware yet.
- **FastCon: warm and cold white of RGB+CW/WW lamps in the lamp reports,** as measured by Zoft123. Not tested with this
  firmware yet.
- **FastCon: `readback:` for a single bridge.** The bridge asks its lamps for their state by itself. Off by default. Not
  tested on hardware yet.
- **Home Assistant add-on, first screens** (`addon/`, experimental): lamps as cards or a table, a page per lamp,
  shows and bridges. It runs behind Home Assistant's ingress and can send only a short list of actions. No lamp
  settings. It has the LinkaBLE icon. See [its documentation](addon/DOCS.md).
- **Add-on: import from the BRMesh app.** Reads an Android export or the Share QR text, shows what is in it, and keeps the lamps and
  the key. Several networks stay side by side and nothing saved is replaced unless you choose it. It writes the ESPHome `light:` block. Tested with made-up exports.
  A damaged file is shown on the page, and nothing is written over it.
- **Add-on: remove, rename and export.** Take lamps or a network off the list, put lamps back, and free a number once its lamp is reset or gone.
  Nothing is sent to a lamp. Export networks to [one file](docs/NETWORKS_FILE.md), with a password if you like, and import it again: the page
  asks before it replaces anything. Tested with made-up networks only.
- **Add-on: pair one lamp through a bridge.** Search, pick one lamp, confirm. A double click cannot confirm. A number that the add-on
  knows to be in use at the bridge or its linked partner is refused, whichever network is chosen. For a lamp in another network whose bridge it does
  not know, for example an imported one, it does not suggest the number and warns. The add-on's documentation says how to keep device IDs out of Home Assistant's history.
  Numbers that newer bridge firmware tells count as in use. When a number is freed or goes to another lamp, the add-on forgets what it knew of the old one,
  also for imported lamps and for lights of its own Bluetooth that have left Home Assistant. If the number is still in use for another reason, the page says why.
  Needs the bridge firmware that lists what a search hears (below).
  Not tried with a real lamp yet.
- **Add-on: change the key of a network,** for example after somebody has seen it. The add-on makes a random key, gives it to your bridges next to the old one,
  and leads you through pairing each lamp again. The list of what has moved survives a restart, and with the saved file also the loss of the add-on's data.
  A lamp counts only when a bridge says that it heard it with the new key, or you saw it blink. A key that a bridge gets only for a check is taken back, also after a restart in between.
  After a step without a clear answer the add-on waits up to three minutes, so that a late message is not taken for a new answer. The old key goes when every lamp has moved, or when you give up the rest by name. At the end you get the line for ESPHome's
  `secrets.yaml` as a file. Read [what it can't do](addon/DOCS.md#change-the-key) first: the BRMesh app loses the lamps, and Home Assistant's
  history keeps the actions with the keys unless you turn that off. Tested with made-up lamps and bridges only.
- **Add-on: FastCon lamps with the Bluetooth adapter of the Home Assistant computer,** without an ESP32 (option `bluetooth`, off by default,
  **not yet tried with a real lamp**). The lamps of your saved networks become lights in Home Assistant through MQTT.
  `python3 -m lampui.bluetooth` tries a single lamp. That an ordinary adapter can do this, and how, was found by
  [Zoft123](https://github.com/Zoft123). The add-on now asks for D-Bus and MQTT access: see [what it may do](addon/DOCS.md#what-it-may-do).
- **Add-on: tabs for lights, groups, effects, shows and bridges.** View, filters and sorting are one tap where there is room. Groups show their lamps.
  Effects that lamps run by themselves can be started and stopped (most not yet tried with a real lamp). A new color or off ends an effect in a FastCon lamp: tried with one lamp and one effect. A light's area can be set and is stored in Home Assistant.
  Lamp numbers, group members, signal and confirmations are read from newer bridge firmware, and what is not known is said once instead of on every row.
- **Add-on: one lamp, one entry.** A lamp that several bridges reach, or a bridge and this computer's Bluetooth, is on the page once. Commands go
  through the bridge that reaches it best, or the one you choose. The add-on puts lights together only when it is sure, and asks you otherwise.
  Each bridge's lamp number can be changed by itself, and an area goes to all lights of the lamp.
  Home Assistant's own lights stay as they are. Tested with made-up lamps only.
- **Add-on: support bundle.** One text file for a time you choose, to show others what happened: versions, bridges, lamps and events, without names,
  keys or addresses. You see the whole text before you download or copy it. The add-on keeps events for up to 3 days and 2 MB.
  Tested with made-up lamps, not tried in Home Assistant's phone apps.
- **FastCon: the pairing status sensor lists the lamps a search hears** (`0,<device id>,<type>,seen`). A search is
  `fastcon_pair_device` with the device ID `000000000000`, which pairs no lamp. Before, they were only in the bridge's log.
  A search listed six RGBW lamps and paired none; the sensor's list itself is only host-tested.
- **Group lights can use the groups made in the BRMesh app.** With `stored_group: <number>` a group light sends its
  command to the group stored in the lamps, so no selector goes first that a lamp could miss. With all lamps on or all
  off, a change is 3 or 6 frames instead of 6 to 9 (default `repeats`). Tried on one group of 12 RGBW
  lamps: all changed together, every time.
- **The BRMesh import brings the app's groups along,** each as a group light with its `stored_group`. Groups that can't be
  one light (fewer than 2 lamps, or different device types) are listed as comments with the reason. A group with a device
  that the import skipped gets no `stored_group`, because that would also switch the skipped device.
- **Timers stored in the lamps.** New actions `fastcon_timers_read`, `fastcon_timer_set` and `fastcon_timer_clear` for lamps
  with the `color_timer` capability (3 slots): time, on or off, once or every day, brightness, and a color or white. The
  bridge reads the lamp's list first and changes only one slot, so timers made in the BRMesh app stay. Setting and clearing
  need `allow_persistent_commands: true`.
- **Real state for RGBCW lamps.** `state_from_replies` now also works with `light_type: rgbcw`: the light shows the
  brightness, color, warm and cold white that the lamp reports.
- **Import from the ESP BLE Bridge add-on** (`scripts/addon_import.py`): turns the add-on's saved lights, groups and
  controllers into configs for this firmware, with the same names and without pairing again. Not flashed yet.
- **Test tool: lamps from a Windows PC's Bluetooth adapter** (`scripts/pc_bluetooth.py`): asks lamps for their state and
  sends on, off, color and white, without an ESP32. Tried with one adapter: asking four RGBCW lamps for their state and
  setting white on one of them. On, off, color and RGBW lamps were tried with earlier versions of the script.
- **FastCon: group lights** (`light_ids: [1, 2, 3]` instead of `light_id`): one Home Assistant light for several lamps.
  A change of it is one command for all of them, and the lamps' own lights show it too. See "Group lights" in
  docs/protocols/fastcon.md and `examples/fastcon-group.yaml`. Tried on groups of 2, 3 and 7 RGBW lamps.
- **Release posts** (`docs/releases/`): one post per release that shows what is new with examples, and a short guide to
  how they are written.
- **Add your lamp** (`docs/ADD_YOUR_LAMP.md`): a prompt for your own AI agent, steps for an unknown lamp, a findings
  template and a "Protocol findings" issue form.
- **How this was built** (`docs/HOW_IT_WAS_BUILT.md`): the test bench, what it found and what fooled us.
- **README: roadmap** by version, and ideas being explored.
- **README: two bridges**: what the bridge link does, and which parts have been tried on hardware.
- **README: why this exists**: lamps of different makers in one place, changed from wherever you can reach Home
  Assistant, and what works in the original app before and after a key change.
- **Credits**: related projects are listed in CREDITS.md.
- **Bridge link** (`bridge_link`, `packages/bridge_link_primary.yaml` / `bridge_link_secondary.yaml`, experimental, off
  unless configured): an encrypted Bluetooth connection between two of your own bridges, so one can query a FastCon light or
  set one lamp through the other, also while that one has no Wi-Fi. The link is built to leave FastCon's frames as
  they are, bytes and timing; that has not been measured on air yet. Set `reboot_timeout: 0s` under `api:` and `1h` under `wifi:` on both,
  or ESPHome's 15-minute restarts drop the link. Tried on one pair of bridges; what was measured and what wasn't is in
  `docs/BRIDGE_LINK.md`.
- **Bridge link: readback** (`readback:` on the primary, off unless configured): the primary asks the other bridge for a
  lamp's state after each command to it, and a few lamps at a time while nothing else happens. The answers update the light
  entities that have `state_from_replies: true` (the config check warns if none has). Lamps that don't answer are listed
  by the `not_answering` sensor.
- **FastCon: lamp clocks** (`packages/fastcon_clock.yaml`, opt-in): the bridge gets its own clock and can set the
  lamps' clocks at start, daily and at daylight saving changes, or on a button press. Lamps lose the time in a power
  cut and their timers then don't fire until something sets it. The clock command was checked on one RGBCW lamp after a power cut.
- **FastCon: the lamp's BRMesh group** is shown in reply log lines (`group=`, was `b1=`) and in the link statistics.
- **FastCon: replies not accepted** are counted: "replies no key could read" and "replies read but not vouched
  for" (9th and 10th `heard=` fields of the pairing status sensor, and the "Heard ..." line), so "no reply was
  heard" can be told from "a lamp answered on a key the bridge does not hold" or "answered without a query covering
  it". Counts only: no bytes of those frames are logged.
- **Bridge self-test** (`bridge_self_test`, `packages/self_test.yaml`): a test mode you can switch on to produce
  a log you can send in, plus `scripts/self_test_report.py`. Each step reports whether its command actually went
  out (`sent=yes/no/unknown`); for MELK, "yes" only once the step's own write happened. See `docs/SELF_TEST.md`.
- **BRMesh app export import** (`scripts/brmesh_import.py`): reads the app's encrypted backup file, its Share QR
  text or its settings file; writes the mesh key into `secrets.yaml` (mode 600, never printed) and prints the
  `light:` block. Tested on one real export.
- **MELK raw-write allowlist**: raw MELK commands pass only if they are on a list of known-safe ones.
- **Secret scanning**: `scripts/check_secrets.py`, a pre-push hook and gitleaks in CI. Only `main` and `v*`
  tags can be pushed to the public remote.

### Changed
- **FastCon: many lamps change sooner.** A frame took about 74 ms instead of the intended 45, because ESPHome runs the
  bridge's loop only every 16 ms. Until everything has gone out once, frames now follow each other every 45 ms. The
  repeats keep the slower pace. With 12 lamps switched one by one, the last one's first frame went out after 0.56 s
  instead of 0.98 s.
- **FastCon: with `packages/fastcon.yaml` the bridge listens for up to 4 s after `fastcon_query_state`**
  (`query_listen: 4s`). Until now it asked and heard no answer unless something else listened. `query_listen: 0s` in your
  own YAML turns it off.
- **FastCon: with `query_listen`, a question no longer holds up light commands** (measured: 24 ms instead of 366 ms). Once
  every lamp asked has answered, the bridge stops asking and listening.
- **Bridge link: `readback:` also asks lamps that are only in a group light.** Lamps that never answer are asked less
  often.
- **FastCon and bridge link: a clear message** instead of a Python error on an ESPHome that is too old.
- **FastCon: the importer and the component know the same device types.** Most are unverified.
- **FastCon: queue overflow:** with more than `max_queue_size` packets waiting, old commands are dropped whole. If a
  light's power-on goes with one, its next command sends it again.
- **FastCon: `color_interlock` is no longer an option.** RGBW lamps (type 43169) ignore commands that set color and white
  at once (tested on real lamps), so an `rgbw` light now always has separate color and white modes in Home Assistant.
  Before, that needed `color_interlock: true`. The other light types are untested and stay as they were by default. A
  config that still has the option is refused with a message: delete the line.
- **FastCon: commands to several lamps at once select them up to 3 times** (`group_selects`). A lamp that misses the
  selection keeps its old state, or follows a command for other lamps. The repeats are meant to make both rarer; they don't
  rule them out. They cost frames: `fastcon_lamp_set` to other lamps than the last time takes 8 instead of 6, and several
  such calls at the same moment take 12 each instead of 6, so they are done later. `group_selects: 1` is the old way. Not
  tried on lamps yet.
- **FastCon: status questions wait for a command to several lamps** that is on its way. The bridge listens for about half a
  second after each question, so a few of them could hold up such a command for seconds, and a lamp could answer with its
  old state in between.
- **FastCon: a newer command to several lamps also replaces the older one's selection.** Before, the bridge still sent the
  selector of a command that it had already dropped.
- **Bridge link: the public example key is refused** when the config is checked, and guessable keys get a warning. If you
  used the example key, make your own (docs/BRIDGE_LINK.md, Setup).
- **FastCon: the placeholder mesh key `00000000` is refused** when the config is checked, and
  `scripts/brmesh_import.py` replaces it without `--force`.
- **Examples: the OTA password comes from `secrets.yaml`** (`ota_password`).
- **FastCon: the component reports the project's version.**
- **Docs:** what works with groups, what "verified" means, and what to do without the Android app's export.
- **FastCon: the code that builds a frame is rewritten** (header, checksum, whitening) from the protocol notes and the
  public definitions. The bytes on air are the same.
- **Docs:** CREDITS says plainly what was learned from the vendor app and how. Notes about the mesh key are shorter, with
  one clear warning: it does not protect lamps from someone within radio range.
- **Docs:** how the temporary group (253) selects lamps (start ID plus bitmap, gaps allowed), with thanks to
  @christian881980-cpu and @teskanoo.
- **FastCon code layout**: the command queue is its own class (`fastcon_queue.*`), and the scanner
  (`fastcon_scan.cpp`) and the queries and diagnostic commands (`fastcon_diag.cpp`) moved out of
  `fastcon_pairing.cpp`. Queue warnings now log as `fastcon.queue`. Dropping queued query retries or pairing
  packets no longer changes whose turn is next.
- **License: GPL-3.0-or-later.** You can use, change and share it; if you give it to others, share the source under
  the same license. Examples and templates are MIT, and older MIT code keeps its notices.
- README says up front that the project is experimental and actively updated.
- CREDITS lists who published which feature first, with dates.
- README leads with FastCon, the more mature of the two protocols, and has examples for FastCon, MELK and
  both on one bridge.
- Find it / identify ends with the last state this bridge sent; a lamp it hasn't set since restart ends off
  (now stated in the docs).

### Fixed
- **Add-on: lamp numbers, signals and the lamps of a group stayed "Not known yet" with a current Home Assistant** (seen with
  2026.12.3), although the bridge told them. Home Assistant now names the lights of ESPHome devices in another form, and the
  add-on looked for the old one. It knows both now.
- **Bridge link: asking the lamps every few seconds could keep the link down.** Every short pause between two listens started
  the primary's 45 s wait for a quiet radio again. Now listens less than 10 s apart count as one wait, and every pairing still gets its full 45 s.
- **FastCon: lamps could ignore a bridge after it restarted.** Probably because it started counting its messages from 0
  again, with numbers the lamps still remembered. Now it goes on where it stopped, also after an update or a power cut, and
  a new bridge starts at a random number. Tried on one lamp: before, it ignored the first command after 3 of 5 restarts,
  now it took all 8. Not tried after a power cut yet. Two bridges still count
  separately. See [Message numbers](docs/protocols/fastcon.md#message-numbers).
- **FastCon: a lamp counted as silent when the bridge stopped listening right after asking it.** Such a question now counts
  for nothing in the lamp reports, the link statistics and `readback:`.
- **Add-on: "No answer" although no bridge had listened.** It is shown only if a bridge says that it listened and heard nothing (its lamp report, its
  list of silent lamps, or its count of questions). Otherwise the page says "Asked, not known".
- **Add-on: "No answer" for a lamp that a bridge had just heard.** With two linked bridges, "Lamps not answering" and the lamp reports of the
  primary also count what the other bridge asked, and that one may be too far from the lamp. Now its silence says nothing if any bridge heard the lamp
  in the last 45 minutes and has not missed an answer to a question of its own since. Such a report no longer moves commands to the far bridge either.
- **Add-on: Stop did not end the bridge's own light shows (`packages/light_shows.yaml`).** It now also calls `light_show_stop` of each bridge that has it.
- **FastCon: with `state_from_replies`, the first reply after a start could show the wrong color.** A light that had not been
  on since the start took over on and the brightness, but not the color, until the lamp's next reply.
- **Add-on import: ESPHome refused the config of a controller with a name of 24 or more characters,** because its fallback
  Wi-Fi name was one character too long.
- **Add-on import: it reads the file from the add-on's Download configuration button.** If that file has no groups, because
  the add-on is older than 0.64.2, it says so.
- **FastCon: a lamp that missed a white command could count as confirmed.** `delivery:` and the bridge self-test compared
  only on/off and brightness for white, so a lamp still showing a color at the same brightness passed. Now a color in the
  answer means that the command is sent again. Lamps known to be of another type than RGBW or RGBCW are checked as before; the type can
  also come from a heartbeat or the group light.
- **MELK and the bridge link build with ESPHome 2026.12,** which dropped functions they used. CI now builds with
  2026.10.1 and 2026.12.2.
- **Bridge link: fixed a case where the bridge could freeze.**
- **Bridge link: more time to connect when the two bridges hear each other badly,** and a log line that says how
  far an attempt got. Update both bridges.
- **FastCon: a lamp could stay off after a turn-on** when it was switched off one way (light entity, `fastcon_lamp_set`,
  `fastcon_lamp_raw`, the end of `fastcon_lamp_identify`) and on another way. Each kept its own record of on and off, and the power command was left out.
- **FastCon: the bridge could stop sending commands.** This could happen when another bridge took over a lamp of a group while
  a scene or a stored-group command was waiting, and another group was set right after.
- **FastCon: commands were lost when the radio refused a frame,** for example while Bluetooth is off. A lamp's
  latest state now waits until the radio works again. Commands that set no light (settings, questions, the clock) are
  dropped once it has refused for 10 s, because the time in them would be wrong later; `clock_keep` sends it again.
- **FastCon: with about 70 lamps or more, some stayed off** after a scene followed by a dimming step. A
  lamp's own power-on whose newer state is waiting is never dropped from a full queue any more. Commands to several lamps
  at once still can be, whole: see `max_queue_size` in docs/protocols/fastcon.md.
- **FastCon: `repeats` applied only to the last of several temporary groups** sent together. Groups with no lamp in
  common now all get their repeats.
- **FastCon: status queries for different lamps replaced each other.** They now all go out;
  only those asked at the same moment are all repeated.
- **FastCon: with `state_from_replies`, a status reply could cancel a command** that arrived in the same moment.
- **FastCon: a key ring change was lost on a restart** within 5 s of the previous one. A few changes in a row are now
  stored at once, and a planned restart stores the rest.
- **FastCon: memory error** when a group with lamps on two keys was rebuilt for the bridge link.
- **FastCon: `mesh_key` accepted values such as `0x1234ab`** and used a different key. It now takes 8 hex digits only.
- **MELK: an `on_status` automation could crash or hang the bridge** when it called `melk_disconnect` or sent a command
  again. Both are safe now.
- **MELK: a switched-off lamp that kept getting commands blocked the others.** After each failed attempt the other lamps
  go first; an attempt takes up to 20 s.
- **MELK: a dead link was kept open with the default `idle_timeout`.** It is now closed on the first write or read that
  finds it dead, and the next command connects again.
- **Self-test: MELK lamps could be set to a state they never had.** The test put back the light entity's state from
  before a reboot. It now puts back the last command the bridge sent since it started, or nothing if there is none, and
  the report says which.
- **`scripts/self_test_report.py` accepted a report in which nothing was sent to the lamp.** It now refuses it, and notes
  when only some steps were sent.
- **Bridge link: a lamp command that was held up on the way could be carried out late.** The secondary now accepts
  only commands it knows to be at most 12 s old; the primary sends a refused one again.
- **Bridge link: after 25 days without a restart** the time of a light's last command could count as the future, and
  the reading back of lamp states stopped.
- **FastCon: a new command ends every older one for the same lamps.** Before, only commands sent the same way (to the same
  lamp, or as the same kind of group) replaced each other, so leftover repeats of a group command could undo a newer
  command to one of its lamps, and the other way round. Now older repeats are dropped, a group command that has not gone
  out yet goes out once before the newer one, and open status questions about these lamps end, also at the other bridge
  of a bridge link. Two commands for stored groups don't affect each other: the bridge doesn't know their members.
- **FastCon: a lamp showing white kept its old color in Home Assistant.** With `state_from_replies`, a reply from a lamp
  that is on and reports no color now puts an `rgbw` light entity into white mode, and a later reply with a color puts it back into RGB mode. Before, only the brightness was
  updated.
- **FastCon: status replies from lamps in a BRMesh group were thrown away.** The reply's second byte is the lamp's
  group, where the bridge insisted on 0. Replies are now read for groups up to 15, and up to 63 when the bridge asked
  that lamp, when their checksum matches. When a reply can be read under two keys, the key the lamp was just asked on
  now wins.
- **FastCon: with `delivery:`, a lamp that was switched off elsewhere stayed off.** When the bridge thought that the lamp was
  on, it left out the power command and kept resending only the color. Now the lamp gets the power command when it answers
  that it is off.

### Tests
- **Test a version on your own lamps, alone or with an AI agent:** [docs/TESTING_ON_LAMPS.md](docs/TESTING_ON_LAMPS.md) and
  `scripts/lamp_test.py` send colors and read them back, check the first command after a restart and the forward flag, and
  compare one bridge with two linked ones, also while one of them is unplugged. The result is a report to paste,
  checked for addresses and keys. FastCon / BRMesh only. The color test was run on one real lamp, the others only with a simulated bridge.
- `scripts/pc_bluetooth.py` now has tests. They compare 1,000 of its frames with the ones the firmware's own code builds.
- More tests of `query_listen`: replies during a light's hold, lamps on two keys, and a listen or key check at the same time.

### Documentation
- **FastCon: pairing and white, from Zoft123's tests with six bulbs.** Start pairing before you switch the lamp on, and give
  RGBW lamps warm 127 and cold 127 for white in `fastcon_lamp_set`.
- **FastCon: lamps honor the forward flag.** Measured on RGBW lamps: they obey and answer frames marked "don't relay", and
  don't relay the status queries tried. See docs/protocols/fastcon.md.

### For contributors
- **CI:** memory checks, the bridges' own crypto, and builds of the self-test, the lamp clocks and the template.
- CI compiles both bridge link examples and installs the OpenSSL headers that the bridge link tests need.
- The FastCon tests compile the controller sources once per flag set and share them across all 17 tests:
  the suite went from about 18 to about 4 minutes, and a compile error now stops it right away with the
  compiler's own message.
- The secret scanner handles Markdown code fences, unusual file names and line endings, and refuses a broken
  private-pattern list without printing it.
